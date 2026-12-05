# SPDX-License-Identifier: GPL-3.0-only
"""Branchable history over immutable captured Git blobs, scoped to one live file."""
import json
import os
import shutil
import subprocess
import stat
import tempfile
from pathlib import Path
from .managed_workspace import digest
from .core import now, uid


def tracked_cursor(db,path):
    row=db.execute('''SELECT c.file_item_id,c.record_id,s.value FROM file_location l
        JOIN pc_file_version_cursor c ON c.file_item_id=l.file_item_id
        JOIN pc_setting s ON s.key='source:'||c.record_id WHERE l.location=? AND l.active=1''',(str(path),)).fetchone()
    return (row['file_item_id'],row['record_id'],json.loads(row['value'])['sha']) if row else None


def add_capture_node(db,fid,rid):
    """Caller is capture finalization; update only files whose trees are in use."""
    old=db.execute('SELECT record_id FROM pc_file_version_cursor WHERE file_item_id=?',(fid,)).fetchone()
    if not old:return
    db.execute('INSERT OR IGNORE INTO pc_file_version_node VALUES (?,?,?,?)',(rid,fid,old[0],now()))
    db.execute('UPDATE pc_file_version_cursor SET record_id=? WHERE file_item_id=?',(rid,fid))


def recover_checkouts(lib,path_filter=None,strict=True):
    """Complete pointer-only recovery after a verified atomic file replacement."""
    blocked={}
    for r in lib.db.execute('SELECT * FROM pc_file_checkout_pending').fetchall():
        path=Path(r['path'])
        if path_filter is not None and path!=Path(path_filter):continue
        try:
            if not path.is_file() or path.is_symlink():raise OSError('이전 시점 전환 중이던 파일을 확인하세요: '+path.name)
            sha=digest(path)
            if sha not in (r['new_sha'],r['old_sha']):raise OSError('이전 시점 전환 이후 파일이 추가 변경되었습니다: '+path.name)
        except OSError as exc:
            if strict:raise
            blocked[str(path)]=str(exc);continue
        target=r['to_record'] if sha==r['new_sha'] else r['from_record']
        with lib.db:
            lib.db.execute('UPDATE pc_file_version_cursor SET record_id=? WHERE file_item_id=?',(target,r['file_item_id']))
            lib.db.execute('DELETE FROM pc_file_checkout_pending WHERE file_item_id=?',(r['file_item_id'],))
    return blocked


