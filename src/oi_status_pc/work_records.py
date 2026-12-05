# SPDX-License-Identifier: GPL-3.0-only
"""Evidence-backed work units, explicit human context, and non-accumulating questions."""
import hashlib
import json
import subprocess
from pathlib import Path
from .core import now, uid

CONTEXT_KINDS = {'intent','decision','reason','feedback','result','learning','next_action','observation','task_state'}
QUESTION_KINDS = CONTEXT_KINDS - {'task_state'}
AGENT_LOG_DIR = '.oi-worklog'
GUIDELINE = '''## OI Status project work records
When completing a meaningful task, write one UTF-8 JSON file in `.oi-worklog/` with a unique filename. Do not rewrite previous logs. Use these string fields: `summary`, `intent`, `decision`, `reason`, `result`, `learning`, `next_action`. Omit unknown values; do not invent user intentions or test outcomes. `related_paths` is an optional list of relative paths genuinely changed in this task. A user's own choices must be distinguished from your suggestions. Do not include credentials, secrets, full chat transcripts, or private unrelated data. Use the normal project files for work; this record is not a substitute for changes or tests. Record meaningful work only, not every edit. OI Status will preserve the original logs and label them as AI-authored. Follow this guidance together with the project's existing rules.
'''


def install_guidelines(folder):
    """Append one marked block, never replace existing project guidance."""
    path=Path(folder)/'AGENTS.md'
    if path.is_symlink():
        raise ValueError('링크인 작업 지침은 수정하지 않습니다.')
    old=path.read_text(encoding='utf-8') if path.exists() else ''
    marker='<!-- OI_STATUS_WORK_RECORDS_V1 -->'
    if marker not in old:
        with path.open('a',encoding='utf-8') as f:
            f.write(('\n\n' if old else '')+marker+'\n'+GUIDELINE)
    return path


