# SPDX-License-Identifier: GPL-3.0-only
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
from .work_records import WorkRecords, QUESTION_KINDS
from .resource_wiki import ResourceWiki

FIELDS = ('record_id','title','body','project_id','reason','question','decision','topic','category')
SCHEMA = {'type':'object','properties':{'records':{'type':'array','items':{'type':'object','properties':{k:({'type':'string','enum':['grounded','ask_user']} if k=='decision' else {'type':'string'}) for k in FIELDS},'required':list(FIELDS),'additionalProperties':False}}},'required':['records'],'additionalProperties':False}
RESOURCE_FIELDS=('record_id','topic','entry_key','kind','body','basis')
SCHEMA['properties']['resources']={'type':'array','items':{'type':'object',
    'properties':{k:{'type':'string'} for k in RESOURCE_FIELDS},'required':list(RESOURCE_FIELDS),'additionalProperties':False}}
SCHEMA['required'].append('resources')
RECORD_ELEMENTS=('결과','변화','시도','판단','피드백','성과','계획')
REVIEW_FIELDS=('unit_id','record_id','selected_elements','title','known_summary','target_kind','rationale','benefit','question','resource_topic')
SCHEMA['properties']['supporter_reviews']={'type':'array','items':{
    'type':'object','properties':{k:(
        {'type':'array','items':{'type':'string','enum':list(RECORD_ELEMENTS)}} if k=='selected_elements' else
        {'type':'string','enum':['',*sorted(QUESTION_KINDS)]} if k=='target_kind' else {'type':'string'})
        for k in REVIEW_FIELDS},'required':list(REVIEW_FIELDS),'additionalProperties':False}}
SCHEMA['required'].append('supporter_reviews')

ELEMENT_TARGETS={
    'intent':{'판단','계획'},'reason':{'변화','시도','판단','계획'},
    'decision':{'판단','계획','시도'},'feedback':{'피드백'},
    'result':{'결과','성과','시도'},'learning':{'성과','결과','시도','피드백'},
    'next_action':{'계획'},'observation':{'변화','시도','성과','결과'}
}

def validate_reviews(reviews,scopes):
    if not isinstance(reviews,list):raise ValueError('Supporter review must be a list')
    expected={x['unit_id']:x for x in scopes}
    seen=set(); validated=[]
    for row in reviews:
        if not isinstance(row,dict) or set(row)!=set(REVIEW_FIELDS):
            raise ValueError('Invalid Supporter review fields')
        if any(not isinstance(row[k],str) for k in REVIEW_FIELDS if k!='selected_elements'):
            raise ValueError('Invalid Supporter review text')
        unit_id=row['unit_id'];scope=expected.get(unit_id)
        if not scope or unit_id in seen or row['record_id'] not in scope['record_ids']:
            raise ValueError('Unknown or duplicate Supporter work unit or evidence')
        seen.add(unit_id)
        elements=row['selected_elements']
        if not isinstance(elements,list) or any(x not in RECORD_ELEMENTS for x in elements) or len(set(elements))!=len(elements):
            raise ValueError('Invalid selected record elements')
        kind=row['target_kind'];question=row['question'].strip()
        if question:
            if kind not in QUESTION_KINDS or not (set(elements)&ELEMENT_TARGETS[kind]) or not row['benefit'].strip() or len(question)>500:
                raise ValueError('Question requires a selected element and current benefit')
        elif kind:
            raise ValueError('A question target must have a question')
        if not row['title'].strip() or not row['known_summary'].strip():raise ValueError('Missing work summary')
        validated.append((scope,dict(row,title=row['title'].strip()[:120],known_summary=row['known_summary'].strip()[:2500],
            rationale=row['rationale'][:1000],benefit=row['benefit'][:500],question=question,
            resource_topic=row['resource_topic'].strip()[:100] if kind=='learning' and question else '')))
    if seen!=set(expected):raise ValueError('Missing Supporter work unit review')
    return validated

