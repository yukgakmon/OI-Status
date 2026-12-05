# SPDX-License-Identifier: GPL-3.0-only
"""Selective, versioned personal Resource wiki backed by captured evidence."""
import hashlib
from contextlib import nullcontext
import os
import sqlite3
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from .core import uid, now
from .managed_workspace import ManagedWorkspace, digest, safe_part


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())


def sha(data): return hashlib.sha256(data).hexdigest()


class ResourceWiki:
    def __init__(self, library):
        self.lib=library
        self.db=library.db
        self.managed=ManagedWorkspace(library)

    def _ensure(self, resource_id):
        row=self.db.execute("SELECT * FROM para_space WHERE id=? AND kind='Recource'",(resource_id,)).fetchone()
        if not row: raise ValueError('Resource를 선택하세요.')
        stamp=now()
        self.db.execute('INSERT OR IGNORE INTO pc_resource_wiki VALUES (?,0,?,?)',(resource_id,stamp,stamp))
        return row

    def topic(self, name, topic_key=None, parents=(), *, created_by="user", state="active", transaction=True):
        """Reuse one ID across parents. Homonyms may use explicit distinct topic keys."""
        name=name.strip(); key=normalized(topic_key or name)
        if created_by not in ('user','ai') or state not in ('active','proposed'): raise ValueError('Invalid Resource creator/state')
        if not name or not key or len(name)>120 or len(key)>180:
            raise ValueError('Resource 주제 이름을 확인하세요.')
        if '/' in name or '\\' in name: raise ValueError('주제 이름에는 경로 구분자를 사용할 수 없습니다.')
        safe_part(name)
        with (self.db if transaction else nullcontext()):
            row=self.db.execute('SELECT resource_id FROM pc_resource_identity WHERE topic_key=?',(key,)).fetchone()
            if row: rid=row[0]
            else:
                old=[r['id'] for r in self.db.execute("SELECT id,name FROM para_space WHERE kind='Recource'")
                     if normalized(r['name'])==key]
                if len(old)>1: raise ValueError('동일한 기존 Resource가 둘 이상입니다. 먼저 연결을 검토하세요.')
                rid=old[0] if old else uid()
                if not old:
                    self.db.execute("INSERT INTO para_space(id,kind,name,grouping_criterion,state,created_by) VALUES (?,'Recource',?,?,?,?)",(rid,name,'재사용할 지식과 경험',state,created_by))
                self.db.execute('INSERT INTO pc_resource_identity VALUES (?,?)',(rid,key))
            self._ensure(rid)
            for parent in parents:
                self._edge(parent,rid,'resource_parent','관련 지식 주제')
        return rid

    def _edge(self, parent, child, relation, reason, at=None):
        self.db.execute('''INSERT INTO pc_para_edge(parent_id,child_id,relation,reason,created_at) VALUES (?,?,?,?,?)
            ON CONFLICT(parent_id,child_id,relation) DO NOTHING''',(parent,child,relation,reason,at or now()))

    def _sources(self, record_id, unit_id, context_id):
        """Resolve confirmed origins from DB, never from a model's claimed project name."""
        if not record_id and not unit_id: raise ValueError('원본 기록 또는 작업 근거가 필요합니다.')
        origins=set()
        if record_id:
            if not self.db.execute("SELECT 1 FROM record WHERE id=? AND state<>'hidden'",(record_id,)).fetchone():
                raise ValueError('존재하는 기록을 선택하세요.')
            origins.update(r[0] for r in self.db.execute("SELECT p.id FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND l.state='confirmed' AND p.kind IN ('Project','Area','Archive')",(record_id,)))
        if unit_id:
            unit=self.db.execute('SELECT project_id FROM pc_work_unit WHERE id=?',(unit_id,)).fetchone()
            if not unit: raise ValueError('존재하는 작업 기록을 선택하세요.')
            if record_id and not self.db.execute('SELECT 1 FROM pc_work_unit_record WHERE unit_id=? AND record_id=?',(unit_id,record_id)).fetchone():
                raise ValueError('해당 작업의 원본만 함께 연결할 수 있습니다.')
            origins.add(unit[0])
            if context_id and not self.db.execute('SELECT 1 FROM pc_work_context WHERE id=? AND unit_id=?',(context_id,unit_id)).fetchone():
                raise ValueError('해당 작업의 맥락을 선택하세요.')
        elif context_id: raise ValueError('맥락에는 작업이 필요합니다.')
        return sorted(origins) or [None]

    def contribute(self, resource_id, entry_key, kind, body, *, record_id=None, unit_id=None, context_id=None, author='user', replace=False, link_state='confirmed', origin_project_ids=(), initial_at=None, transaction=True):
        """Retain every distinct source/version; duplicate processing is a no-op."""
        key=normalized(entry_key); body=body.strip()
        if kind not in ('reference','asset','learning') or not key or not body or len(body)>15000:
            raise ValueError('Resource 항목이 올바르지 않습니다.')
        if author not in ('user','ai_agent','ai_suggestion'): raise ValueError('출처 작성자가 올바르지 않습니다.')
        if kind=='asset' and not record_id: raise ValueError('실제 파일 기록이 필요합니다.')
        if link_state not in ('confirmed','proposed'):raise ValueError('Invalid Resource link state')
        origins=set(self._sources(record_id,unit_id,context_id))-{None}
        for origin in origin_project_ids:
            if not record_id or not self.db.execute("SELECT 1 FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND p.id=? AND p.kind IN ('Project','Area','Archive') AND l.state IN ('proposed','confirmed')",(record_id,origin)).fetchone():raise ValueError('Invalid Resource origin')
            origins.add(origin)
        origins=sorted(origins) or [None]
        source_base='|'.join((record_id or '',unit_id or '',context_id or ''))
        stamp=now()
        with (self.db if transaction else nullcontext()):
            self._ensure(resource_id)
            row=self.db.execute('SELECT * FROM pc_resource_entry WHERE resource_id=? AND entry_key=?',(resource_id,key)).fetchone()
            if row and row['kind']==kind and self.db.execute(
                    'SELECT 1 FROM pc_resource_worklog w JOIN pc_resource_evidence e ON e.entry_id=w.entry_id AND e.revision=w.revision WHERE w.entry_id=? AND w.new_body=? AND e.source_key LIKE ?',
                    (row['id'],body,source_base+'|%')).fetchone():
                # Keep historical revisions intact, including when later sources have revised this entry.
                if row['body']!=body: return row['id']
            if row and (row['kind']!=kind or (row['body']!=body and (not replace or row['author']=='user' and author!='user'))):
                # Different observations need not overwrite established or user-authored knowledge.
                key=key+':'+sha((kind+'\0'+body).encode())[:16]
                row=self.db.execute('SELECT * FROM pc_resource_entry WHERE resource_id=? AND entry_key=?',(resource_id,key)).fetchone()
            if row:
                eid=row['id']; revision=row['revision']; action=None; old_body=None
                if row['body']!=body:
                    # Replaying an earlier source must never revert a later revision.
                    if self.db.execute('SELECT 1 FROM pc_resource_evidence WHERE entry_id=? AND source_key LIKE ? LIMIT 1',(eid,source_base+'|%')).fetchone():
                        return eid
                    old_body=row['body']; revision+=1; action='updated'
                    self.db.execute('UPDATE pc_resource_entry SET body=?,author=?,revision=?,updated_at=? WHERE id=?',(body,author,revision,stamp,eid))
            else:
                eid=uid(); revision=1; action='added'; old_body=None
                self.db.execute('INSERT INTO pc_resource_entry VALUES (?,?,?,?,?,?,?,?)',(eid,resource_id,key,kind,body,author,revision,stamp))
            added=0
            for origin in origins:
                sk=source_base+'|'+(origin or '')
                if self.db.execute('SELECT 1 FROM pc_resource_evidence WHERE entry_id=? AND source_key=?',(eid,sk)).fetchone(): continue
                self.db.execute('INSERT INTO pc_resource_evidence VALUES (?,?,?,?,?,?,?,?,?)',(uid(),eid,revision,sk,record_id,unit_id,context_id,origin,stamp)); added+=1
                if origin: self._edge(origin,resource_id,'resource_reference','재사용 지식의 출처',initial_at)
            if record_id:
                self.db.execute("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by,history_initial_at) VALUES (?,?,?,?,?,?,?) ON CONFLICT(record_id,para_space_id) DO NOTHING",(uid(),record_id,resource_id,'Resource 재사용 근거',link_state,'user' if author=='user' else 'ai',initial_at))
            if action or added:
                self.db.execute('INSERT INTO pc_resource_worklog(resource_id,entry_id,action,old_body,new_body,revision,occurred_at) VALUES (?,?,?,?,?,?,?)',(resource_id,eid,action or 'source_added',old_body,body,revision,stamp))
                self.db.execute('UPDATE pc_resource_wiki SET revision=revision+1,updated_at=? WHERE resource_id=?',(stamp,resource_id))
        return eid

    def from_context(self, resource_id, context_id, entry_key, *, replace=False):
        c=self.db.execute('SELECT * FROM pc_work_context WHERE id=?',(context_id,)).fetchone()
        if not c or c['kind'] not in ('learning','result','reason','decision','feedback'):
            raise ValueError('재사용할 학습·결과·판단 근거를 선택하세요.')
        return self.contribute(resource_id,entry_key,'learning',c['body'],unit_id=c['unit_id'],context_id=context_id,author=c['author'],replace=replace)

    def entries(self, resource_id):
        return self.db.execute('SELECT * FROM pc_resource_entry WHERE resource_id=? ORDER BY kind,entry_key',(resource_id,)).fetchall()

    def evidence(self, entry_id):
        return self.db.execute('''SELECT e.*,p.name AS project_name,r.title AS record_title,u.title AS work_title
            FROM pc_resource_evidence e LEFT JOIN para_space p ON p.id=e.project_id LEFT JOIN record r ON r.id=e.record_id
            LEFT JOIN pc_work_unit u ON u.id=e.work_unit_id WHERE e.entry_id=? ORDER BY e.revision,e.added_at,e.id''',(entry_id,)).fetchall()

    def log(self, resource_id):
        return self.db.execute('SELECT * FROM pc_resource_worklog WHERE resource_id=? ORDER BY id',(resource_id,)).fetchall()

    def find(self, query):
        return self.db.execute('''SELECT DISTINCT p.id,p.name FROM para_space p LEFT JOIN pc_resource_entry e ON e.resource_id=p.id
            WHERE p.kind='Recource' AND (p.name LIKE ? OR e.body LIKE ?) ORDER BY p.name''',('%'+query+'%','%'+query+'%')).fetchall()

    def _root(self):
        saved=self.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        if not saved: return None
        root=self.managed._workspace_root(saved[0]); self.managed._target_root(root); return root

    def folder(self, resource_id):
        with self.db: self._ensure(resource_id)
        root=self._root()
        if root is None: return None
        folder=root/self.managed._space_path(resource_id)
        if not folder.resolve().is_relative_to(root.resolve()): raise PermissionError('Resource 폴더가 관리 공간을 벗어났습니다.')
        folder.mkdir(parents=True,exist_ok=True)
        return folder

    def render(self, resource_id):
        """Generate human-readable Markdown from DB; do not overwrite manual edits."""
        folder=self.folder(resource_id)
        if folder is None: return None
        name=self.db.execute('SELECT name FROM para_space WHERE id=?',(resource_id,)).fetchone()[0]
        wiki=[f'# {name}','','> Resource 개인 위키 · 출처가 있는 지식과 경험의 초안','']
        for e in self.entries(resource_id):
            wiki.extend([f"## {e['entry_key']} [{e['kind']}]",e['body'],f"- 작성: {e['author']} / 버전: {e['revision']}"])
            for source in self.evidence(e['id']):
                if source['revision']!=e['revision']: continue
                origin=source['project_name'] or '독립 자료'
                wiki.append(f"- 출처: {origin} · {source['record_title'] or source['work_title'] or ''} (record={source['record_id'] or '-'}, work={source['work_unit_id'] or '-'}, context={source['context_id'] or '-'})")
            wiki.append('')
        worklog=[f'# {name} · Worklog','']
        for e in self.log(resource_id):
            worklog.extend([f"## {e['occurred_at']} · {e['action']} · v{e['revision']}",f"- 항목: {e['entry_id']}"])
            if e['old_body']: worklog.append('이전: '+e['old_body'])
            worklog.extend(['현재: '+e['new_body'],''])
        written=[]
        for kind,lines in (('wiki',wiki),('worklog',worklog)):
            data=('\n'.join(lines)+'\n').encode('utf-8'); fingerprint=sha(data)
            old=self.db.execute('SELECT * FROM pc_resource_projection WHERE resource_id=? AND kind=?',(resource_id,kind)).fetchone()
            path=Path(old['path']) if old else folder/('OI_Wiki.md' if kind=='wiki' else 'OI_Worklog.md')
            if path.parent.resolve()!=folder.resolve(): path=folder/path.name; old=None
            if path.is_symlink() or (path.exists() and (not old or digest(path)!=old['sha256'])):
                path=folder/(path.stem+'_'+uid()[:8]+'.md')
            if not path.exists() or digest(path)!=fingerprint:
                with tempfile.NamedTemporaryFile(dir=folder,suffix='.tmp',delete=False) as out:
                    temp=Path(out.name); out.write(data)
                try: os.replace(temp,path)
                finally: temp.unlink(missing_ok=True)
            with self.db:
                self.db.execute('INSERT INTO pc_resource_projection VALUES (?,?,?,?) ON CONFLICT(resource_id,kind) DO UPDATE SET path=excluded.path,sha256=excluded.sha256',(resource_id,kind,str(path),fingerprint))
                self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('oi-generated:'+str(path),fingerprint))
            written.append(path)
        return tuple(written)

    def _copy_version(self, record_id, folder):
        source=self.lib.source(record_id); name=safe_part(Path(source['path']).name)
        if not folder.resolve().is_relative_to(self._root().resolve()): raise PermissionError('관리 작업 폴더만 사용할 수 있습니다.')
        folder.mkdir(parents=True,exist_ok=True)
        target=folder/name
        if target.exists() or target.is_symlink(): target=folder/(Path(name).stem+'_'+uid()[:8]+Path(name).suffix)
        with tempfile.NamedTemporaryFile(dir=folder,suffix='.tmp',delete=False) as out:
            temp=Path(out.name)
            try:
                spec=source['commit']+':'+source['repo_path']
                subprocess.run(['git','-c',f'safe.directory={self.lib.repo.as_posix()}','show',spec],cwd=self.lib.repo,stdout=out,stderr=subprocess.PIPE,check=True,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            except BaseException:
                out.close(); temp.unlink(missing_ok=True); raise
        try:
            if digest(temp)!=source['sha']: raise OSError('복사본의 원본 해시가 다릅니다.')
            # Windows rename does not overwrite existing targets; verify before rename on every platform.
            if target.exists() or target.is_symlink(): raise FileExistsError(str(target))
            temp.rename(target)
        finally: temp.unlink(missing_ok=True)
        return target, source['sha']

    def materialize_asset(self, resource_id, record_id):
        if not self.db.execute('''SELECT 1 FROM pc_resource_entry e JOIN pc_resource_evidence v ON v.entry_id=e.id
            WHERE e.resource_id=? AND e.kind='asset' AND v.record_id=?''',(resource_id,record_id)).fetchone():
            raise ValueError('먼저 재사용할 자료로 연결하세요.')
        saved=self.db.execute('SELECT * FROM pc_resource_asset WHERE resource_id=? AND record_id=?',(resource_id,record_id)).fetchone()
        if saved:
            path=Path(saved['path'])
            if path.exists() and not path.is_symlink() and digest(path)==saved['sha256']: return path
            raise ValueError('기존 Resource 사본이 변경됐거나 없어졌습니다. 원본을 덮어쓰지 않습니다.')
        folder=self.folder(resource_id)
        if folder is None: raise ValueError('PARA 관리 작업 공간을 먼저 설정하세요.')
        target,hash_value=self._copy_version(record_id,folder/'자료')
        with self.db:
            self.db.execute('INSERT INTO pc_resource_asset VALUES (?,?,?,?,?)',(resource_id,record_id,str(target),hash_value,now()))
            self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('oi-generated:'+str(target),hash_value))
            self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('origin:'+str(target),record_id))
        return target

    def copy_to_project(self, resource_id, project_id, record_id):
        if not self.db.execute('''SELECT 1 FROM pc_resource_entry e JOIN pc_resource_evidence v ON v.entry_id=e.id
            WHERE e.resource_id=? AND e.kind IN ('asset','reference') AND v.record_id=?''',(resource_id,record_id)).fetchone():
            raise ValueError('Resource에 연결된 자료만 가져올 수 있습니다.')
        saved=self.db.execute('SELECT path FROM pc_resource_use WHERE project_id=? AND resource_id=? AND record_id=?',(project_id,resource_id,record_id)).fetchone()
        if saved:
            path=Path(saved[0])
            if not path.is_file() or path.is_symlink():
                raise ValueError('Saved project copy is missing or moved; review its location.')
            return path # the user's edited copy is theirs; never overwrite it
        from .project_management import ProjectManagement
        folder=ProjectManagement(self.lib).project_folder(project_id)
        target,_=self._copy_version(record_id,folder/'참고자료')
        with self.db:
            self._edge(project_id,resource_id,'resource_reference','프로젝트에 자료 재사용')
            self.db.execute('INSERT INTO pc_resource_use VALUES (?,?,?,?,?)',(project_id,resource_id,record_id,str(target),now()))
            self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('origin:'+str(target),record_id))
        return target

    def apply_proposals(self, proposals, targets, completed_calls):
        """Use only the evidence available in the existing analysis call; no extra AI."""
        allowed={t['id']:t for t in targets}
        read_ids={rid for tool,rid in completed_calls
                  if tool in ('get_file_change','get_image','get_pdf_page') and rid}
        result={'accepted':0,'rejected':0,'projection_errors':0}
        touched=set()
        for p in proposals:
            if not isinstance(p,dict) or set(p)!={'record_id','topic','entry_key','kind','body','basis'} or any(not isinstance(v,str) for v in p.values()):
                result['rejected']+=1; continue
            rid=p['record_id']; target=allowed.get(rid)
            if not target or p['kind'] not in ('reference','learning') or p['basis'] not in ('metadata','content'):
                result['rejected']+=1; continue
            if not p['entry_key'].strip() or not p['body'].strip() or len(p['body'])>15000:
                result['rejected']+=1; continue
            if p['basis']=='content' and (rid not in read_ids or target['ai_input_action']!='content_on_demand'):
                result['rejected']+=1; continue
            if p['basis']=='metadata' and p['kind']!='reference':
                result['rejected']+=1; continue
            try:
                resource=self.topic(p['topic'],created_by='ai')
                body=p['body'] if p['basis']=='content' else '자료 참조 (본문 미확인): '+target['relative_path']
                self.contribute(resource,p['entry_key'],p['kind'],body,record_id=rid,author='ai_suggestion')
            except (ValueError,sqlite3.IntegrityError):
                result['rejected']+=1; continue
            result['accepted']+=1; touched.add(resource)
        for resource in touched:
            try: self.render(resource)
            except (OSError,ValueError): result['projection_errors']+=1
        return result
