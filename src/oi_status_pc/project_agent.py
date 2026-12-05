# SPDX-License-Identifier: GPL-3.0-only
"""Project-scoped Codex connection, with agent commands queued for the OI app."""
import argparse
import importlib.util
import json
import os
import sqlite3
import sys
import tempfile
import tomllib
from pathlib import Path
from .core import uid, now

SERVER='oi_status_project'
SKILL='''---
name: oi-status-project
description: Work in an OI Status project, inspect project progress and linked resources, preserve meaningful decisions, and request checkpoints or update confirmed project tasks.
---

Use the project's OI Status MCP tools when available. Start by reading project_status; examine only the current project and linked Resource entries. Do not treat suggestions as user decisions. When meaningful work is complete, queue one record with the concrete observation, decision, reason, result, or next action actually known. Add or complete TODOs and answer Supporter questions only on the user's explicit instruction, preserving their words. Ask before choosing a different current work product. Request a checkpoint at meaningful user-requested moments, not every file edit. A queued action is not complete until its result is applied by the app. Never rewrite old records, expose secrets, or invent reasons or outcomes. If MCP is unavailable write one unique UTF-8 JSON file in `.oi-worklog/` using the existing AGENTS.md worklog contract. Do not generate the same record through both routes.
'''

BASE_SKILL=SKILL
SKILL += "\nKeep the primary working filename unchanged for the same deliverable. Edit the same file rather than creating _v2/_v3 copies unless the user explicitly requests a separate artifact. Request meaningful checkpoints before and after consequential changes; OI Status preserves the file history. A different deliverable may have a new file. Never switch or overwrite an older version without explicit user authorization.\n"


def consent(db):
    row=db.execute("SELECT value FROM pc_setting WHERE key='codex_project_consent'").fetchone()
    return bool(row and row[0]=='yes')


def _safe_child(root,*parts):
    path=root
    for part in parts:
        path=path/part
        if path.is_symlink():raise PermissionError('연결된 경로는 변경하지 않습니다.')
    if not path.resolve().is_relative_to(root.resolve()):raise PermissionError('프로젝트 폴더 외부 설정은 변경하지 않습니다.')
    return path


def mcp_config(lib,pid):
    return {'command':sys.executable,'args':['-m','oi_status_pc.project_agent','--library',str(lib.home),'--project',pid],
            'env':{'PYTHONPATH':str(Path(__file__).resolve().parents[1])}}


def install_project_agent(lib,pid):
    """Add project-local config only; never touch global Codex configuration or trust."""
    if not consent(lib.db):return False
    from .project_management import ProjectManagement
    pm=ProjectManagement(lib);root=pm.project_folder(pid).resolve()
    if not lib.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind='Project' AND state<>'closed'",(pid,)).fetchone():return False
    if not importlib.util.find_spec('mcp'):raise RuntimeError('OI Status의 MCP 실행 구성 요소를 찾을 수 없습니다.')
    path=_safe_child(root,'.codex','config.toml');skill=_safe_child(root,'.agents','skills','oi-status-project','SKILL.md');config=mcp_config(lib,pid)
    old=path.read_text(encoding='utf-8') if path.exists() else ''
    parsed=tomllib.loads(old) if old else {};existing=parsed.get('mcp_servers',{}).get(SERVER)
    if existing is not None and any(existing.get(k)!=v for k,v in config.items()):raise ValueError('기존 OI Codex 설정과 충돌합니다. 기존 설정은 변경하지 않았습니다.')
    if skill.exists():
        previous_skill=skill.read_text(encoding='utf-8')
        if previous_skill not in (BASE_SKILL,SKILL):raise ValueError('기존 프로젝트 스킬은 덮어쓰지 않습니다.')
        if previous_skill==BASE_SKILL:skill.write_text(SKILL,encoding='utf-8')
    if not skill.exists():
        skill.parent.mkdir(parents=True,exist_ok=True);skill.write_text(SKILL,encoding='utf-8')
    if existing is None:
        chunk=f'\n# OI Status project-scoped connection\n[mcp_servers.{SERVER}]\ncommand = {json.dumps(config["command"],ensure_ascii=False)}\nargs = {json.dumps(config["args"],ensure_ascii=False)}\n[mcp_servers.{SERVER}.env]\nPYTHONPATH = {json.dumps(config["env"]["PYTHONPATH"],ensure_ascii=False)}\n'
        updated=old+chunk;tomllib.loads(updated);path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():
            with path.open('x',encoding='utf-8') as f:f.write(updated)
        else:
            # Appending preserves unrelated config and doesn't overwrite another writer's changes.
            if path.read_text(encoding='utf-8')!=old:raise RuntimeError('Codex 설정이 변경되었습니다. 다시 연결해주세요.')
            with path.open('a',encoding='utf-8') as f:f.write(chunk)
    from .work_records import install_guidelines
    from .managed_workspace import digest
    guide=install_guidelines(root);marker='<!-- OI_STATUS_PROJECT_MCP_V1 -->'
    if marker not in guide.read_text(encoding='utf-8'):
        with guide.open('a',encoding='utf-8') as f:f.write('\n\n'+marker+'\nWhen the OI Status project MCP is available, use its record_work tool for the meaningful record instead of creating a duplicate `.oi-worklog` JSON. Use the existing JSON instructions only as a fallback; retain all prior records. Use the oi-status-project skill for project status, tasks, Supporter, and linked Resource.\n')
    with lib.db:lib.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('oi-guideline:'+str(guide),digest(guide)))
    return True


