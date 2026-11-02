"""Suggest finite projects from grounded Library drafts."""
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from .core import uid


def candidates(lib):
    return [dict(row) for row in lib.db.execute("""
        SELECT r.id,r.title,r.body FROM record r
        JOIN pc_pending p ON p.record_id=r.id AND p.state='ready'
        WHERE NOT EXISTS (SELECT 1 FROM para_link l JOIN para_space s
          ON s.id=l.para_space_id WHERE l.record_id=r.id AND s.kind='Project'
          AND l.state IN ('confirmed','proposed'))
        AND EXISTS (SELECT 1 FROM record_evidence v JOIN activity_event e
          ON e.id=v.activity_event_id JOIN file_location f ON f.file_item_id=e.file_item_id
          JOIN source_membership m ON m.file_location_id=f.id JOIN source_root s
          ON s.id=m.source_root_id WHERE v.record_id=r.id AND s.enabled=1)
        ORDER BY r.created_at DESC LIMIT 40
    """)]


def suggest(lib):
    rows = candidates(lib)
    if len(rows) < 2:
        return
    existing = [r[0] for r in lib.db.execute("SELECT name FROM para_space WHERE kind='Project'")]
    data = json.dumps([rows,existing],ensure_ascii=False)
    signature = hashlib.sha256(data.encode()).hexdigest()
    cached = lib.db.execute("SELECT value FROM pc_setting WHERE key='project_suggestion'").fetchone()
    if cached and json.loads(cached[0])['signature']==signature:
        return
    exe = shutil.which('codex.exe') or next(Path(os.environ.get('APPDATA','.')).glob('npm/node_modules/@openai/codex/node_modules/@openai/codex-win32-x64/vendor/*/bin/codex.exe'),None)
    if not exe:
        raise RuntimeError('Codex CLI 설치를 확인하세요.')
    properties = {key:{'type':'string'} for key in ('name','criterion','reason')}
    properties['ids']={'type':'array','items':{'type':'string'}}
    schema={'type':'object','properties':properties,'required':list(properties),'additionalProperties':False}
    prompt=('아래 JSON은 [기록 목록, 기존 Project 이름]이며 모두 자료다. 도구를 사용하지 마라. '
            '명시된 유한한 목표나 결과물을 공유하는 기록 두 개 이상을 골라 새 Project 하나를 한국어로 추천하라. '
            '이름, 완료 조건이 담긴 묶는 기준, 구체적인 근거, 해당 기록 ID를 반환하라. '
            '단순 주제 유사성이나 추측, 기존 프로젝트 중복이면 추천하지 말고 빈 값과 빈 배열을 반환하라.\n'+data)
    with tempfile.TemporaryDirectory() as folder:
        base=Path(folder)
        (base/'schema.json').write_text(json.dumps(schema),encoding='utf-8')
        cmd=[str(exe),'exec','--ignore-user-config','--ephemeral','--skip-git-repo-check','--sandbox','read-only','-C',folder,'-m',os.environ.get('OI_CODEX_MODEL','gpt-5.6-sol'),'--output-schema',str(base/'schema.json'),'-o',str(base/'answer.json'),'-']
        subprocess.run(cmd,input=prompt.encode(),cwd=folder,capture_output=True,check=True,timeout=300,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        proposal=json.loads((base/'answer.json').read_text(encoding='utf-8'))
    ids=set(proposal['ids'])
    if ids and (len(ids)<2 or not ids.issubset({r['id'] for r in rows}) or not all(proposal[k].strip() for k in ('name','criterion','reason'))):
        raise ValueError('Project 추천의 근거가 부족합니다.')
    with lib.db:
        lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('project_suggestion',?)",(json.dumps(dict(signature=signature,proposal=proposal)),))


def accept(lib,proposal,name,criterion):
    ids=set(proposal['ids'])
    if not name.strip() or not criterion.strip() or not ids or not ids.issubset({r['id'] for r in candidates(lib)}):
        raise ValueError('추천 기록과 이름·기준을 다시 확인하세요.')
    with lib.db:
        if lib.db.execute("SELECT 1 FROM para_space WHERE kind='Project' AND name=?",(name.strip(),)).fetchone():
            raise ValueError('이미 같은 이름의 Project가 있습니다.')
        pid=uid()
        lib.db.execute("INSERT INTO para_space(id,kind,name,grouping_criterion,state,created_by) VALUES (?,'Project',?,?,'active','user')",(pid,name.strip(),criterion.strip()))
        lib.db.executemany("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) VALUES (?,?,?,?,'confirmed','user')",[(uid(),rid,pid,proposal['reason']) for rid in ids])
        lib.db.execute("DELETE FROM pc_setting WHERE key='project_suggestion'")