def prepare_supporter_scopes(lib,targets):
    """One review per captured activity, not per file. No future or unrelated private files."""
    groups={}
    for target in targets:
        # Imported baselines have no work unit; first-created files in active projects do.
        for u in lib.db.execute("""SELECT u.id,u.project_id,u.title,u.kind,p.name
            FROM pc_work_unit_record wr JOIN pc_work_unit u ON u.id=wr.unit_id
            JOIN para_space p ON p.id=u.project_id
            WHERE wr.record_id=? AND p.state<>'closed'""",(target['id'],)):
            group=groups.setdefault(u['id'],dict(unit_id=u['id'],project_id=u['project_id'],
                project_name=u['name'],work_title=u['title'],record_ids=[],known_context=[],open_tasks=[],previous_review='',previous_question=''))
            group['record_ids'].append(target['id'])
    allowed={t['id'] for t in targets if t['ai_input_action']=='content_on_demand'}
    for group in groups.values():
        if not (allowed & set(group['record_ids'])):continue
        group['known_context']=[dict(r) for r in lib.db.execute("""SELECT kind,author,substr(body,1,700) AS body
            FROM pc_work_context WHERE unit_id=? ORDER BY recorded_at DESC LIMIT 10""",(group['unit_id'],))]
        prior=lib.db.execute('SELECT known_summary FROM pc_work_review WHERE unit_id=?',(group['unit_id'],)).fetchone()
        if prior:group['previous_review']=prior[0][:1200]
        prior_q=lib.db.execute('''SELECT q.question FROM pc_work_question w JOIN context_question q ON w.question_id=q.id
            WHERE w.unit_id=? AND w.status='active' AND q.state='open' ORDER BY w.updated_at DESC LIMIT 1''',(group['unit_id'],)).fetchone()
        if prior_q:group['previous_question']=prior_q[0][:500]
        group['open_tasks']=[r[0] for r in lib.db.execute("""SELECT substr(title,1,250) FROM pc_project_task
            WHERE project_id=? AND state='open' ORDER BY created_at DESC LIMIT 6""",(group['project_id'],))]
    return list(groups.values())

def save(path, value):
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2),encoding='utf-8')