def inline_config(lib,pid):
    c=mcp_config(lib,pid)
    return f'mcp_servers.{SERVER}={{command='+json.dumps(c['command'])+',args='+json.dumps(c['args'])+',env={PYTHONPATH='+json.dumps(c['env']['PYTHONPATH'])+'}}'


class AgentProject:
    def __init__(self,home,pid):
        self.home=Path(home).resolve();self.pid=pid;self.database=self.home/'library.sqlite3'
        if not self.database.is_file():raise ValueError('Library를 찾을 수 없습니다.')
        from contextlib import closing
        with closing(self.connect()) as db:self.check(db)
    def connect(self):
        db=sqlite3.connect(self.database.as_uri()+'?mode=ro',uri=True);db.row_factory=sqlite3.Row;return db
    def check(self,db):
        if not consent(db):raise PermissionError('OI Status에서 프로젝트 AI 연결에 동의해야 합니다.')
        row=db.execute("SELECT id,name,grouping_criterion,state FROM para_space WHERE id=? AND kind='Project' AND state<>'closed'",(self.pid,)).fetchone()
        life=db.execute('SELECT status FROM pc_project_lifecycle WHERE project_id=?',(self.pid,)).fetchone()
        if not row or not life or life[0]!='active':raise PermissionError('진행 중인 현재 Project만 조회할 수 있습니다.')
        return dict(row)
    def status(self):
        from contextlib import closing
        with closing(self.connect()) as db:
            project=self.check(db);pid=self.pid
            profile=db.execute('SELECT intent,template FROM pc_project_profile WHERE project_id=?',(pid,)).fetchone()
            tasks=[dict(r) for r in db.execute('SELECT id,title,state FROM pc_project_task WHERE project_id=? ORDER BY created_at DESC LIMIT 50',(pid,))]
            units=[dict(r) for r in db.execute('SELECT id,title,kind,observed_at FROM pc_work_unit WHERE project_id=? ORDER BY observed_at DESC LIMIT 12',(pid,))]
            for unit in units:unit['context']=[dict(r) for r in db.execute('SELECT kind,substr(body,1,1500) AS body,author FROM pc_work_context WHERE unit_id=? ORDER BY recorded_at DESC LIMIT 8',(unit['id'],))]
            resources=[dict(r) for r in db.execute("SELECT p.id,p.name FROM pc_para_edge e JOIN para_space p ON p.id=e.child_id WHERE e.parent_id=? AND e.relation='resource_reference'",(pid,))]
            questions=[dict(r) for r in db.execute("SELECT w.question_id,q.question,w.target_kind,w.benefit FROM pc_work_question w JOIN context_question q ON q.id=w.question_id WHERE w.project_id=? AND w.status='active' AND q.state='open' ORDER BY w.updated_at DESC LIMIT 3",(pid,))]
            records=[dict(r) for r in db.execute("SELECT r.id,r.title,r.created_at FROM para_link l JOIN record r ON r.id=l.record_id WHERE l.para_space_id=? AND l.state='confirmed' ORDER BY r.created_at DESC LIMIT 30",(pid,))]
            return {'project':project,'profile':dict(profile) if profile else None,'tasks':tasks,'recent':units,'linked_records':records,'resources':resources,'supporter':questions}
    def resource(self,rid):
        from contextlib import closing
        with closing(self.connect()) as db:
            self.check(db)
            if not db.execute("SELECT 1 FROM pc_para_edge WHERE parent_id=? AND child_id=? AND relation='resource_reference'",(self.pid,rid)).fetchone():raise PermissionError('현재 Project에 연결된 Resource만 조회할 수 있습니다.')
            return [dict(r) for r in db.execute('SELECT entry_key,kind,substr(body,1,4000) AS body,author FROM pc_resource_entry WHERE resource_id=? ORDER BY updated_at DESC LIMIT 30',(rid,))]
    def submit(self,action,payload):
        from contextlib import closing
        if action not in ('record','correct_context','add_task','task_done','supporter_answer','resource_learning','current_work','link_work_versions','checkpoint'):raise ValueError('지원하지 않는 요청입니다.')
        if len(json.dumps(payload,ensure_ascii=False))>12000:raise ValueError('기록 요청은 12,000자 이하로 줄여주세요.')
        with closing(self.connect()) as db:self.check(db)
        folder=_safe_child(self.home,'agent-requests',self.pid,'pending');folder.mkdir(parents=True,exist_ok=True);rid=uid();target=folder/(rid+'.json')
        fd,tmp=tempfile.mkstemp(prefix='.request-',dir=folder)
        try:
            with os.fdopen(fd,'w',encoding='utf-8') as stream:json.dump({'id':rid,'project_id':self.pid,'action':action,'payload':payload},stream,ensure_ascii=False)
            Path(tmp).rename(target)
        finally:Path(tmp).unlink(missing_ok=True)
        return {'request_id':rid,'status':'queued','message':'OI Status 앱이 실행 중일 때 적용합니다. 완료 여부는 request_result로 확인하세요.'}
    def result(self,rid):
        from contextlib import closing
        with closing(self.connect()) as db:
            self.check(db);row=db.execute('SELECT result FROM pc_agent_request WHERE id=? AND project_id=?',(rid,self.pid)).fetchone()
            return json.loads(row[0]) if row else {'status':'pending_or_unknown'}


