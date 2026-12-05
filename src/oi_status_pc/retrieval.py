# SPDX-License-Identifier: GPL-3.0-only
"""Read-only Codex retrieval with persisted, version-bound results."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from .codex_cli import login_required, resolve_codex
from .core import uid
from .mcp_server import CapturedLibrary

def initialize(lib):
    lib.db.execute('CREATE TABLE IF NOT EXISTS pc_search_session(id TEXT PRIMARY KEY,title TEXT NOT NULL,payload TEXT NOT NULL)')
    lib.db.commit()

def save(lib,sid,title,state):
    with lib.db:
        lib.db.execute('INSERT OR REPLACE INTO pc_search_session VALUES (?,?,?)',(sid,title,json.dumps(state,ensure_ascii=False)))

def retrieve(home,history,share_title=None,share_context=None):
    reader=CapturedLibrary(home)
    cli=resolve_codex()
    if not cli:raise RuntimeError('Codex CLI 실행 파일을 찾지 못했습니다.')
    fields={k:{'type':'string'} for k in ('record_id','commit','group','reason')}
    schema={'type':'object','properties':{'answer':{'type':'string'},'results':{'type':'array','items':{'type':'object','properties':fields,'required':list(fields),'additionalProperties':False}}},'required':['answer','results'],'additionalProperties':False}
    if share_title is not None:
        schema['properties']['title']={'type':'string'};schema['required'].append('title')
        if share_context is not None:
            schema['properties']['selection']={'type':'array','items':{'type':'string'}};schema['required'].append('selection')
    from .prompt_text import load_prompt
    prompt=load_prompt("05_자료찾기.md") + (
        "\n현재 응답 계약은 answer와 results다. results 항목은 record_id, commit, group, reason 문자열이다. "
        "group은 기존 PARA 이름이며 새 묶음을 만들지 마라. reason은 한 줄 설명이다. "
        "검색 결과 기록은 반드시 search_context에서 조회한 실제 ID와 commit을 사용하라. "
        "필요할 때 원본을 읽고, 검색 인덱스만 읽었으면 원문을 읽었다고 주장하지 마라. "
        "최대 20건. MCP 도구만 사용하라.\n" + json.dumps(history,ensure_ascii=False))
    if share_title is not None:
        prompt+='\n공유용 자료 찾기입니다. 현재 공유 목적: '+json.dumps(share_title,ensure_ascii=False)+'\n응답 title은 공유할 자료의 맥락을 한 줄 35자 안팎으로 요약하세요. 기존 선택을 임의로 교체하지 마세요.'
        if share_context is not None:
            prompt+='\n공유용 자료 목록을 대화로 직접 구성합니다. selection은 이번 요청을 반영한 전체 선택 목록이며 기존 자료는 existing:N, 현재 프로젝트 파일은 local:N, 새로 검색한 보존 기록은 record:record_id로 표시합니다. 아래 제공된 ID와 검색 결과 ID만 사용합니다. 새 검색 기록만 results에 함께 반환합니다. 기존 자료는 사용자의 요청에 따라 유지·제외·교체할 수 있으나 관계가 불명확하면 그대로 두고 질문하세요. 오류나 검색 결과 없음은 기존 선택을 비우는 이유가 아닙니다. 최신 버전 요청에는 목록의 실제 버전 근거를 활용하세요. 원본 저장·외부 공유는 하지 않습니다. 로컬 파일명만 확인한 경우 본문을 읽었다고 주장하지 마세요.\n'+json.dumps(share_context,ensure_ascii=False)
    with tempfile.TemporaryDirectory() as scratch:
        base=Path(scratch)
        (base/'schema.json').write_text(json.dumps(schema),encoding='utf-8')
        config='{command='+json.dumps(sys.executable)+',args='+json.dumps(['-m','oi_status_pc.mcp_server','--library',str(home)])+',env={PYTHONPATH='+json.dumps(str(Path(__file__).resolve().parents[1]))+'}}'
        cmd=[cli.executable,'exec','--ignore-user-config','--ephemeral','--skip-git-repo-check','--approve-for-me','-C',scratch,'-m',os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),'-c','mcp_servers.oi_replay='+config,'--json','--output-schema',str(base/'schema.json'),'-o',str(base/'answer.json'),'-']
        proc=subprocess.run(cmd,input=prompt.encode('utf-8'),env=cli.env,capture_output=True,timeout=600,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        if proc.returncode:
            if login_required(proc.stdout + proc.stderr):
                raise RuntimeError('Codex CLI를 찾았지만 로그인 세션이 없습니다.')
            raise RuntimeError('Codex 검색 실패. 모델 접근과 사용량을 확인하세요.')
        answer=json.loads((base/'answer.json').read_text(encoding='utf-8'))
        calls=set()
        for line in proc.stdout.decode('utf-8','replace').splitlines():
            try:item=json.loads(line).get('item',{})
            except ValueError:continue
            if item.get('type')=='mcp_tool_call' and item.get('status')=='completed' and not item.get('error') and not (item.get('result') or {}).get('isError'):
                calls.add((item.get('tool'),item.get('arguments',{}).get('record_id')))
        seen=set()
        for result in answer['results']:
            rid=result['record_id'];source=reader.source(rid)
            if rid in seen or result['commit']!=source['commit']:raise ValueError('검색 결과의 버전 또는 중복 기록을 확인할 수 없습니다.')
            seen.add(rid)
            links=reader.connect()
            try:
                names=[r[0] for r in links.execute("SELECT p.name FROM para_link l JOIN para_space p ON p.id=l.para_space_id WHERE l.record_id=? AND l.state!='rejected' ORDER BY p.name",(rid,))]
                result['group']=' · '.join(names) if names else '아직 연결되지 않은 자료'
            finally:
                links.close()
        if answer['results'] and not any(tool == 'search_context' for tool, rid in calls):
            raise ValueError('검색 인덱스 조회를 확인하지 못했습니다.')
        return answer