class FileHistory:
    def __init__(self,lib):self.lib=lib;self.db=lib.db
    def _file_id(self,path):
        path=Path(path).resolve();row=self.db.execute('SELECT file_item_id FROM file_location WHERE location=? AND active=1',(str(path),)).fetchone()
        if not row:raise ValueError('아직 수집된 파일 변화 기록이 없어요. 먼저 기록하고 정리해 주세요.')
        if not any(path.is_relative_to(Path(r[0]).resolve()) for r in self.db.execute('SELECT location FROM source_root WHERE enabled=1')):raise PermissionError('현재 수집 동의 범위의 파일만 사용할 수 있습니다.')
        return row[0]
    def ensure(self,path):
        recover_checkouts(self.lib,Path(path).resolve());fid=self._file_id(path)
        cursor=self.db.execute('SELECT record_id FROM pc_file_version_cursor WHERE file_item_id=?',(fid,)).fetchone()
        if cursor:return fid
        records=self.db.execute('''SELECT r.id,r.created_at FROM record r JOIN record_evidence re ON re.record_id=r.id
            JOIN activity_event a ON a.id=re.activity_event_id JOIN pc_setting s ON s.key='source:'||r.id
            WHERE a.file_item_id=? ORDER BY r.created_at,r.rowid''',(fid,)).fetchall()
        if not records:raise ValueError('아직 저장된 버전이 없어요.')
        with self.db:
            prev=None
            for r in records:
                self.db.execute('INSERT OR IGNORE INTO pc_file_version_node VALUES (?,?,?,?)',(r['id'],fid,prev,r['created_at']));prev=r['id']
            self.db.execute('INSERT OR IGNORE INTO pc_file_version_cursor VALUES (?,?)',(fid,prev))
        return fid
    def nodes(self,path):
        fid=self.ensure(path);cursor=self.db.execute('SELECT record_id FROM pc_file_version_cursor WHERE file_item_id=?',(fid,)).fetchone()[0]
        rows=self.db.execute('SELECT n.*,r.title FROM pc_file_version_node n JOIN record r ON r.id=n.record_id WHERE n.file_item_id=? ORDER BY n.created_at,n.rowid',(fid,)).fetchall()
        children={}
        for r in rows:children.setdefault(r['parent_record_id'],[]).append(r)
        by_id={r['record_id']:r for r in rows};out=[];stack=[(None,1,())]
        # Iterative depth-first walk also supports very long histories.
        while stack:
            parent,depth,branch=stack.pop()
            if parent is not None:
                row=by_id[parent];suffix='-'+'.'.join(map(str,branch)) if branch else ''
                out.append(dict(row,label=f'v{depth-1}{suffix}',depth=depth-1,current=row['record_id']==cursor))
            for i,r in reversed(list(enumerate(children.get(parent,[])))):
                tag=branch+((i,) if i else ());stack.append((r['record_id'],depth+1,tag))
        return out
    def _node(self,path,rid):
        fid=self.ensure(path)
        if not self.db.execute('SELECT 1 FROM pc_file_version_node WHERE file_item_id=? AND record_id=?',(fid,rid)).fetchone():raise ValueError('이 파일의 저장된 버전만 선택하세요.')
        row=self.db.execute('SELECT value FROM pc_setting WHERE key=?',('source:'+rid,)).fetchone()
        if not row:raise ValueError('보존한 원본을 찾을 수 없습니다.')
        return fid,json.loads(row[0])
    def _copy(self,source,target):
        created=False
        try:
            with target.open('xb') as out:
                created=True
                subprocess.run(['git','-c',f'safe.directory={self.lib.repo.as_posix()}','show',source['commit']+':'+source['repo_path']],cwd=self.lib.repo,stdout=out,stderr=subprocess.PIPE,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if digest(target)!=source['sha']:raise OSError('보존된 파일 버전의 해시를 검증하지 못했습니다.')
        except Exception:
            if created:target.unlink(missing_ok=True)
            raise
    def checkout(self,path,rid):
        raw=Path(path)
        if raw.is_symlink() or not raw.is_file():raise ValueError('일반 작업 파일만 전환할 수 있습니다.')
        path=raw.resolve();fid,source=self._node(path,rid)
        cursor=tracked_cursor(self.db,path)
        if not cursor or cursor[0]!=fid:raise ValueError('현재 작업 위치를 확인하세요.')
        if digest(path)!=cursor[2]:raise ValueError('현재 파일에 아직 기록하지 않은 수정이 있습니다. 먼저 기록하고 정리해 주세요.')
        if rid==cursor[1]:return path
        if self.db.execute("SELECT 1 FROM pc_capture_job j JOIN pc_capture_batch b ON b.id=j.batch_id WHERE b.state<>'completed' AND json_extract(j.payload_json,'$.path')=? LIMIT 1",(str(path),)).fetchone():raise ValueError('이 파일의 기록 수집이 끝난 뒤 다시 선택하세요.')
        if path.with_name('~$'+path.name).exists():raise ValueError('파일을 사용 중인 프로그램을 닫고 다시 시도하세요.')
        tmp=path.parent/('.oi-checkout-'+uid()+'.tmp')
        try:
            self._copy(source,tmp)
            if digest(path)!=cursor[2]:raise ValueError('전환 중 파일이 수정됐습니다. 먼저 기록해 주세요.')
            with self.db:self.db.execute('INSERT INTO pc_file_checkout_pending VALUES (?,?,?,?,?,?)',(fid,str(path),cursor[1],rid,cursor[2],source['sha']))
            if digest(path)!=cursor[2]:
                with self.db:self.db.execute('DELETE FROM pc_file_checkout_pending WHERE file_item_id=?',(fid,))
                raise ValueError('전환 직전 파일이 변경됐습니다. 먼저 기록해 주세요.')
            try:os.replace(tmp,path)
            finally:recover_checkouts(self.lib,path)
            return path
        finally:tmp.unlink(missing_ok=True)
    def copies(self,path,record_ids):
        path=Path(path);nodes={r['record_id']:r for r in self.nodes(path)}
        if not 1<=len(record_ids)<=3 or len(set(record_ids))!=len(record_ids):raise ValueError('비교할 버전은 최대 세 개입니다.')
        root=self.lib.home/'version_comparisons';root.mkdir(exist_ok=True);folder=Path(tempfile.mkdtemp(prefix='comparison-',dir=root));out=[]
        try:
            for rid in record_ids:
                if rid not in nodes:raise ValueError('이 파일의 버전만 비교하세요.')
                _,source=self._node(path,rid);target=folder/(path.stem+'_'+nodes[rid]['label']+path.suffix);self._copy(source,target);target.chmod(stat.S_IREAD);out.append(target)
            return folder,out
        except Exception:
            self.cleanup_comparison(folder);raise
    def cleanup_comparison(self,folder):
        folder=Path(folder);root=self.lib.home/'version_comparisons'
        if folder.is_symlink() or folder.resolve().parent!=root.resolve() or not folder.name.startswith('comparison-'):raise PermissionError('임시 비교 경로를 확인하세요.')
        if folder.exists():
            for f in folder.iterdir():
                if f.is_file() and not f.is_symlink():f.chmod(stat.S_IREAD|stat.S_IWRITE)
            shutil.rmtree(folder)
    def export(self,path,rid,destination):
        _,source=self._node(path,rid);target=Path(destination)
        if target.exists() or target.is_symlink():raise FileExistsError('이전 버전은 새 파일로만 내보냅니다.')
        self._copy(source,target)
        return target