def apply(lib, proposals, allowed, supporter_reviews=None, scopes=None):
    reviewed=validate_reviews(supporter_reviews,scopes or []) if supporter_reviews is not None else []
    scoped_ids={rid for scope,_ in reviewed for rid in scope['record_ids']}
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
            if p['question'] and rid not in scoped_ids:
                work.propose_question(rid,p['question'],p['project_id'] or None)
            lib.db.execute("UPDATE pc_pending SET state=?,error=NULL WHERE record_id=?",('ready',rid))
        work=WorkRecords(lib)
        for scope,row in reviewed:
            unit_id=scope['unit_id']
            lib.db.execute('''INSERT INTO pc_work_review(unit_id,selected_elements,title,known_summary,target_kind,rationale,updated_at)
                VALUES (?,?,?,?,?,?,?) ON CONFLICT(unit_id) DO UPDATE SET selected_elements=excluded.selected_elements,
                title=excluded.title,known_summary=excluded.known_summary,target_kind=excluded.target_kind,
                rationale=excluded.rationale,updated_at=excluded.updated_at''',
                (unit_id,json.dumps(row['selected_elements'],ensure_ascii=False),row['title'],row['known_summary'],row['target_kind'],row['rationale'],now()))
            lib.db.execute("UPDATE pc_work_unit SET title=? WHERE id=? AND kind='capture'",(row['title'],unit_id))
            if row['question']:
                work.propose_question(row['record_id'],row['question'],scope['project_id'],scope_key=unit_id,
                    target_kind=row['target_kind'],benefit=row['benefit'],resource_topic=row['resource_topic'])
            else:
                stale=lib.db.execute("SELECT question_id FROM pc_work_question WHERE unit_id=? AND status='active'",(unit_id,)).fetchall()
                for old in stale:
                    lib.db.execute("UPDATE pc_work_question SET status='superseded' WHERE question_id=?",(old[0],))
                    lib.db.execute("UPDATE context_question SET state='skipped' WHERE id=? AND state='open'",(old[0],))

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
records의 question은 supporter_scopes에 속하지 않은 기록의 중요한 확인 질문 또는 빈 문자열이다. supporter_scopes에 포함된 파일은 records의 decision=grounded, question=""로 두고 아래 작업 단위 판단으로 질문을 결정한다.
[Supporter 작업 단위 심사]
supporter_reviews에는 입력 supporter_scopes의 각 unit_id마다 정확히 한 항목을 반환한다. 같은 작업의 여러 파일은 하나의 기록 경험이다. record_id는 그 단위 record_ids의 대표 근거 하나다.
1) 명품 기록의 일곱 요소 결과·변화·시도·판단·피드백·성과·계획 중 이번 활동을 다시 활용하거나 다음 행동을 결정하는 데 실질적으로 가치 있는 요소만 selected_elements로 선정한다. 모든 요소를 강제로 선택하지 않는다.
2) title에 이번 작업의 구체적인 변화나 결과를 짧게, known_summary에 실제 파일 변화와 기존 근거로 확인할 수 있는 유용한 내용을 충분히 채운다. 무엇을 했는지가 확인되어도 사용자가 무엇을 바꾸려 했는지, 선택 이유나 평가 기준은 파일만으로 확정할 수 없다. 기존 답변·사용자 맥락·AI 작업 기록과 이미 확인된 내용은 반복해서 묻지 말고 작성자를 구별한다.
3) 선택 요소 중 현재/다음 활동에 도움이 되는 중요한 부족한 사용자 의도·판단·피드백·배움·계획 등이 있다면 target_kind 하나(intent,reason,decision,feedback,result,learning,next_action,observation)를 선택하고 rationale에 왜 필요한지 설명한다. benefit에는 지금 사용자에게 도움이 되는 이유를 구체적으로, question에는 그 공백을 채울 자연스러운 질문 하나를 작성한다. 단순 수정이나 자료 저장, 이미 근거가 충분한 결과에는 질문하지 않는다. 중요한 계획·범위·방법 변경에서 선택 의도가 기록에 없다면 관찰 사실이 명확하다는 이유로 질문을 생략하지 말라. 변화와 결과를 보여준 뒤 무엇을 바꾸려 했는지, 다음에 어떤 판단이 필요한지를 묻는다. 질문에 답이 없더라도 known_summary는 완성한다. 질문이 불필요하면 target_kind,benefit,question,resource_topic을 빈 문자열로 반환하고 rationale에 이유를 적는다.
4) learning을 질문하는 경우 나중에 재활용할 가치가 있다는 근거가 있는 주제만 resource_topic에 제안한다. 다른 질문에는 resource_topic을 비운다. 자동 추측으로 사용자 의도나 성과를 꾸미지 않는다.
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
    scopes=prepare_supporter_scopes(lib,targets)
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
                                            existing_topics=topics,supporter_scopes=scopes), ensure_ascii=False)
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
        reviews=answer['supporter_reviews']
        validate_reviews(reviews,scopes)
        metrics['supporter_review_units']=len(reviews)
        metrics['supporter_question_proposals']=sum(bool(r['question'].strip()) for r in reviews)
        if report_path is not None:
            with report_path.open('x', encoding='utf-8') as stream:
                json.dump({'metrics': metrics, 'records': proposals, 'resources': resource_proposals, 'supporter_reviews': reviews}, stream, ensure_ascii=False, indent=2)
        else:
            try:
                apply(lib, proposals, [t['id'] for t in targets], reviews, scopes)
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