def _apply(lib,req):
    from .project_management import ProjectManagement
    from .work_records import WorkRecords,CONTEXT_KINDS
    from .resource_wiki import ResourceWiki
    from .continuation import WorkProducts
    pm=ProjectManagement(lib);work=WorkRecords(lib);pid=req['project_id'];rid=req['id'];p=req['payload'];action=req['action']
    if not consent(lib.db) or pm.structure.lifecycle(pid)['status']!='active':raise PermissionError('현재 활성 프로젝트 AI 연결이 아닙니다.')
    if action in ('record','resource_learning'):
        kind=p.get('kind','learning' if action=='resource_learning' else 'observation');body=str(p['body']).strip()
        if kind not in CONTEXT_KINDS or not body:raise ValueError('기록 내용을 확인하세요.')
        if action=='resource_learning' and not lib.db.execute("SELECT 1 FROM pc_para_edge WHERE parent_id=? AND child_id=? AND relation='resource_reference'",(pid,p['resource_id'])).fetchone():raise PermissionError('프로젝트에 연결된 Resource만 보완합니다.')
        unit=work._unit(pid,'mcp:'+rid,'agent',str(p.get('title') or 'AI 작업 기록')[:120]);work._context(unit,kind,body,'ai_agent',rid)
        if action=='resource_learning':
            entry=lib.db.execute('SELECT id FROM pc_work_context WHERE unit_id=? AND source_id=?',(unit,rid)).fetchone()[0]
            wiki=ResourceWiki(lib);wiki.from_context(p['resource_id'],entry,'mcp-'+rid)
            try:wiki.render(p['resource_id'])
            except OSError:pass  # Database entry remains authoritative.
        return {'status':'applied','unit_id':unit}
    if action=='correct_context':
        unit=p['unit_id'];kind=p['kind'];body=str(p['body']).strip()
        if kind not in CONTEXT_KINDS or not body:raise ValueError('보완 내용을 입력하세요.')
        if not lib.db.execute('SELECT 1 FROM pc_work_unit WHERE id=? AND project_id=?',(unit,pid)).fetchone():raise PermissionError('현재 Project의 기록만 보완할 수 있습니다.')
        work._context(unit,kind,body,'ai_agent',rid);return {'status':'applied','unit_id':unit}
    if action=='add_task':
        title=str(p['title']).strip()
        if not title:raise ValueError('할 일을 입력하세요.')
        lib.db.execute('INSERT OR IGNORE INTO pc_project_task(id,project_id,title,created_at) VALUES (?,?,?,?)',(rid,pid,title,now()));work.record_task(rid,pid,title,'created');return {'status':'applied','task_id':rid}
    if action=='task_done':
        if not isinstance(p.get('done'),bool):raise ValueError('할 일 완료 여부를 확인하세요.')
        row=lib.db.execute('SELECT * FROM pc_project_task WHERE id=? AND project_id=?',(p['task_id'],pid)).fetchone()
        if not row:raise PermissionError('현재 Project의 할 일만 변경할 수 있습니다.')
        desired='done' if p['done'] else 'open'
        if row['state']!=desired:
            lib.db.execute('UPDATE pc_project_task SET state=?,completed_at=? WHERE id=?',(desired,now() if p['done'] else None,row['id']));work.record_task(row['id'],pid,row['title'],desired)
        return {'status':'applied'}
    if action=='supporter_answer':
        if not lib.db.execute("SELECT 1 FROM pc_work_question WHERE question_id=? AND project_id=? AND status='active'",(p['question_id'],pid)).fetchone():raise PermissionError('현재 Project의 활성 질문만 답할 수 있습니다.')
        if not work.answer(p['question_id'],str(p['answer'])):raise ValueError('답변을 저장할 수 없습니다.')
        return {'status':'applied'}
    if action=='current_work':
        products=WorkProducts(lib);g=next((g for g in products.list(pid) if any(m['path']==p['path'] for m in g['members'])),None)
        if not g:raise ValueError('현재 프로젝트 작업 파일을 확인하세요.')
        products.pin(pid,g['key'],p['path']);return {'status':'applied'}
    if action=='link_work_versions':
        products=WorkProducts(lib);groups=products.list(pid)
        source=next((g for g in groups if any(m['path']==p['source_path'] for m in g['members'])),None)
        target=next((g for g in groups if any(m['path']==p['target_path'] for m in g['members'])),None)
        if not source or not target:raise ValueError('현재 프로젝트의 작업 파일만 연결할 수 있습니다.')
        if source['key']!=target['key']:products.merge(pid,source['key'],target['key'])
        return {'status':'applied'}
    if action=='checkpoint':
        lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('agent_checkpoint_pending','yes')");return {'status':'accepted','message':'캡처 대기열에 등록했습니다. 완료는 앱의 수집 상태를 확인하세요.'}
    raise ValueError('지원하지 않는 요청')


