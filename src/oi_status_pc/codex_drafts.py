import json
import logging
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from .core import uid, now
from .ai_input_policy import CapturedInputPolicy
from .codex_cli import login_required, resolve_codex
from .prompt_text import load_prompt
from .work_records import WorkRecords
from .resource_wiki import ResourceWiki

FIELDS = ('record_id','title','body','project_id','reason','question','decision','topic','category')
SCHEMA = {'type':'object','properties':{'records':{'type':'array','items':{'type':'object','properties':{k:({'type':'string','enum':['grounded','ask_user']} if k=='decision' else {'type':'string'}) for k in FIELDS},'required':list(FIELDS),'additionalProperties':False}}},'required':['records'],'additionalProperties':False}
RESOURCE_FIELDS=('record_id','topic','entry_key','kind','body','basis')
SCHEMA['properties']['resources']={'type':'array','items':{'type':'object',
    'properties':{k:{'type':'string'} for k in RESOURCE_FIELDS},'required':list(RESOURCE_FIELDS),'additionalProperties':False}}
SCHEMA['required'].append('resources')
def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def apply(lib, proposals, allowed):
    proposals = [dict({'topic':'','category':''}, **p) for p in proposals]
    ids = [r['record_id'] for r in proposals]
    if len(ids)!=len(set(ids)) or set(ids)!=set(allowed):
        raise ValueError('Missing, duplicate or unknown record IDs')
    projects = {r[0] for r in lib.db.execute('SELECT id FROM para_space')}
    existing_topics = {}
    for project_id, name in lib.db.execute('''
        SELECT project_id,name FROM pc_project_topic
        UNION
        SELECT l.para_space_id,COALESCE(o.name,t.name)
        FROM para_link l JOIN pc_topic t ON t.record_id=l.record_id
        LEFT JOIN pc_project_record_topic o
          ON o.project_id=l.para_space_id AND o.record_id=l.record_id
        WHERE l.state IN ('confirmed','proposed')
    '''):
        existing_topics.setdefault(project_id, set()).add(name)
    for p in proposals:
        if set(p)!=set(FIELDS) or any(not isinstance(p[k],str) for k in FIELDS):
            raise ValueError('Invalid proposal fields')
        if not p['title'].strip() or not p['body'].strip(): raise ValueError('Empty record')
        if p['decision'] not in ('grounded','ask_user'):
            raise ValueError('Unknown interpretation decision')
        if p['decision']=='ask_user' and not p['question'].strip():
            raise ValueError('Unclear meaning requires a question')
        if p['decision']=='grounded' and p['question']:
            raise ValueError('Unresolved questions require ask_user')
        if p['project_id'] and (p['project_id'] not in projects or not p['reason'].strip()):
            raise ValueError('Invalid project or missing reason')
    with lib.db:
        lib.db.execute('CREATE TABLE IF NOT EXISTS pc_record_category(record_id TEXT PRIMARY KEY REFERENCES record(id),category TEXT NOT NULL)')
        for p in proposals:
            rid=p['record_id']
            if p['category'] not in ('','자료 확보','탐색·해석','방향·결정','실행·산출','검토·피드백','재활용'):
                raise ValueError('Unknown change category')
            lib.db.execute('INSERT OR REPLACE INTO pc_record_category VALUES (?,?)',(rid,p['category']))
            if lib.db.execute('SELECT state FROM pc_pending WHERE record_id=?',(rid,)).fetchone()[0] in ('ready','awaiting_context'):
                continue
            lib.db.execute('UPDATE record SET title=?,body=?,updated_at=? WHERE id=?',(p['title'],p['body'],now(),rid))
            if p['topic'].strip():
                topic = p['topic'].strip()
                # AI sometimes appends a file-level detail to an existing subproject.
                # Keep such records under the established node instead of splitting the graph.
                for name in sorted(existing_topics.get(p['project_id'], ()), key=len, reverse=True):
                    if topic == name or topic.startswith(name + ' · '):
                        topic = name
                        break
                lib.db.execute('INSERT OR REPLACE INTO pc_topic VALUES (?,?)',(rid,topic))
            if p['project_id']:
                state='confirmed' if p['decision']=='grounded' else 'proposed'
                lib.db.execute('INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) VALUES (?,?,?,?,?,?) ON CONFLICT(record_id,para_space_id) DO NOTHING',(uid(),rid,p['project_id'],p['reason'],state,'ai'))
            work=WorkRecords(lib)
            work.sync_record(rid)
            if p['question']:
                work.propose_question(rid,p['question'],p['project_id'] or None)
            lib.db.execute("UPDATE pc_pending SET state=?,error=NULL WHERE record_id=?",('ready',rid))

