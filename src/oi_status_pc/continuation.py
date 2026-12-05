"""Local work-product grouping and immutable, reusable share folders."""
import json
import os
import re
import shutil
import tempfile
import subprocess
from pathlib import Path
from .core import uid, now
from .manual_work import role_folder
from .managed_workspace import digest, safe_part
from .capture_filters import skip_file, skip_dir
from .project_management import ProjectManagement

_VERSION=re.compile(r'^(.*?)[ _.-]+(?:v(?:er(?:sion)?)?|버전)[ _.-]*(\d+(?:\.\d+)*)$',re.I)

def version_key(path):
    p=Path(path); match=_VERSION.fullmatch(p.stem)
    stem=match.group(1).strip() if match else p.stem
    return (str(p.parent).casefold(),stem.casefold(),p.suffix.casefold()), tuple(map(int,match.group(2).split('.'))) if match else ()

class WorkProducts:
    def __init__(self,lib):self.lib=lib;self.pm=ProjectManagement(lib);self.db=lib.db
    def list(self,pid,limit=10000):
        root=self.pm.project_folder(pid).resolve(); nested=tuple(self.pm._nested_spaces(pid,root)); groups={}
        relations={r['source_key']:r['target_key'] for r in self.db.execute('SELECT source_key,target_key FROM pc_work_product_relation WHERE project_id=?',(pid,))}
        def group_key(key):
            seen=set()
            while key in relations and key not in seen:seen.add(key);key=relations[key]
            return key
        count=0
        for base,dirs,files in os.walk(root,followlinks=False):
            base=Path(base)
            unity_generated={'library','temp','obj','logs','usersettings'} if (base/'ProjectSettings'/'ProjectVersion.txt').is_file() else set()
            dirs[:]=sorted([d for d in dirs if not d.startswith('.') and d.casefold() not in unity_generated and not skip_dir(base/d,nested) and (base!=root or d not in ('참고자료','공유·제출'))],key=lambda d:(d!='작업',d.casefold()))
            for name in files:
                p=base/name
                if name.startswith('.') or name=='AGENTS.md' or skip_file(p):continue
                if count>=limit:break
                try:
                    st=p.stat();relative=p.relative_to(root).as_posix()
                    key,num=version_key(Path(relative)); stable=json.dumps(key,ensure_ascii=False)
                    groups.setdefault(group_key(stable),[]).append({'path':relative,'name':name,'version':num,'mtime':st.st_mtime_ns,'original_key':stable})
                    count+=1
                except OSError:continue
            if count>=limit:break
        choices={r['product_key']:r['path'] for r in self.db.execute('SELECT product_key,path FROM pc_work_product_choice WHERE project_id=?',(pid,))}
        out=[]
        for key,members in groups.items():
            same_pattern=len({r['original_key'] for r in members})==1
            members.sort(key=lambda row:(row['version'],row['mtime'],row['path']) if same_pattern else ((),row['mtime'],row['path']),reverse=True)
            current=next((r for r in members if r['path']==choices.get(key)),members[0]);name=json.loads(key)[1]
            out.append({'key':key,'name':name,'current':current,'members':members,'pinned':current['path']==choices.get(key),'latest':members[0]})
        return sorted(out,key=lambda g:g['current']['mtime'],reverse=True)
    def pin(self,pid,key,path):
        if not any(g['key']==key and any(m['path']==path for m in g['members']) for g in self.list(pid)):raise ValueError('현재 프로젝트의 작업 버전을 선택하세요.')
        with self.db:self.db.execute('INSERT OR REPLACE INTO pc_work_product_choice VALUES (?,?,?,?)',(pid,key,path,now()))
    def merge(self,pid,source_key,target_key):
        groups={g['key']:g for g in self.list(pid)}
        if source_key==target_key or source_key not in groups or target_key not in groups:raise ValueError('서로 다른 두 작업물을 선택하세요.')
        with self.db:
            for original in {r['original_key'] for r in groups[source_key]['members']}:
                self.db.execute('INSERT OR REPLACE INTO pc_work_product_relation VALUES (?,?,?,?)',(pid,original,target_key,now()))
            self.db.execute('DELETE FROM pc_work_product_choice WHERE project_id=? AND product_key=?',(pid,source_key))
    def separate(self,pid,original_key):
        with self.db:self.db.execute('DELETE FROM pc_work_product_relation WHERE project_id=? AND source_key=?',(pid,original_key))
    def unpin(self,pid,key):
        with self.db:self.db.execute('DELETE FROM pc_work_product_choice WHERE project_id=? AND product_key=?',(pid,key))
    def open_path(self,pid,relative):
        if not any(m['path']==relative for g in self.list(pid) for m in g['members']):raise ValueError('현재 작업 영역의 파일만 열 수 있습니다.')
        return self.pm._inside(pid,self.pm.project_folder(pid)/relative)