def drain_requests(lib,limit=20):
    if not consent(lib.db):return 0
    root=lib.home/'agent-requests'
    if not root.is_dir():return 0
    done=0
    for directory in root.iterdir():
        if directory.is_symlink() or not directory.is_dir():continue
        pid=directory.name;pending=directory/'pending'
        if not pending.is_dir() or pending.is_symlink():continue
        for file in pending.glob('*.json'):
            if done>=limit:return done
            if file.is_symlink() or not file.is_file():continue
            try:
                req=json.loads(file.read_text(encoding='utf-8'));rid=file.stem
                if req['id']!=rid or req['project_id']!=pid or not lib.db.execute('SELECT 1 FROM para_space WHERE id=?',(pid,)).fetchone():raise ValueError('잘못된 요청 범위')
                old=lib.db.execute('SELECT 1 FROM pc_agent_request WHERE id=?',(rid,)).fetchone()
                if not old:
                    try:
                        with lib.db:
                            result=_apply(lib,req);lib.db.execute('INSERT INTO pc_agent_request VALUES (?,?,?,?)',(rid,pid,json.dumps(result,ensure_ascii=False),now()))
                    except Exception as exc:
                        with lib.db:lib.db.execute('INSERT OR IGNORE INTO pc_agent_request VALUES (?,?,?,?)',(rid,pid,json.dumps({'status':'failed','error':str(exc)},ensure_ascii=False),now()))
                processed=_safe_child(lib.home,'agent-requests',pid,'processed');processed.mkdir(exist_ok=True);file.rename(processed/file.name);done+=1
            except (ValueError,KeyError,OSError):continue
    return done


