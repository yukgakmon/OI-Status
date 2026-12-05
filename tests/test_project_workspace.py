# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt
from oi_status_pc.core import Library
from oi_status_pc.project_workspace import ProjectWorkspace
from oi_status_pc.project_management_view import ProjectManagementDialog, ProjectStartDialog, ROW_SUBTITLE
from oi_status_pc.__main__ import Window


class ProjectWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory(prefix='oi_workspace_')
        self.root=Path(self.temp.name)
        self.lib=Library(self.root/'library')
        with self.lib.db:self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.ws=ProjectWorkspace(self.lib)
        self.app=QApplication.instance() or QApplication([])

    def tearDown(self):
        self.lib.db.close(); self.temp.cleanup()

    def capture(self):
        _,errors=self.lib.capture('manual')
        self.assertFalse(errors,errors)

    def test_start_reason_templates_and_resource_reference(self):
        resource=self.ws.wiki.topic('SQLite')
        plan=self.ws.proposal('SQLite development','Learn SQLite')
        self.assertEqual('development',plan['template'])
        self.assertEqual([resource],[r['id'] for r in plan['resources']])
        pid=self.ws.create('SQLite development','Learn SQLite','development',['notes'],[resource])
        folder=self.ws.pm.project_folder(pid)
        self.assertTrue((folder/'작업'/'notes').is_dir())
        self.assertEqual('Learn SQLite',self.ws.profile(pid)['intent'])
        self.assertEqual([resource],[r['id'] for r in self.ws.related(pid)])
        childplan=self.ws.proposal('Second feature','Improve the product',pid)
        self.assertEqual(['notes'],childplan['folders'])
        self.assertEqual('development',childplan['template'])
        child=self.ws.create('Second feature','Improve the product','development',['notes'],[resource],pid)
        self.assertEqual(folder,(self.ws.pm.project_folder(child)).parent)
        self.assertEqual(1,len(self.ws.work.list_units(pid)))
        self.ws.confirm(pid,'Learn SQLite','development',['notes'],[resource])
        self.assertEqual(1,len(self.ws.work.list_units(pid)))
        self.ws.confirm(pid,'Learn SQLite','development',['notes','examples'],[resource])
        self.assertEqual(2,len(self.ws.work.list_units(pid)))
        self.assertTrue((folder/'작업'/'notes').is_dir())

    def test_existing_project_confirm_preserves_files_and_updates_goal(self):
        pid=self.ws.pm.create_project('Imported','Unknown grouping')
        f=self.ws.pm.project_folder(pid)/'notes.txt'; f.write_text('old file')
        self.ws.confirm(pid,'Learn from existing notes','free')
        self.assertEqual('old file',f.read_text())
        self.assertEqual('Learn from existing notes',self.lib.db.execute('SELECT grouping_criterion FROM para_space WHERE id=?',(pid,)).fetchone()[0])
        self.assertEqual('user',self.ws.work.contexts(self.ws.work.list_units(pid)[0]['id'])[0]['author'])

    def test_ai_plan_requires_known_resources_and_safe_relative_names(self):
        resource=self.ws.wiki.topic('SQLite')
        payload=self.ws.ai_input('SQLite','Learn SQLite')
        good={'template':'development','folders':['notes'],'resource_ids':[resource]}
        self.assertEqual([resource],[r['id'] for r in self.ws.validate_ai_plan(good,payload)['resources']])
        for folders,resources in [(['../outside'],[resource]),(['.git'],[resource]),(['good'],['missing'])]:
            with self.assertRaises(ValueError):self.ws.validate_ai_plan(dict(good,folders=folders,resource_ids=resources),payload)

    def test_metrics_context_evidence_version_and_search(self):
        pid=self.ws.create('Exam study','Improve the score','study')
        evidence=self.root/'score.txt'; evidence.write_bytes(b'actual score 750')
        work=self.ws.measurement(pid,'Mock exam','750','points','2026-12-04',evidence)
        self.assertEqual(b'actual score 750',evidence.read_bytes())
        self.assertEqual('user',self.ws.work.contexts(work)[0]['author'])
        self.capture()
        m=self.ws.measurements(pid)[0]
        rid=m['evidence_record_id']; self.assertTrue(rid)
        Path(m['evidence_path']).write_bytes(b'new document')
        self.capture()
        self.assertEqual(rid,self.ws.measurements(pid)[0]['evidence_record_id'])
        self.assertEqual(b'actual score 750',self.lib.version_bytes(self.lib.source(rid)))
        self.assertTrue(self.ws.search_context('750'))
        feedback=self.root/'teacher.txt'; feedback.write_text('feedback source',encoding='utf-8')
        unit=self.ws.record_context(pid,'feedback','Revise the introduction',evidence=feedback)
        self.capture()
        artifact=self.ws.context_artifacts(unit)[0]
        self.assertTrue(artifact['record_id'])
        self.assertEqual('feedback source',feedback.read_text(encoding='utf-8'))
        self.assertEqual(b'feedback source',self.lib.version_bytes(self.lib.source(artifact['record_id'])))

    def test_end_resume_and_resource_learning(self):
        pid=self.ws.create('Study','Learn something','study')
        resource=self.ws.wiki.topic('Learning')
        file=self.ws.pm.project_folder(pid)/'note.md'; file.write_text('evidence')
        self.capture()
        self.ws.finish(pid,'completed','Finished exercise','A useful technique','Learning')
        self.assertEqual('completed',self.ws.structure.lifecycle(pid)['status'])
        self.assertEqual('A useful technique',self.ws.wiki.entries(resource)[0]['body'])
        self.assertEqual(pid,self.ws.wiki.evidence(self.ws.wiki.entries(resource)[0]['id'])[0]['project_id'])
        self.assertEqual('evidence',file.read_text())
        self.ws.resume(pid)
        self.assertEqual('active',self.ws.structure.lifecycle(pid)['status'])
        self.assertEqual('evidence',file.read_text())
        self.assertFalse(self.lib.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_project_start_one_prompt_at_a_time(self):
        dlg=ProjectStartDialog()
        try:
            self.assertEqual(0,dlg.steps.currentIndex())
            self.assertFalse(dlg.next_button.isEnabled())
            dlg.project_input.setText('영상 제작')
            dlg.advance()
            self.assertEqual(1,dlg.steps.currentIndex())
            self.assertFalse(dlg.next_button.isEnabled())
            dlg.intent_input.setPlainText('배운 내용을 다른 사람에게 설명하고 싶어서')
            dlg.back_button.click()
            self.assertEqual('영상 제작',dlg.project_input.text())
            dlg.advance()
            self.assertEqual('배운 내용을 다른 사람에게 설명하고 싶어서',dlg.intent_input.toPlainText())
            dlg.advance()
            self.assertEqual(dlg.DialogCode.Accepted,dlg.result())
        finally:dlg.deleteLater(); self.app.processEvents()

    def test_progress_screen_tasks_changes_supporter_and_archive(self):
        pid=self.ws.create('Presentation','Make the final slides','assignment')
        path=self.ws.pm.project_folder(pid)/'draft.md'; path.write_text('first'); self.capture()
        rid=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(path),)).fetchone()[0]
        with self.lib.db:self.ws.work.propose_question(rid,'Why did this change?',pid)
        dlg=ProjectManagementDialog(self.lib,selected_project=pid)
        try:
            self.assertEqual(5,dlg.tabs.count())
            self.assertEqual('진행 상황',dlg.tabs.tabText(0))
            self.assertEqual('작업 자료',dlg.tabs.tabText(1))
            self.assertEqual('변화 기록',dlg.tabs.tabText(2))
            self.assertEqual('Supporter',dlg.tabs.tabText(3))
            dlg.show(); self.app.processEvents()
            self.assertFalse(dlg.sidebar.isVisible())
            self.assertFalse(dlg.supporter.isVisible())
            self.assertTrue(dlg.active_question)
            dlg.tabs.setCurrentIndex(3); self.app.processEvents()
            self.assertTrue(dlg.supporter.isVisible())
            self.assertIn('Why did this change?',dlg.question.text())
            self.assertTrue(dlg.support_evidence.isVisible())
            dlg.support_evidence.click()
            self.assertEqual(2,dlg.tabs.currentIndex())
            self.assertEqual(dlg.support_unit,dlg.selected_unit())
            self.assertEqual('연결 자료',dlg.change_tabs.tabText(2))
            dlg.tabs.setCurrentIndex(3)
            dlg.response.setText('partial answer'); dlg.reload_progress()
            self.assertEqual('partial answer',dlg.response.text())
            dlg.response.setText('Because of feedback'); dlg.answer_supporter()
            self.assertIsNone(dlg.active_question)
            self.assertTrue(dlg.support_empty.isVisible())
            dlg.tabs.setCurrentIndex(0)
            self.assertTrue(self.ws.search_context('Because of feedback'))
            dlg.quick_task.setText('Revise slides'); dlg.add_progress_task()
            self.assertEqual(1,dlg.progress_tasks.count())
            dlg.progress_tasks.item(0).setCheckState(Qt.CheckState.Checked)
            self.assertIsNone(dlg.progress_tasks.item(0).data(Qt.ItemDataRole.UserRole))
            self.assertEqual('done',self.ws.pm.tasks(pid)[0]['state'])
            self.assertGreaterEqual(dlg.units.count(),1)
            dlg.projects.setCurrentRow(0); self.app.processEvents()
            self.assertTrue(dlg.sidebar.isVisible())
            self.assertTrue(dlg.all_task_list.isVisible())
            project_card=next(dlg.projects.item(i) for i in range(dlg.projects.count()) if dlg.projects.item(i).data(Qt.ItemDataRole.UserRole)==pid)
            self.assertEqual('남은 할 일 0개',project_card.data(ROW_SUBTITLE))
            self.assertFalse(dlg.all_journal_list.isVisible())
            self.assertEqual(1,dlg.all_task_list.count())
            self.assertIsNone(dlg.all_task_list.item(0).data(Qt.ItemDataRole.UserRole))
            self.ws.finish(pid,'abandoned')
            dlg.archive_toggle.setChecked(True)
            dlg.reload_projects(pid); dlg.select_project(dlg.projects.currentItem())
            self.assertTrue(dlg.archived)
            dlg.finish_project()
            self.assertEqual('active',self.ws.structure.lifecycle(pid)['status'])
        finally:dlg.close(); dlg.deleteLater(); self.app.processEvents()

    def test_supporter_answer_optional_todo_and_learning(self):
        pid=self.ws.create('SQL 연습','학습','study')
        folder=self.ws.pm.project_folder(pid);f=folder/'work.md';f.write_text('first',encoding='utf-8');self.capture()
        rid=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(f),)).fetchone()[0]
        with self.lib.db:self.ws.work.propose_question(rid,'다음에 무엇을 확인할까요?',pid,target_kind='next_action',benefit='다음 실습 계획')
        dlg=ProjectManagementDialog(self.lib,selected_project=pid)
        try:
            dlg.show(); dlg.tabs.setCurrentIndex(3); self.app.processEvents()
            self.assertTrue(dlg.support_followup.isVisible())
            dlg.response.setText('LEFT JOIN 다시 실습');dlg.support_followup.setChecked(True);dlg.answer_supporter()
            self.assertEqual('LEFT JOIN 다시 실습',self.ws.pm.tasks(pid)[0]['title'])
            self.assertFalse(dlg.active_question)
            f.write_text('second',encoding='utf-8');self.capture()
            rid=self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(f),)).fetchone()[0]
            with self.lib.db:self.ws.work.propose_question(rid,'어떤 점을 배웠나요?',pid,target_kind='learning',benefit='다음 학습 활용',resource_topic='SQL')
            dlg.reload_progress(); self.app.processEvents(); self.assertTrue(dlg.support_followup.isVisible())
            dlg.response.setText('NULL은 AVG 집계에서 제외된다');dlg.support_followup.setChecked(True);dlg.answer_supporter()
            topic=self.ws.wiki.find('SQL')[0]['id']
            entry=self.ws.wiki.entries(topic)[0]
            self.assertEqual('NULL은 AVG 집계에서 제외된다',entry['body'])
            self.assertEqual('user',entry['author'])
        finally:dlg.close();dlg.deleteLater();self.app.processEvents()

    def test_hierarchy_floating_manual_actions(self):
        from unittest.mock import patch
        parent=self.ws.create('상위 활동','꾸준히 진행','free')
        child=self.ws.create('하위 활동','작업을 진행','free',parent=parent)
        inactive=self.ws.create('종료 활동','끝난 일','free')
        self.ws.finish(inactive,'completed')
        w=Window(self.root/'library',idle=True);w.show();self.app.processEvents()
        try:
            ids=[w.project_dialog.projects.item(i).data(Qt.ItemDataRole.UserRole) for i in range(w.project_dialog.projects.count())]
            self.assertLess(ids.index(parent),ids.index(child));self.assertNotIn(inactive,ids)
            child_item=w.project_dialog.projects.item(ids.index(child));self.assertIn('상위 활동',child_item.toolTip())
            w.project_dialog.archive_toggle.setChecked(True)
            ids=[w.project_dialog.projects.item(i).data(Qt.ItemDataRole.UserRole) for i in range(w.project_dialog.projects.count())]
            self.assertIn(inactive,ids)
            w.project_dialog.reload_projects(child)
            w.showMinimized();self.app.processEvents();w._update_floating_actions();self.app.processEvents()
            self.assertTrue(w.floating.isVisible())
            with self.lib.db:self.lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_auto_consent','yes')")
            with patch.object(w,'capture') as captured:w.checkpoint();captured.assert_called_once_with('manual',force_ai=False)
            w.finish_scrap_page(('https://example.com','페이지'))
            path=self.ws.pm.project_folder(child)/'참고자료'/'웹 스크랩'/'페이지.md'
            self.assertTrue(path.exists())
            w.showNormal();self.app.processEvents();w._update_floating_actions();self.assertFalse(w.floating.isVisible())
        finally:w.close();w.deleteLater();self.app.processEvents()

    def test_main_first_screen_and_navigation(self):
        project=self.ws.create('Archive example','Retain the work','free')
        self.ws.finish(project,'completed')
        w=Window(self.root/'library',idle=True); w.show(); self.app.processEvents()
        try:
            self.assertEqual('작업 공간',w.navigation.tabText(0))
            self.assertTrue(w.project_dialog.isVisible()); self.assertFalse(w.overview.isVisible())
            w.navigation.setCurrentIndex(1); self.app.processEvents()
            self.assertTrue(w.retrieval.isVisible()); self.assertFalse(w.project_dialog.isVisible())
            w.navigation.setCurrentIndex(2); self.app.processEvents()
            self.assertTrue(w.graph.isVisible())
            w.graph.select(('space',project))
            self.assertTrue(w.graph.open_space_button.isEnabled())
            w.graph.open_space_button.click(); self.app.processEvents()
            self.assertEqual(project,w.project_dialog.project_id)
            self.assertTrue(w.project_dialog.archived)
            self.assertTrue(w.project_dialog.isVisible())
            w.project_dialog.finish_project()
            self.assertEqual('active',self.ws.structure.lifecycle(project)['status'])
            w.navigation.setCurrentIndex(0); self.app.processEvents()
            self.assertTrue(w.project_dialog.isVisible())
        finally:w.close(); w.lib.db.close(); w.deleteLater(); self.app.processEvents()

if __name__=='__main__':unittest.main()