class WorkRecords:
    def __init__(self, library):
        self.lib=library
        self.db=library.db

    def _unit(self, project_id, key, kind, title, observed_at=None):
        row=self.db.execute('SELECT id FROM pc_work_unit WHERE project_id=? AND source_key=?',(project_id,key)).fetchone()
        if row: return row[0]
        unit_id=uid(); stamp=now()
        self.db.execute('INSERT INTO pc_work_unit VALUES (?,?,?,?,?,?,?)',(unit_id,project_id,key,kind,title,observed_at or stamp,stamp))
        return unit_id

    def _context(self, unit, kind, body, author, source):
        if kind not in CONTEXT_KINDS or author not in ('user','ai_agent','ai_suggestion') or not isinstance(body,str) or not body.strip():
            raise ValueError('기록 내용 또는 분류가 올바르지 않습니다.')
        self.db.execute('INSERT INTO pc_work_context VALUES (?,?,?,?,?,?,?) ON CONFLICT(unit_id,kind,author,source_id) DO NOTHING',
                        (uid(),unit,kind,body.strip(),author,source,now()))

    def sync_record(self, record_id):
        """Inside caller transaction. Never turn baseline imports into work events."""
        evidence=self.db.execute('''SELECT e.kind,e.occurred_at,g.id AS capture_id,s.value
          FROM record_evidence re JOIN activity_event e ON e.id=re.activity_event_id
          JOIN git_capture_event ge ON ge.activity_event_id=e.id JOIN git_capture g ON g.id=ge.git_capture_id
          JOIN pc_setting s ON s.key='source:'||re.record_id
          WHERE re.record_id=? AND g.state='committed' ORDER BY e.occurred_at LIMIT 1''',(record_id,)).fetchone()
        if not evidence or evidence['kind']=='manual': return []
        path=Path(json.loads(evidence['value'])['path'])
        if '공유·제출' in path.parts and any(part.startswith('공유본 v') or part=='현재 공유본' for part in path.parts):return []
        if path.name=='AGENTS.md' and self.db.execute("SELECT 1 FROM pc_setting WHERE key=?",('oi-guideline:'+str(path),)).fetchone(): return []
        agent=path.parent.name==AGENT_LOG_DIR and path.suffix.lower()=='.json'
        units=[]
        for p in self.db.execute('''SELECT p.id FROM para_link l JOIN para_space p ON p.id=l.para_space_id
            WHERE l.record_id=? AND l.state='confirmed' AND p.kind IN ('Project','Area')''',(record_id,)).fetchall():
            pid=p['id']; old=self.db.execute('SELECT unit_id FROM pc_work_unit_record WHERE project_id=? AND record_id=?',(pid,record_id)).fetchone()
            if old:
                units.append(old[0]); continue
            folder=path.parent.as_posix()
            key='agent:'+record_id if agent else 'capture:'+evidence['capture_id']+':'+hashlib.sha256(folder.encode()).hexdigest()
            unit=self._unit(pid,key,'agent' if agent else 'capture',('AI 작업 기록' if agent else f'{path.parent.name or path.name} · 수집된 변화'),evidence['occurred_at'])
            self.db.execute('INSERT INTO pc_work_unit_record VALUES (?,?,?,?)',(unit,pid,record_id,now()))
            units.append(unit)
            # A classification/confirmation can happen after a question was already answered.
            for q in self.db.execute('''SELECT w.question_id,w.status,w.target_kind,a.id AS answer_id,a.body
                FROM pc_work_question w JOIN context_question q ON q.id=w.question_id
                LEFT JOIN context_answer a ON a.question_id=q.id
                WHERE w.project_id=? AND q.record_id=? AND w.unit_id IS NULL''',(pid,record_id)).fetchall():
                self.db.execute('UPDATE pc_work_question SET unit_id=?,scope_key=? WHERE question_id=?',(unit,unit,q['question_id']))
                if q['answer_id']: self._context(unit,q['target_kind'],q['body'],'user',q['answer_id'])
            if agent:
                try:
                    source=self.lib.source(record_id)
                    if int(self.lib.git('cat-file','-s',source['commit']+':'+source['repo_path']))>262144:
                        continue # excessive logs stay available as ordinary captured evidence
                    data=json.loads(self.lib.version_bytes(source).decode('utf-8-sig'))
                    if not isinstance(data,dict): continue
                    fields={'summary':'observation','intent':'intent','decision':'decision','reason':'reason','result':'result','learning':'learning','next_action':'next_action'}
                    for name,kind in fields.items():
                        value=data.get(name)
                        if isinstance(value,str) and value.strip() and len(value)<=10000:
                            self._context(unit,kind,value,'ai_agent',record_id)
                    # Attach explicit path evidence only from the same capture and project.
                    for candidate in data.get('related_paths',[]) if isinstance(data.get('related_paths'),list) else []:
                        if not isinstance(candidate,str): continue
                        relative=Path(candidate)
                        if relative.is_absolute() or '..' in relative.parts: continue
                        candidate_path=str(path.parent.parent / relative)
                        match=self.db.execute('''SELECT re.record_id FROM git_capture_event ge JOIN record_evidence re ON re.activity_event_id=ge.activity_event_id
                            JOIN pc_setting s ON s.key='source:'||re.record_id JOIN para_link pl ON pl.record_id=re.record_id
                            WHERE ge.git_capture_id=? AND json_extract(s.value,'$.path')=? AND pl.para_space_id=? AND pl.state='confirmed' LIMIT 1''',
                            (evidence['capture_id'],candidate_path,pid)).fetchone()
                        if match and match[0]!=record_id:
                            other=self.db.execute('SELECT unit_id FROM pc_work_unit_record WHERE project_id=? AND record_id=?',(pid,match[0])).fetchone()
                            if other:
                                for name,kind in fields.items():
                                    value=data.get(name)
                                    if isinstance(value,str) and value.strip() and len(value)<=10000:
                                        self._context(other[0],kind,value,'ai_agent',record_id)
                except (ValueError,UnicodeError,OSError,subprocess.SubprocessError):
                    pass  # Original captured file remains available even if the log is malformed.
        return units

    def sync(self, record_ids):
        with self.db:
            for rid in record_ids: self.sync_record(rid)

    def user_context(self, unit, kind, body):
        with self.db:
            self._context(unit,kind,body,'user',uid())
        return unit

    def manual_context(self, project_id, kind, body, title=None):
        if not self.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind IN ('Project','Area')",(project_id,)).fetchone():
            raise ValueError('Project 또는 Area를 선택하세요.')
        with self.db:
            key=uid(); unit=self._unit(project_id,'manual:'+key,'manual',title or body.strip()[:80])
            self._context(unit,kind,body,'user',key)
        return unit

    def evidence(self, unit):
        return self.db.execute('''SELECT r.id,r.title,r.body,wr.linked_at,l.state AS link_state
            FROM pc_work_unit_record wr JOIN record r ON r.id=wr.record_id
            LEFT JOIN para_link l ON l.record_id=wr.record_id AND l.para_space_id=wr.project_id
            WHERE wr.unit_id=? AND l.state='confirmed' ORDER BY r.created_at,r.id''',(unit,)).fetchall()

    def contexts(self, unit):
        return self.db.execute('SELECT * FROM pc_work_context WHERE unit_id=? ORDER BY recorded_at,id',(unit,)).fetchall()

    def record_task(self, task_id, project_id, title, state):
        unit=self._unit(project_id,'task:'+task_id,'planning',title)
        self.db.execute('INSERT OR IGNORE INTO pc_work_unit_task VALUES (?,?)',(unit,task_id))
        self._context(unit,'intent' if state=='created' else 'task_state',title if state=='created' else state,'user',uid())
        return unit

    def attach_task(self, unit, task_id):
        with self.db:
            if not self.db.execute('''SELECT 1 FROM pc_work_unit u JOIN pc_project_task t ON u.project_id=t.project_id WHERE u.id=? AND t.id=?''',(unit,task_id)).fetchone():
                raise ValueError('같은 프로젝트의 할 일만 연결할 수 있습니다.')
            self.db.execute('INSERT OR IGNORE INTO pc_work_unit_task VALUES (?,?)',(unit,task_id))

    def tasks_for_unit(self, unit):
        return self.db.execute('SELECT t.* FROM pc_work_unit_task a JOIN pc_project_task t ON t.id=a.task_id WHERE a.unit_id=? ORDER BY t.created_at,t.id',(unit,)).fetchall()

    def list_units(self, project_id):
        # Older records and links confirmed through legacy review surfaces are indexed when needed.
        unindexed=[r[0] for r in self.db.execute('''SELECT DISTINCT l.record_id FROM para_link l
            JOIN record_evidence re ON re.record_id=l.record_id JOIN activity_event e ON e.id=re.activity_event_id
            WHERE l.para_space_id=? AND l.state='confirmed' AND e.kind<>'manual'
            AND NOT EXISTS(SELECT 1 FROM pc_work_unit_record wr WHERE wr.project_id=l.para_space_id AND wr.record_id=l.record_id)''',(project_id,))]
        if unindexed: self.sync(unindexed)
        return self.db.execute('''SELECT u.* FROM pc_work_unit u WHERE u.project_id=? AND (
            u.kind IN ('planning','manual') OR EXISTS(SELECT 1 FROM pc_work_context c WHERE c.unit_id=u.id)
            OR EXISTS(SELECT 1 FROM pc_work_unit_task t WHERE t.unit_id=u.id)
            OR EXISTS(SELECT 1 FROM pc_work_unit_record wr JOIN para_link l ON l.record_id=wr.record_id AND l.para_space_id=wr.project_id
                      WHERE wr.unit_id=u.id AND l.state='confirmed')) ORDER BY u.observed_at DESC,u.id''',(project_id,)).fetchall()

    def propose_question(self, record_id, question, project_id=None, scope_key=None, limit=3, *, target_kind='observation', benefit='', resource_topic=''):
        """Inside caller transaction. Maintain a small active set, not an obligation queue."""
        if not question.strip(): return None
        if not 1<=limit<=3: raise ValueError('질문은 최대 3개만 표시합니다.')
        if target_kind not in QUESTION_KINDS: raise ValueError('질문의 기록 요소가 올바르지 않습니다.')
        if target_kind!='learning':resource_topic=''
        unit=self.db.execute('SELECT unit_id FROM pc_work_unit_record WHERE project_id=? AND record_id=?',(project_id,record_id)).fetchone()
        unit_id=unit[0] if unit else None
        if unit_id and self.db.execute("SELECT 1 FROM pc_work_context WHERE unit_id=? AND author='user' AND (kind=? OR (?='observation' AND kind='reason'))",(unit_id,target_kind,target_kind)).fetchone():
            return None
        scope_key=scope_key or (unit_id or 'record:'+record_id)
        same=self.db.execute('''SELECT w.*,q.question,q.state FROM pc_work_question w JOIN context_question q ON q.id=w.question_id
            WHERE w.project_id IS ? AND w.scope_key=? ORDER BY w.updated_at DESC LIMIT 1''',(project_id,scope_key)).fetchone()
        if same:
            if same['status'] in ('answered','dismissed','superseded'): return None
            if same['status']=='active' and same['state']=='open':
                self.db.execute('UPDATE context_question SET question=? WHERE id=?',(question.strip(),same['question_id']))
                self.db.execute('UPDATE pc_work_question SET updated_at=?,target_kind=?,benefit=?,resource_topic=? WHERE question_id=?',(now(),target_kind,benefit.strip(),resource_topic.strip(),same['question_id']))
                return same['question_id']
        qid=uid(); stamp=now()
        self.db.execute('INSERT INTO context_question(id,record_id,question,created_at) VALUES (?,?,?,?)',(qid,record_id,question.strip(),stamp))
        self.db.execute('INSERT INTO pc_work_question(question_id,unit_id,project_id,scope_key,status,updated_at,target_kind,benefit,resource_topic) VALUES (?,?,?,?,?,?,?,?,?)',(qid,unit_id,project_id,scope_key,'active',stamp,target_kind,benefit.strip(),resource_topic.strip()))
        older=self.db.execute('''SELECT question_id FROM pc_work_question WHERE project_id IS ? AND status='active'
                      ORDER BY updated_at DESC,rowid DESC LIMIT -1 OFFSET ?''',(project_id,limit)).fetchall()
        for old in older:
            self.db.execute("UPDATE pc_work_question SET status='superseded' WHERE question_id=?",(old[0],))
            self.db.execute("UPDATE context_question SET state='skipped' WHERE id=? AND state='open'",(old[0],))
        return qid

    def questions(self, project_id):
        return self.db.execute('''SELECT q.*,w.unit_id,w.target_kind,w.benefit,w.resource_topic FROM pc_work_question w JOIN context_question q ON q.id=w.question_id
            WHERE w.project_id IS ? AND w.status='active' AND q.state='open'
              AND NOT EXISTS(SELECT 1 FROM pc_work_context c WHERE c.unit_id=w.unit_id AND c.author='user'
                  AND (c.kind=w.target_kind OR (w.target_kind='observation' AND c.kind='reason')))
              AND (w.project_id IS NULL OR EXISTS(
                SELECT 1 FROM para_link l WHERE l.record_id=q.record_id AND l.para_space_id=w.project_id AND l.state IN ('confirmed','proposed')))
            ORDER BY w.updated_at DESC LIMIT 3''',(project_id,)).fetchall()

    def answer(self, question_id, body):
        if not body.strip(): return False
        with self.db:
            q=self.db.execute('SELECT record_id,state FROM context_question WHERE id=?',(question_id,)).fetchone()
            if not q or q['state']!='open': return False
            self.db.execute("UPDATE context_question SET state='answered' WHERE id=?",(question_id,))
            aid=uid(); self.db.execute('INSERT INTO context_answer(id,question_id,body,answered_at) VALUES (?,?,?,?)',(aid,question_id,body.strip(),now()))
            w=self.db.execute('SELECT * FROM pc_work_question WHERE question_id=?',(question_id,)).fetchone()
            if w:
                self.db.execute("UPDATE pc_work_question SET status='answered',updated_at=? WHERE question_id=?",(now(),question_id))
                if w['unit_id']: self._context(w['unit_id'],w['target_kind'],body,'user',aid)
            else:
                for unit in self.db.execute('SELECT unit_id FROM pc_work_unit_record WHERE record_id=?',(q['record_id'],)):
                    self._context(unit[0],'observation',body,'user',aid)
            return True

    def dismiss(self, question_id):
        with self.db:
            self.db.execute("UPDATE pc_work_question SET status='dismissed',updated_at=? WHERE question_id=? AND status='active'",(now(),question_id))
            self.db.execute("UPDATE context_question SET state='skipped' WHERE id=? AND state='open'",(question_id,))