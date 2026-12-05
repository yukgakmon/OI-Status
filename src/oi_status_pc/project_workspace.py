# SPDX-License-Identifier: GPL-3.0-only
"""Local project-start and progress orchestration. Never infer a user's intent or score."""
import json
import os
import subprocess
import tempfile
from pathlib import Path
from .core import uid, now
from .project_management import ProjectManagement, work_day
from .resource_wiki import ResourceWiki, normalized
from .managed_workspace import safe_part, digest
from .work_records import WorkRecords, CONTEXT_KINDS
from .manual_work import ROLES, role_folder, template_role, initial_document

TEMPLATES = {
    'study': ('학습·시험', ('강의자료','학습자료','문제풀이'), ('시험','토익','자격증','공부','학습','toeic','exam')),
    'assignment': ('과제·발표', ('참고자료','작업물','제출물'), ('과제','발표','보고서','assignment','presentation')),
    'development': ('개발', ('기획','기술자료','테스트'), ('개발','프로그래밍','코딩','소프트웨어','python','github','development')),
    'creative': ('창작·콘텐츠', ('소재','대본','제작물'), ('유튜브','영상','블로그','창작','글쓰기','youtube','video')),
    'research': ('창업·탐색·검증', ('참고자료','조사','실험'), ('창업','연구','가설','검증','research','startup')),
    'free': ('자유 프로젝트', (), ()),
}