class ShareRooms:
    def __init__(self,lib):self.lib=lib;self.db=lib.db;self.pm=ProjectManagement(lib)
    def rooms(self,pid):return self.db.execute('SELECT * FROM pc_share_room WHERE project_id=? ORDER BY updated_at DESC',(pid,)).fetchall()
    def room(self,sid):
        row=self.db.execute('SELECT * FROM pc_share_room WHERE id=?',(sid,)).fetchone()
        if not row:raise ValueError('공유 채팅방을 선택하세요.')
        return row
    def create(self,pid,title,existing=None):
        title=title.strip()
        if not title:raise ValueError('공유 목적을 입력하세요.')
        root=role_folder(self.pm,pid,'공유·제출');sid=uid()
        if existing:
            folder=Path(existing)
            if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent!=root:raise ValueError('공유·제출 바로 아래의 기존 폴더를 선택하세요.')
            folder=folder.resolve()
        else:
            folder=root/(safe_part(title)+'-'+sid[:8]);folder.mkdir()
        with self.db:self.db.execute('INSERT INTO pc_share_room VALUES (?,?,?,?,?,?)',(sid,pid,title,folder.name,json.dumps({'turns':[],'selected':[],'auto_title':not bool(existing)},ensure_ascii=False),now()))
        return sid
    def update(self,sid,state,title=None):
        row=self.room(sid);title=(title if title is not None else row['title']).strip()
        if not title:raise ValueError('채팅방 이름을 입력하세요.')
        with self.db:self.db.execute('UPDATE pc_share_room SET title=?,payload=?,updated_at=? WHERE id=?',(title,json.dumps(state,ensure_ascii=False),now(),sid))
    def folder(self,sid):
        row=self.room(sid);root=role_folder(self.pm,row['project_id'],'공유·제출');folder=root/row['relative_folder']
        if folder.is_symlink() or not folder.is_dir() or folder.resolve().parent!=root:raise ValueError('공유 폴더가 이동되었거나 접근할 수 없습니다.')
        return folder
    def revisions(self,sid):return self.db.execute('SELECT * FROM pc_share_revision WHERE room_id=? ORDER BY number DESC',(sid,)).fetchall()
    def local_candidate(self,pid,path):
        raw=Path(path);root=self.pm.project_folder(pid).resolve()
        if raw.is_symlink():raise ValueError('연결 파일은 공유하지 않습니다.')
        path=self.pm._inside(pid,raw)
        if not path.is_file() or path.is_relative_to(root/'공유·제출'):raise ValueError('작업물 또는 참고자료를 선택하세요.')
        return {'kind':'local','path':path.relative_to(root).as_posix(),'name':path.name,'sha256':digest(path)}
    def captured_candidate(self,rid,commit):
        from .mcp_server import CapturedLibrary
        reader=CapturedLibrary(self.lib.home); source=reader.source(rid)
        if source['commit']!=commit:raise ValueError('원본 기록 버전을 확인하세요.')
        return {'kind':'captured','record_id':rid,'commit':commit,'name':Path(source['path']).name}
    def draft_context(self,pid,selected,limit=120):
        root=self.pm.project_folder(pid);groups=WorkProducts(self.lib).list(pid);paths=[];seen=set()
        from .ai_input_policy import SECRET_NAMES, SECRET_SUFFIXES
        def add(path,label,product=None):
            name=Path(path).name.casefold()
            if name.startswith('.') or name in SECRET_NAMES or Path(name).suffix in SECRET_SUFFIXES:return
            if path not in seen and len(paths)<limit:
                seen.add(path);paths.append({'id':f'local:{len(paths)}','path':path,'name':Path(path).name,'role':label,'work_product':product['name'] if product else None,'is_latest':bool(product and path==product['latest']['path'])})
        # Offer actual current/newest working versions first and then remaining versions.
        for g in groups:
            add(g['current']['path'],'현재 작업',g);add(g['latest']['path'],'최신 버전',g)
        for g in groups:
            for m in g['members']:add(m['path'],'이전 버전',g)
        reference=root/'참고자료'
        if reference.is_dir():
            for base,dirs,files in os.walk(reference,followlinks=False):
                base=Path(base);dirs[:]=[d for d in dirs if not d.startswith('.') and not skip_dir(base/d,())]
                for name in files:
                    if not skip_file(base/name):add((base/name).relative_to(root).as_posix(),'참고자료')
                if len(paths)>=limit:break
        return {'existing':[dict(id=f'existing:{i}',name=item['name'],path=item.get('path'),record_id=item.get('record_id'),commit=item.get('commit')) for i,item in enumerate(selected)],'local':paths}
    def resolve_draft(self,pid,previous,context,result):
        """Resolve model IDs to verified current-project files or captured versions, never arbitrary paths."""
        if not isinstance(result,dict) or not isinstance(result.get('selection'),list):raise ValueError('공유 자료 목록 응답을 확인하지 못했습니다.')
        selection=result['selection']
        if len(selection)>100 or any(not isinstance(x,str) for x in selection) or len(set(selection))!=len(selection):raise ValueError('공유 자료 목록이 올바르지 않습니다.')
        existing={f'existing:{i}':item for i,item in enumerate(previous)}
        local={r['id']:r for r in context['local']}
        captured={'record:'+r['record_id']:r for r in result.get('results',[])}
        out=[];keys=set()
        for key in selection:
            if key in existing:item=existing[key]
            elif key in local:item=self.local_candidate(pid,self.pm.project_folder(pid)/local[key]['path'])
            elif key in captured:
                r=captured[key];item=self.captured_candidate(r['record_id'],r['commit'])
            else:raise ValueError('AI가 확인되지 않은 자료를 선택했습니다.')
            identity=(item['kind'],item.get('path'),item.get('record_id'),item.get('commit'))
            if identity not in keys:out.append(item);keys.add(identity)
        return out
    def publish(self,sid,selections):
        row=self.room(sid);folder=self.folder(sid)
        if not selections:raise ValueError('공유할 자료를 하나 이상 선택하세요.')
        if len(selections)>100:raise ValueError('한 번에 100개 이하의 자료를 선택하세요.')
        last=self.revisions(sid);number=(last[0]['number'] if last else 0)+1
        final=folder/f'공유본 v{number:03d}'
        while final.exists():number+=1;final=folder/f'공유본 v{number:03d}'
        # Prepare in a hidden sibling; an existing published revision is never modified.
        scratch=Path(tempfile.mkdtemp(prefix='.oi-share-',dir=folder)); manifest=[]
        try:
            for item in selections:
                if item['kind']=='local':
                    current=self.local_candidate(row['project_id'],self.pm.project_folder(row['project_id'])/item['path'])
                    if current['sha256']!=item['sha256']:raise ValueError(f"{item['name']}이(가) 변경됐습니다. 최신 버전을 다시 선택하세요.")
                    source=self.pm.project_folder(row['project_id'])/current['path']; reader=None
                elif item['kind']=='captured':
                    from .mcp_server import CapturedLibrary
                    reader=CapturedLibrary(self.lib.home);current=self.captured_candidate(item['record_id'],item['commit']);source=reader.source(item['record_id'])
                else:raise ValueError('지원하지 않는 공유 항목입니다.')
                name=Path(current['name']);original=Path(safe_part(name.stem)+name.suffix);target=scratch/original
                i=2
                while target.exists():target=scratch/f'{original.stem} ({i}){original.suffix}';i+=1
                with target.open('xb') as stream:
                    if reader:
                        subprocess.run(['git','-c',f'safe.directory={reader.repo.as_posix()}','show',source['commit']+':'+source['repo_path']],cwd=reader.repo,stdout=stream,stderr=subprocess.PIPE,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
                    else:
                        with source.open('rb') as src:shutil.copyfileobj(src,stream,1024*1024)
                sha=digest(target)
                if current.get('sha256') and current['sha256']!=sha:raise OSError('파일을 읽는 동안 내용이 변경되었습니다.')
                manifest.append(dict(current,export_name=target.name,sha256=sha))
            scratch.rename(final)
            with self.db:self.db.execute('INSERT INTO pc_share_revision VALUES (?,?,?,?,?)',(sid,number,final.name,json.dumps(manifest,ensure_ascii=False),now()))
            self.update(sid,json.loads(row['payload']))
            return final
        finally:
            if scratch.exists():shutil.rmtree(scratch)