def audit_calls(path, targets, *, completed_calls=None):
    calls=[];usage=[]
    for line in path.read_text(encoding='utf-8').splitlines():
        event=json.loads(line);item=event.get('item',{})
        if event.get('type')=='turn.completed':usage.append(event.get('usage'))
        if event.get('type')=='item.completed' and item.get('type')=='mcp_tool_call' and item.get('server')=='oi_replay' and item.get('status')=='completed' and not item.get('error') and not (item.get('result') or {}).get('isError'):
            calls.append((item['tool'],item['arguments'].get('record_id')))
    if completed_calls is not None:
        completed_calls.extend(calls)
    missing=[]
    for target in targets:
        if 'ai_input_action' in target:
            continue  # Production reads are optional and restricted by the MCP server.
        required=['get_file_change']
        suffix=Path(target['file']).suffix.lower()
        if suffix in {'.png','.jpg','.jpeg'}:required.append('get_image')
        if suffix=='.pdf':required+=['get_pdf_info','get_pdf_page']
        missing += [target['id']+':'+tool for tool in required if (tool,target['id']) not in calls]
    if missing:raise ValueError('Missing MCP evidence reads: '+str(missing))
    report = {'successful_calls':len(calls),'covered_records':len(targets),'usage':usage}
    if any('ai_input_action' in target for target in targets):
        evidence_tools = {'get_file_change', 'get_image', 'get_pdf_info', 'get_pdf_page'}
        read_ids = {rid for tool, rid in calls if tool in evidence_tools and rid}
        report['records_with_content_reads'] = len(read_ids)
        report.pop('covered_records')
    return report

INSTRUCTIONS = load_prompt("02_기록생성.md") + "\n" + load_prompt("03_PARA정리.md") + """
현재 응답은 records 배열이며 각 항목은 record_id,title,body,project_id,reason,question,decision,topic,category 문자열이다.
category는 변화 의미 여섯 가지 중 하나 또는 빈 문자열이다.
decision은 grounded 또는 ask_user다. ask_user도 처리와 기존 공간 연결을 막지 않는다.
project_id는 입력된 기존 공간 ID만 사용한다. 연결 근거가 전혀 없으면 빈 문자열을 반환한다.
추정은 reason에 명시하고 title/body에는 확인한 변화만 쓴다.
question은 사용자가 현재 진행에 도움을 얻을 수 있는 중요한 부족한 맥락 하나 또는 빈 문자열이다. 이미 사용자 답변이나 직접 결정이 확인되면 같은 내용을 다시 묻지 않는다. 사용자의 의도와 AI의 추정·제안을 구분하고, 불확실한 결과·판단을 사용자 결정으로 만들지 않는다.
위의 파일 확인 지시보다 다음 입력 정책이 우선한다.
원래 상대 경로, 파일명, 폴더 요약을 먼저 보고 판단한다.
content_on_demand 기록은 근거가 더 필요할 때만 get_file_change를 조회한다.
이미지·PDF 내용을 근거로 쓸 때는 get_image 또는 get_pdf_info/get_pdf_page로 실제 내용을 확인한다.
metadata_only 기록은 목록만으로 판단한다. 원본을 읽었다고 쓰지 않는다.
폴더 요약의 수치는 생성 자료의 개수다. 개별 파일의 내용이나 실제 사용을 추정하지 않는다.
대상 record ID를 정확히 한 번씩 반환한다. MCP 도구만 사용한다.
resources 배열에는 다시 활용할 가치가 있는 자료나 확인된 지식만 선별해서 제안한다. 모든 파일을 넣지 않으며 없으면 빈 배열이다.
기존 Resource 주제 이름을 재사용하고 entry_key는 재사용할 구체 개념이나 자료명이다.
각 항목은 record_id,topic,entry_key,kind(reference 또는 learning),body,basis(metadata 또는 content)이다.
metadata는 reference만 허용한다. learning은 실제 본문/이미지/PDF 페이지를 읽은 내용만, 사용자 판단으로 꾸미지 않는다.
프로젝트 작업물 그 자체, 일회성 변경, 생성 설정 파일은 위키에 복제하지 않는다. 별도 파일 조회는 하지 않는다.
"""