def server(home,pid):
    from mcp.server.fastmcp import FastMCP
    agent=AgentProject(home,pid);mcp=FastMCP(SERVER)
    @mcp.tool()
    def project_status()->dict:
        """Read the current project, tasks, recent records and Supporter questions."""
        return agent.status()
    @mcp.tool()
    def linked_resource(resource_id:str)->list:
        """Read only a Resource already linked to the current project."""
        return agent.resource(resource_id)
    @mcp.tool()
    def record_work(title:str,kind:str,body:str)->dict:
        """Queue one meaningful AI-authored record or correction, never overwrite history."""
        return agent.submit('record',dict(title=title,kind=kind,body=body))
    @mcp.tool()
    def correct_work_context(unit_id:str,kind:str,body:str)->dict:
        """Append an AI-authored correction or missing context to an existing current project work unit without deleting its prior evidence."""
        return agent.submit('correct_context',dict(unit_id=unit_id,kind=kind,body=body))
    @mcp.tool()
    def add_todo(title:str)->dict:
        """Queue a TODO the user explicitly requested."""
        return agent.submit('add_task',dict(title=title))
    @mcp.tool()
    def set_todo_done(task_id:str,done:bool)->dict:
        """Queue the user's explicit completion/uncompletion of an existing TODO."""
        return agent.submit('task_done',dict(task_id=task_id,done=done))
    @mcp.tool()
    def answer_supporter(question_id:str,answer:str)->dict:
        """Queue the user's own answer to an existing active question; never infer their reason."""
        return agent.submit('supporter_answer',dict(question_id=question_id,answer=answer))
    @mcp.tool()
    def add_resource_learning(resource_id:str,body:str)->dict:
        """Queue an AI-authored evidence-backed learning entry in a linked Resource."""
        return agent.submit('resource_learning',dict(resource_id=resource_id,body=body))
    @mcp.tool()
    def set_current_work(path:str)->dict:
        """Queue the user's explicit selection of a current work file, relative to its project folder."""
        return agent.submit('current_work',dict(path=path))
    @mcp.tool()
    def link_work_versions(source_path:str,target_path:str)->dict:
        """Queue an explicitly user-confirmed version relationship between two project-relative paths; files are not moved."""
        return agent.submit('link_work_versions',dict(source_path=source_path,target_path=target_path))
    @mcp.tool()
    def request_checkpoint()->dict:
        """Queue a user-requested local checkpoint; automatic AI processing respects OI consent."""
        return agent.submit('checkpoint',{})
    @mcp.tool()
    def request_result(request_id:str)->dict:
        """Check whether a queued OI command was applied, failed, or still waiting."""
        return agent.result(request_id)
    return mcp

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--library',required=True);parser.add_argument('--project',required=True);args=parser.parse_args();server(args.library,args.project).run(transport='stdio')
