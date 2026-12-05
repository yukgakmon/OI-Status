# SPDX-License-Identifier: GPL-3.0-only
import json
import tempfile
import unittest
from pathlib import Path
from oi_status_pc.core import Library
from oi_status_pc.project_management import ProjectManagement
from oi_status_pc.work_records import WorkRecords, install_guidelines
from oi_status_pc.codex_drafts import apply, prepare_supporter_scopes, validate_reviews


class WorkRecordsTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='oi_work_records_')
        self.root=Path(self.temp.name)
        self.lib=Library(self.root/'library')
        self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.lib.db.commit()
        self.management=ProjectManagement(self.lib)
        self.work=WorkRecords(self.lib)
        self.project=self.management.create_project('발표','발표 준비')
        self.folder=self.management.project_folder(self.project)

    def tearDown(self):
        self.lib.db.close(); self.temp.cleanup()

    def capture(self):
        message,errors=self.lib.capture('manual'); self.assertFalse(errors,errors); return message

    def record_id(self,path):
        return self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(path),)).fetchone()[0]

    def test_managed_project_capture_and_grouping_without_ai(self):
        a=self.folder/'outline.md'; b=self.folder/'slides.txt'; other=self.folder/'reference'; other.mkdir(); c=other/'note.md'
        for path in (a,b,c): path.write_text('initial',encoding='utf-8')
        self.assertIn('3개',self.capture()) # generated AGENTS.md is excluded
        units=self.work.list_units(self.project)
        self.assertEqual(len(units),2)
        group=next(u for u in units if len(self.work.evidence(u['id']))==2)
        self.assertEqual({r['id'] for r in self.work.evidence(group['id'])},{self.record_id(a),self.record_id(b)})
        self.assertEqual(self.work.contexts(group['id']),[])
        self.assertIn('0개',self.capture()); self.assertEqual(len(self.work.list_units(self.project)),2)
        self.work.user_context(group['id'],'reason','발표 방향을 바꾸었다')
        self.assertEqual(self.work.contexts(group['id'])[0]['author'],'user')

    def test_first_import_not_activity_and_new_version_inherits_confirmed_project(self):
        external=self.root/'external'; external.mkdir(); f=external/'notes.md'; f.write_text('old',encoding='utf-8')
        self.lib.add_source(external,consent=True); self.capture()
        first=self.record_id(f); self.lib.link(first,self.project,'approved')
        self.assertEqual(len(self.work.list_units(self.project)),0)
        f.write_text('new',encoding='utf-8'); self.capture(); later=self.record_id(f)
        self.assertNotEqual(first,later)
        units=self.work.list_units(self.project); self.assertEqual(len(units),1)
        self.assertEqual([r['id'] for r in self.work.evidence(units[0]['id'])],[later])
        self.assertEqual(self.lib.version_bytes(self.lib.source(first)),b'old')

    def test_ai_guidelines_and_agent_log_are_not_user_intent(self):
        guide=self.folder/'AGENTS.md'; self.assertIn('OI_STATUS_WORK_RECORDS_V1',guide.read_text(encoding='utf-8'))
        install_guidelines(self.folder); self.assertEqual(guide.read_text(encoding='utf-8').count('OI_STATUS_WORK_RECORDS_V1'),1)
        file=self.folder/'outline.md'; file.write_text('new',encoding='utf-8')
        logs=self.folder/'.oi-worklog'; logs.mkdir(); log=logs/'task.json'
        log.write_text(json.dumps({'summary':'수정 관찰','reason':'AI가 이해한 이유','result':'테스트 통과 주장','related_paths':['outline.md','../outside.md']},ensure_ascii=False),encoding='utf-8')
        self.capture()
        agent=next(u for u in self.work.list_units(self.project) if u['kind']=='agent')
        file_unit=next(u for u in self.work.list_units(self.project) if u['kind']=='capture')
        self.assertEqual({r['author'] for r in self.work.contexts(agent['id'])},{'ai_agent'})
        self.assertEqual({r['author'] for r in self.work.contexts(file_unit['id'])},{'ai_agent'})
        self.assertFalse(any(r['author']=='user' for r in self.work.contexts(file_unit['id'])))
        self.assertEqual(self.lib.version_bytes(self.lib.source(self.record_id(log))),log.read_bytes())
        bad=logs/'invalid.json'; bad.write_text('not JSON',encoding='utf-8'); self.capture()
        self.assertTrue(self.record_id(bad))

    def test_question_cap_merge_answer_and_skip(self):
        ids=[]
        for i in range(5):
            f=self.folder/f'file{i}.txt'; f.write_text(str(i),encoding='utf-8'); self.capture(); ids.append(self.record_id(f))
            with self.lib.db: self.work.propose_question(ids[-1],f'질문 {i}',self.project)
        active=self.work.questions(self.project); self.assertEqual(len(active),3)
        with self.lib.db: self.assertIsNone(self.work.propose_question(ids[0],'오래된 질문 재요청',self.project))
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM context_question WHERE state='open'").fetchone()[0],3)
        first=active[0]; qid=first['id']
        with self.lib.db: self.assertEqual(self.work.propose_question(ids[-1],'갱신 질문',self.project),qid)
        self.assertEqual(len(self.work.questions(self.project)),3)
        self.assertTrue(self.work.answer(qid,'사용자가 결정한 맥락'))
        self.assertFalse(self.work.answer(qid,'중복 답변'))
        self.assertIn('사용자가 결정한 맥락',[r['body'] for r in self.work.contexts(first['unit_id']) if r['author']=='user'])
        with self.lib.db: self.assertIsNone(self.work.propose_question(ids[-1],'같은 작업 재질문',self.project))
        other=self.work.questions(self.project)[0]; self.work.dismiss(other['id'])
        self.assertEqual(len(self.work.questions(self.project)),1)
        self.assertEqual(len(self.work.list_units(self.project)),5) # skipping never deletes evidence

    def test_tasks_and_direct_context_have_human_provenance(self):
        task=self.management.add_task(self.project,'초안 수정')
        self.management.set_task_done(task,True); self.management.set_task_done(task,True)
        plan=self.work.list_units(self.project)[0]
        self.assertEqual([r['kind'] for r in self.work.contexts(plan['id'])],['intent','task_state'])
        self.assertEqual({r['author'] for r in self.work.contexts(plan['id'])},{'user'})
        f=self.folder/'outline.md'; f.write_text('output',encoding='utf-8'); self.capture()
        change=next(u for u in self.work.list_units(self.project) if u['kind']=='capture')
        self.work.attach_task(change['id'],task)
        self.assertEqual([r['id'] for r in self.work.tasks_for_unit(change['id'])],[task])
        feedback=self.work.manual_context(self.project,'feedback','청중이 내용을 이해하지 못했다')
        self.assertEqual(self.work.contexts(feedback)[0]['author'],'user')
        self.assertFalse(self.lib.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_ai_proposal_asks_only_once_per_capture_group(self):
        files=[self.folder/'a.md',self.folder/'b.md']
        for f in files: f.write_text('test',encoding='utf-8')
        self.capture(); ids=[self.record_id(x) for x in files]
        proposals=[dict(record_id=rid,title='변화',body='관찰 사실',project_id=self.project,reason='작업 폴더',question='왜 수정했나요?',decision='ask_user') for rid in ids]
        apply(self.lib,proposals,ids); apply(self.lib,proposals,ids)
        self.assertEqual(len(self.work.questions(self.project)),1)
        self.assertEqual(len(self.work.list_units(self.project)),1)

    def test_supporter_review_group_selection_and_typed_answer(self):
        a=self.folder/'outline.md'; b=self.folder/'slides.md'
        a.write_text('old',encoding='utf-8'); b.write_text('old',encoding='utf-8'); self.capture()
        a.write_text('new',encoding='utf-8'); b.write_text('new',encoding='utf-8'); self.capture()
        ids=[self.record_id(a),self.record_id(b)]
        scopes=prepare_supporter_scopes(self.lib,[{'id':rid,'baseline':False,'ai_input_action':'content_on_demand'} for rid in ids])
        self.assertEqual(1,len(scopes)); self.assertEqual(set(ids),set(scopes[0]['record_ids']))
        review=dict(unit_id=scopes[0]['unit_id'],record_id=ids[0],selected_elements=['변화','판단'],
                    title='발표 순서 변경',known_summary='두 파일의 설명 순서 변경',target_kind='intent',
                    rationale='사용자가 바꾸려는 목표는 미확인',benefit='다음 발표의 수정 방향을 정할 수 있음',
                    question='어떤 이해를 돕기 위해 바꿨나요?',resource_topic='')
        proposals=[dict(record_id=rid,title='설명 수정',body='확인된 변화',project_id=self.project,reason='작업 공간',
                        question='',decision='grounded') for rid in ids]
        apply(self.lib,proposals,ids,[review],scopes)
        self.assertEqual('발표 순서 변경',self.lib.db.execute('SELECT title FROM pc_work_unit WHERE id=?',(review['unit_id'],)).fetchone()[0])
        self.assertEqual('두 파일의 설명 순서 변경',self.lib.db.execute('SELECT known_summary FROM pc_work_review WHERE unit_id=?',(review['unit_id'],)).fetchone()[0])
        self.assertEqual(2,len(self.work.evidence(review['unit_id'])))
        self.assertEqual(1,len(self.work.questions(self.project)))
        q=self.work.questions(self.project)[0]; self.assertEqual('intent',q['target_kind']); self.assertEqual(review['benefit'],q['benefit'])
        self.assertTrue(self.work.answer(q['id'],'핵심을 먼저 이해하게 하기 위해'))
        ctx=self.work.contexts(review['unit_id']); self.assertEqual('intent',ctx[0]['kind']); self.assertEqual('user',ctx[0]['author'])
        self.assertEqual('두 파일의 설명 순서 변경',self.lib.db.execute('SELECT known_summary FROM pc_work_review WHERE unit_id=?',(review['unit_id'],)).fetchone()[0])
        with self.lib.db:self.assertIsNone(self.work.propose_question(ids[1],'같은 의도?',self.project,target_kind='intent'))
        self.assertFalse(self.lib.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_supporter_review_optional_and_invalid_scope_guard(self):
        a=self.folder/'note.md'; a.write_text('saved',encoding='utf-8'); self.capture()
        rid=self.record_id(a); scopes=prepare_supporter_scopes(self.lib,[{'id':rid,'baseline':True,'ai_input_action':'content_on_demand'}])
        self.assertEqual(1,len(scopes)) # real newly created project files are not initial collection
        review=dict(unit_id=scopes[0]['unit_id'],record_id=rid,selected_elements=['결과'],title='자료 저장',
                    known_summary='자료를 저장함',target_kind='',rationale='의미 있는 공백 없음',benefit='',question='',resource_topic='')
        proposals=[dict(record_id=rid,title='자료 저장',body='자료를 저장함',project_id=self.project,reason='작업 공간',
                        question='',decision='grounded')]
        self.assertRaises(ValueError,validate_reviews,[dict(review,record_id='not-offered')],scopes)
        self.assertRaises(ValueError,validate_reviews,[dict(review,question='왜?',target_kind='reason',benefit='정리')],scopes)
        apply(self.lib,proposals,[rid],[review],scopes)
        self.assertFalse(self.work.questions(self.project))
        self.assertEqual('ready',self.lib.db.execute('SELECT state FROM pc_pending WHERE record_id=?',(rid,)).fetchone()[0])
        self.assertEqual('자료를 저장함',self.lib.db.execute('SELECT known_summary FROM pc_work_review').fetchone()[0])

if __name__=='__main__': unittest.main()