def prepare_targets(lib, ids, policy):
    targets = []
    sources = []
    for rid in ids:
        row = lib.db.execute('SELECT state FROM pc_pending WHERE record_id=?', (rid,)).fetchone()
        if not row or row[0] not in ('pending', 'baseline', 'failed', 'policy_skipped'):
            continue
        source = lib.source(rid)
        decision = policy.decision(rid, source)
        action = decision['ai_input_action']
        if action not in ('content_on_demand', 'metadata_only'):
            continue
        answers = []
        if action == 'content_on_demand':
            answers = [dict(r) for r in lib.db.execute(
                'SELECT q.question,a.body FROM context_question q JOIN context_answer a '
                'ON a.question_id=q.id WHERE q.record_id=?', (rid,))]
        user_context=[]
        if action=='content_on_demand':
            user_context=[dict(r) for r in lib.db.execute('''SELECT c.kind,substr(c.body,1,1000) AS body
              FROM pc_work_unit_record wr JOIN pc_work_context c ON c.unit_id=wr.unit_id
              WHERE wr.record_id=? AND c.author='user' ORDER BY c.recorded_at DESC LIMIT 5''',(rid,))]
        targets.append(dict(id=rid, file=Path(source['path']).name, commit=source['commit'],
                            relative_path=decision['relative_path'], ai_input_action=action,
                            baseline=source['file_baseline'], answers=answers, known_user_context=user_context))
        sources.append((rid, source))
    return targets, policy.folder_summaries(sources)


def generate(lib, ids, policy=None, report_path=None):
    policy = policy or CapturedInputPolicy(lib.db)
    targets, folder_summaries = prepare_targets(lib, ids, policy)
    if not targets:
        return '처리할 기록이 없습니다. 열린 질문에는 먼저 답해주세요.'
    projects = [dict(r) for r in lib.db.execute('SELECT id,name,kind,grouping_criterion FROM para_space')]
    topics = [dict(r) for r in lib.db.execute('''
        SELECT project_id,name FROM pc_project_topic
        UNION
        SELECT l.para_space_id AS project_id,COALESCE(o.name,t.name) AS name
        FROM para_link l JOIN pc_topic t ON t.record_id=l.record_id
        LEFT JOIN pc_project_record_topic o
          ON o.project_id=l.para_space_id AND o.record_id=l.record_id
        WHERE l.state IN ('confirmed','proposed')
    ''')]
    prompt = INSTRUCTIONS + json.dumps(dict(records=targets, projects=projects,
                                            folder_summaries=folder_summaries,
                                            existing_topics=topics), ensure_ascii=False)
    cli = resolve_codex()
    if not cli:
        raise RuntimeError('Codex CLI 실행 파일을 찾지 못했습니다.')
    with tempfile.TemporaryDirectory() as scratch:
        base = Path(scratch)
        save(base/'schema.json', SCHEMA)
        args = ['-m','oi_status_pc.mcp_server','--library',str(lib.home)]
        for t in targets:
            args.extend(['--record-id',t['id']])
            if t['ai_input_action'] == 'content_on_demand':
                args.extend(['--content-record-id',t['id']])
        config = '{command='+json.dumps(sys.executable)+',args='+json.dumps(args)+',env={PYTHONPATH='+json.dumps(str(Path(__file__).resolve().parents[1]))+'}}'
        cmd = [cli.executable,'exec','--ignore-user-config','--ephemeral','--skip-git-repo-check','--approve-for-me','-C',scratch,'-m',os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),'-c','mcp_servers.oi_replay='+config,'--json','--output-schema',str(base/'schema.json'),'-o',str(base/'answer.json'),'-']
        started = time.perf_counter()
        with (base/'events').open('wb') as out:
            proc = subprocess.run(cmd,input=prompt.encode('utf-8'),cwd=scratch,env=cli.env,stdout=out,stderr=subprocess.PIPE,timeout=900,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode:
            if login_required(proc.stderr):
                raise RuntimeError('Codex CLI를 찾았지만 로그인 세션이 없습니다.')
            raise RuntimeError('Codex 실행 실패. 모델 접근 및 사용량을 확인하세요.')
        completed_calls=[]
        evidence = audit_calls(base/'events',targets,completed_calls=completed_calls)
        metrics = dict(at=now(), model=os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),
                       elapsed_seconds=round(time.perf_counter() - started, 3),
                       content_candidates=sum(t['ai_input_action'] == 'content_on_demand' for t in targets),
                       metadata_records=sum(t['ai_input_action'] == 'metadata_only' for t in targets),
                       **evidence)
        answer=json.loads((base/'answer.json').read_text(encoding='utf-8'))
        proposals=answer['records']
        resource_proposals=answer.get('resources',[])
        if report_path is not None:
            with report_path.open('x', encoding='utf-8') as stream:
                json.dump({'metrics': metrics, 'records': proposals, 'resources': resource_proposals}, stream, ensure_ascii=False, indent=2)
        else:
            try:
                apply(lib, proposals, [t['id'] for t in targets])
                metrics['resource_wiki']=ResourceWiki(lib).apply_proposals(resource_proposals,targets,completed_calls)
            finally:
                try:
                    logs = lib.home / 'logs'
                    logs.mkdir(exist_ok=True)
                    with (logs / 'ai-input-usage.jsonl').open('a', encoding='utf-8') as stream:
                        stream.write(json.dumps(metrics) + '\n')
                except OSError:
                    logging.getLogger(__name__).warning('AI 사용량 로그를 저장하지 못했습니다.')
    return f'{len(targets)}개 기록 처리 완료'