class ProjectWorkspace:
    def __init__(self,library):
        self.lib=library; self.db=library.db
        self.pm=ProjectManagement(library); self.work=WorkRecords(library); self.wiki=ResourceWiki(library)
        self.structure=self.pm.structure

    def profile(self,pid):
        return self.db.execute('SELECT * FROM pc_project_profile WHERE project_id=?',(pid,)).fetchone()

    def proposal(self,name,intent,parent=None,template=None):
        text=normalized(name+' '+intent)
        previous=self.profile(parent) if parent else None
        if previous is None:
            candidates=self.db.execute('SELECT p.*,s.name FROM pc_project_profile p JOIN para_space s ON s.id=p.project_id').fetchall()
            previous=next((r for r in candidates if len(normalized(r['name'])) >= 3 and normalized(r['name']) in text),None)
        if template is None:
            template=previous['template'] if previous else next((k for k,v in TEMPLATES.items() if any(t in text for t in v[2])),'free')
        if template not in TEMPLATES: raise ValueError('프로젝트 유형을 확인하세요.')
        folders=json.loads(previous['folder_plan_json']) if previous and previous['template']==template else list(TEMPLATES[template][1])
        return dict(template=template,folders=folders,previous=bool(previous and previous['template']==template),
                    resources=self.relevant_resources(text,parent))

    def relevant_resources(self,text,parent=None):
        """Conservative local suggestions; existing linked topics are inherited by a child."""
        text=normalized(text)
        ids={r['id'] for r in self.structure.children(parent,'resource_reference')} if parent else set()
        rows=self.db.execute("SELECT id,name FROM para_space WHERE kind='Recource' AND state<>'closed' ORDER BY name").fetchall()
        return [dict(r) for r in rows if r['id'] in ids or (len(normalized(r['name']))>=2 and normalized(r['name']) in text)][:20]

    def ai_input(self,name,intent,parent=None,existing=None):
        local=self.proposal(name,intent,parent)
        rows=self.db.execute("SELECT p.id,p.name FROM para_space p LEFT JOIN pc_resource_wiki w ON w.resource_id=p.id WHERE p.kind='Recource' AND p.state<>'closed' ORDER BY w.updated_at DESC,p.name LIMIT 100").fetchall()
        all_topics={r['id']:dict(r) for r in rows}
        all_topics.update({r['id']:r for r in local['resources']})
        if existing:
            saved=self.profile(existing)
            if saved: local['folders']=json.loads(saved['folder_plan_json'])
        return dict(name=name,intent=intent,local=local,resources=list(all_topics.values()),
                    templates={k:{'name':v[0],'suggested_folders':list(v[1])} for k,v in TEMPLATES.items()})

    @staticmethod
    def validate_ai_plan(answer,payload):
        if not isinstance(answer,dict) or set(answer)!={'template','folders','resource_ids'}: raise ValueError('AI 계획 형식이 올바르지 않습니다.')
        if answer['template'] not in TEMPLATES: raise ValueError('AI 프로젝트 유형을 확인할 수 없습니다.')
        folders=answer['folders']; refs=answer['resource_ids']
        if not isinstance(folders,list) or len(folders)>12 or not isinstance(refs,list) or len(refs)>20: raise ValueError('AI 계획 항목이 너무 많습니다.')
        if any(not isinstance(f,str) or safe_part(f)!=f or f.startswith('.') or '/' in f or chr(92) in f for f in folders):
            raise ValueError('AI 계획에 안전하지 않은 폴더 이름이 있습니다.')
        candidates={r['id']:r for r in payload['resources']}
        if any(not isinstance(r,str) or r not in candidates for r in refs): raise ValueError('AI가 존재하지 않는 Resource를 제안했습니다.')
        return dict(template=answer['template'],folders=list(dict.fromkeys(folders)),resources=[candidates[r] for r in dict.fromkeys(refs)])

    @staticmethod
    def ai_plan(payload):
        from .codex_cli import resolve_codex,login_required
        cli=resolve_codex()
        if not cli:raise RuntimeError('Codex CLI를 찾지 못했습니다. 기본 제안을 사용하세요.')
        schema={'type':'object','required':['template','folders','resource_ids'],'additionalProperties':False,'properties':{
            'template':{'type':'string','enum':list(TEMPLATES)},'folders':{'type':'array','items':{'type':'string'}},'resource_ids':{'type':'array','items':{'type':'string'}}}}
        prompt='사용자가 하는 일을 더 쉽게 시작하게 하는 프로젝트 폴더와 관련 Resource를 제안하세요. 시작 이유는 사용자 원문입니다. 결과물·의도를 지어내지 마세요. 익숙한 개인 방식 우선, 필요한 폴더만 최소 구성, 관련 Resource ID만 선택. 파일을 읽거나 실제 변경하지 않고 JSON만 반환하세요.\n'+json.dumps(payload,ensure_ascii=False)
        with tempfile.TemporaryDirectory(prefix='oi-project-plan-') as scratch:
            base=Path(scratch)
            (base/'schema.json').write_text(json.dumps(schema),encoding='utf-8')
            cmd=[cli.executable,'exec','--ignore-user-config','--ephemeral','--skip-git-repo-check','--sandbox','read-only','-C',scratch,'-m',os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),'--output-schema',str(base/'schema.json'),'-o',str(base/'answer.json'),'-']
            result=subprocess.run(cmd,input=prompt.encode('utf-8'),capture_output=True,env=cli.env,cwd=scratch,timeout=120,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            if result.returncode:
                if login_required(result.stdout+result.stderr):raise RuntimeError('Codex 로그인 세션이 없습니다.')
                raise RuntimeError('AI 계획을 받지 못했습니다. 기본 제안을 사용할 수 있습니다.')
            answer=json.loads((base/'answer.json').read_text(encoding='utf-8'))
        return ProjectWorkspace.validate_ai_plan(answer,payload)

    def confirm(self,pid,intent,template='free',folders=(),resources=()):
        intent=intent.strip()
        if not intent or template not in TEMPLATES: raise ValueError('시작 이유를 입력하세요.')
        space=self.db.execute("SELECT * FROM para_space WHERE id=? AND kind='Project' AND state<>'closed'",(pid,)).fetchone()
        if not space: raise ValueError('진행 중인 Project를 선택하세요.')
        folders=list(dict.fromkeys(safe_part(str(f)) for f in folders if str(f).strip()))
        valid=[r[0] for r in self.db.execute("SELECT id FROM para_space WHERE kind='Recource'")]
        if any(r not in valid for r in resources): raise ValueError('Resource를 확인하세요.')
        folder=self.pm.project_folder(pid)
        for role in ROLES: role_folder(self.pm,pid,role)
        for name in folders:
            # No migration or modification to existing user files.
            if name in ROLES: continue
            parent=role_folder(self.pm,pid,template_role(name))
            child=folder/name if (folder/name).exists() else parent/name
            if not child.exists(): self.pm.create_folder(pid,parent,name)
            elif not child.is_dir() or child.is_symlink(): raise ValueError('폴더 이름이 기존 파일과 충돌합니다: '+name)
        old=self.profile(pid)
        with self.db:
            if space['grouping_criterion']!=intent:
                self.db.execute("UPDATE para_space SET grouping_criterion=?,revision=revision+1 WHERE id=?",(intent,pid))
            if old and json.loads(old['folder_plan_json'])!=folders:
                u=self.work._unit(pid,'folder-plan:'+uid(),'manual','작업 환경 변경')
                self.work._context(u,'decision','이전 폴더 구성: '+', '.join(json.loads(old['folder_plan_json']))+' / 새 구성: '+', '.join(folders),'user',uid())
            self.db.execute('INSERT INTO pc_project_profile VALUES (?,?,?,?,?) ON CONFLICT(project_id) DO UPDATE SET intent=excluded.intent,template=excluded.template,confirmed_at=excluded.confirmed_at,folder_plan_json=excluded.folder_plan_json',(pid,intent,template,now(),json.dumps(folders,ensure_ascii=False)))
            if not old or old['intent']!=intent:
                unit=self.work._unit(pid,'project-intent:'+uid(),'planning','프로젝트 시작 이유 확인')
                self.work._context(unit,'intent',intent,'user',uid())
            for resource in resources:
                self.wiki._edge(pid,resource,'resource_reference','프로젝트 시작 시 확인한 참고 자료')
        self.structure.note_user_activity(pid)

    def create(self,name,intent,template='free',folders=(),resources=(),parent=None):
        if not intent.strip(): raise ValueError('왜 시작하려는지 입력하세요.')
        if template not in TEMPLATES: raise ValueError('프로젝트 유형을 확인하세요.')
        if any(not self.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind='Recource'",(r,)).fetchone() for r in resources): raise ValueError('Resource를 확인하세요.')
        name=name.strip()
        if not name: raise ValueError('프로젝트 이름을 입력하세요.')
        # Validate all proposed folder names before creating a project.
        for folder in folders: safe_part(folder)
        pid=self.pm.create_project(name,intent,parent_id=parent)
        self.confirm(pid,intent,template,folders,resources)
        initial_document(self.pm,pid,template,name,intent)
        return pid

    def record_context(self,pid,kind,body,unit=None,task=None,evidence=None):
        if not self.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind IN ('Project','Area') AND state<>'closed'",(pid,)).fetchone(): raise ValueError('진행 중인 공간을 선택하세요.')
        if task and not self.db.execute('SELECT 1 FROM pc_project_task WHERE id=? AND project_id=?',(task,pid)).fetchone(): raise ValueError('이 프로젝트의 할 일만 연결하세요.')
        if kind not in CONTEXT_KINDS or not body.strip(): raise ValueError('기록할 내용을 확인하세요.')
        if unit and not self.db.execute('SELECT 1 FROM pc_work_unit WHERE id=? AND project_id=?',(unit,pid)).fetchone(): raise ValueError('현재 프로젝트의 작업만 선택하세요.')
        source=self.preserve_evidence(pid,evidence) if evidence else None
        if unit:
            self.work.user_context(unit,kind,body)
        else: unit=self.work.manual_context(pid,kind,body)
        if task: self.work.attach_task(unit,task)
        if source:
            with self.db:self.db.execute('INSERT OR IGNORE INTO pc_project_context_artifact VALUES (?,?,?,?,?)',(uid(),unit,str(source),digest(source),now()))
        if self.db.execute('SELECT 1 FROM pc_project_lifecycle WHERE project_id=?',(pid,)).fetchone(): self.structure.note_user_activity(pid)
        return unit

    def measurement(self,pid,label,value,unit='',day=None,evidence=None):
        label=label.strip(); value=value.strip()
        if not label or not value: raise ValueError('측정 이름과 실제 결과를 입력하세요.')
        day=day or work_day()
        from datetime import date
        date.fromisoformat(day)
        source=None
        if evidence:
            source=str(self.preserve_evidence(pid,evidence))
        body=f'{day} · {label}: {value} {unit}'.strip()
        if source: body+=' · 자료: '+Path(source).name
        work=self.record_context(pid,'result',body)
        with self.db:
            self.db.execute('INSERT INTO pc_project_measurement VALUES (?,?,?,?,?,?,?,?,?,?)',(uid(),pid,label,value,unit,day,source,digest(Path(source)) if source else None,work,now()))
        return work

    def preserve_evidence(self,pid,evidence):
        path=Path(evidence)
        if path.is_symlink() or not path.is_file():raise ValueError('실제 자료 파일을 선택하세요.')
        folder=self.pm.project_folder(pid).resolve()
        if path.resolve().is_relative_to(folder):return self.pm._inside(pid,path)
        return self.pm.import_file(pid,path,'copy')

    def evidence_record(self,path,sha):
        if not path or not sha:return None
        current=self.db.execute('SELECT record_id FROM pc_snapshot WHERE path=? AND sha=?',(str(path),sha)).fetchone()
        if current:return current[0]
        row=self.db.execute("SELECT substr(key,8) FROM pc_setting WHERE key LIKE 'source:%' AND json_extract(value,'$.path')=? AND json_extract(value,'$.sha')=? LIMIT 1",(str(path),sha)).fetchone()
        return row[0] if row else None

    def context_artifacts(self,unit):
        return [dict(r,record_id=self.evidence_record(r['path'],r['sha256'])) for r in self.db.execute('SELECT * FROM pc_project_context_artifact WHERE unit_id=? ORDER BY created_at',(unit,))]

    def measurements(self,pid):
        records=[]
        for row in self.db.execute('SELECT * FROM pc_project_measurement WHERE project_id=? ORDER BY measured_on DESC,created_at DESC',(pid,)):
            item=dict(row,evidence_record_id=self.evidence_record(row['evidence_path'],row['evidence_sha']))
            records.append(item)
        return records

    def search_context(self,query):
        term='%'+query.strip()+'%'
        if not query.strip():return []
        work=[dict(r,category='작업 맥락') for r in self.db.execute('''SELECT p.id AS project_id,p.name,u.id AS unit_id,c.body,c.author,c.kind
            FROM pc_work_context c JOIN pc_work_unit u ON u.id=c.unit_id JOIN para_space p ON p.id=u.project_id
            WHERE p.name LIKE ? OR c.body LIKE ? ORDER BY c.recorded_at DESC LIMIT 50''',(term,term))]
        resources=[dict(r,category='Resource') for r in self.db.execute('''SELECT p.id AS resource_id,p.name,e.body,e.author,e.kind
            FROM pc_resource_entry e JOIN para_space p ON p.id=e.resource_id
            WHERE p.name LIKE ? OR e.body LIKE ? ORDER BY e.updated_at DESC LIMIT 50''',(term,term))]
        return work+resources

    def related(self,pid):
        return self.structure.children(pid,'resource_reference')

    def finish(self,pid,status,result='',learning='',resource_name=''):
        if status not in ('completed','abandoned','paused'): raise ValueError('종료 상태를 선택하세요.')
        self.structure.lifecycle(pid)
        if result.strip() or learning.strip():
            with self.db:
                unit=self.work._unit(pid,'review:'+uid(),'manual','프로젝트 정리')
                if result.strip(): self.work._context(unit,'result',result,'user',uid())
                if learning.strip(): self.work._context(unit,'learning',learning,'user',uid())
            if resource_name.strip() and learning.strip():
                c=next(r for r in self.work.contexts(unit) if r['kind']=='learning')
                resource=self.wiki.topic(resource_name)
                self.wiki.from_context(resource,c['id'],learning.strip()[:80])
                try:self.wiki.render(resource)
                except OSError:
                    import logging
                    logging.getLogger(__name__).exception('Resource projection pending; original wiki DB is preserved.')
        self.structure.set_status(pid,status)

    def resume(self,pid):
        self.structure.set_status(pid,'active')
        self.structure.note_user_activity(pid)