def process_pending(lib, batch_size=None, generate_fn=None, retry_failed=False, progress=None):
    """Process every waiting record in bounded Codex calls; stop on the first failure."""
    if batch_size is None:
        batch_size = 20 if generate_fn is None or generate_fn is generate else 3
    if batch_size < 1:
        raise ValueError('batch_size must be positive')
    first_message = ''
    if generate_fn is None:
        from . import first_sort

        from .first_sort_hierarchy import current
        staged=current(lib.db)
        if staged and staged['mode']=='initial' and staged['state']=='review':
            return '첫 PARA 구조 제안을 먼저 검토하세요.'
        baseline = first_sort.waiting(lib.db).fetchall()
        if baseline:
            first_message, complete = first_sort.process(lib, baseline, progress=progress)
            if not complete:
                return first_message
            staged=current(lib.db)
            if staged and staged['state']=='review':
                return first_message
        generate_fn = generate
        states = "('pending','failed','policy_skipped')" if retry_failed else "('pending')"
        baseline_filter = """AND NOT EXISTS (
            SELECT 1 FROM record_evidence re JOIN activity_event e ON e.id=re.activity_event_id
            WHERE re.record_id=pc_pending.record_id AND e.kind='manual')"""
    else:
        states = "('pending','baseline','failed','policy_skipped')" if retry_failed else "('pending','baseline')"
        baseline_filter = ''
    ids = [r[0] for r in lib.db.execute(
        f'SELECT record_id FROM pc_pending WHERE state IN {states} {baseline_filter} ORDER BY rowid'
    )]
    if first_message and not ids:
        return first_message
    policy = None
    deferred = 0
    if generate_fn is generate:
        policy = CapturedInputPolicy(lib.db)
        sources = dict(lib.db.execute(
            "SELECT p.record_id,s.value FROM pc_pending p JOIN pc_setting s "
            "ON s.key='source:' || p.record_id"))
        folders, deferred_ids = {}, []
        for rid in ids:
            source = sources.get(rid)
            decision = policy.decision(rid, json.loads(source)) if source else None
            if decision and decision['ai_input_action'] in ('content_on_demand', 'metadata_only'):
                folder = (decision['root_id'], Path(decision['relative_path']).parent.as_posix())
                folders.setdefault(folder, []).append(rid)
            else:
                deferred_ids.append(rid)
        with lib.db:
            lib.db.executemany(
                "UPDATE pc_pending SET state='policy_skipped',error=NULL WHERE record_id=?",
                ((rid,) for rid in deferred_ids))
        ids = [rid for folder in folders.values() for rid in folder]
        groups = folders.values()
        deferred = len(deferred_ids)
    else:
        groups = [ids]
    batches = (group[offset:offset + batch_size] for group in groups
               for offset in range(0, len(group), batch_size))
    completed = 0
    if progress:
        progress(completed,len(ids),'records')
    for batch in batches:
        try:
            if policy is None:
                generate_fn(lib, batch)
            else:
                generate(lib, batch, policy=policy)
        except Exception as exc:
            with lib.db:
                lib.db.executemany(
                    "UPDATE pc_pending SET state='failed',error=? WHERE record_id=? AND state IN ('pending','baseline','failed','policy_skipped')",
                    [(str(exc), rid) for rid in batch],
                )
            message = f'{completed}개 초안 완료, {len(batch)}개 처리 실패: {exc}'
            return ' · '.join(filter(None, (first_message, message)))
        completed += len(batch)
        if progress:
            progress(completed,len(ids),'records')
    if generate_fn is generate and (completed or not deferred):
        from .project_suggestions import accept, suggest, suggest_links
        if progress:
            progress(completed,len(ids),'links')
        suggest_links(lib)
        created=[]
        while True:
            proposal=suggest(lib)
            if not proposal or not proposal['ids']:
                break
            accept(lib,proposal,proposal['name'],proposal['criterion'],creator='ai')
            created.append(proposal['name'])
        if created:
            message = (f'{completed}개 초안 처리 · Project 생성: ' + ', '.join(created) +
                       (f' · AI 개별 처리 제외 {deferred}개' if deferred else ''))
            return ' · '.join(filter(None, (first_message, message)))
    message = f'{completed}개 초안 처리 완료' if completed else '새로 처리할 기록이 없습니다.'
    message += f' · AI 개별 처리 제외 {deferred}개' if deferred else ''
    return ' · '.join(filter(None, (first_message, message)))
