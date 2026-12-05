# SPDX-License-Identifier: GPL-3.0-only
"""Aggregated journals and tasks route to their Project or daily Area."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
import tempfile
import unittest
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication

from oi_status_pc.core import Library, now, uid
from oi_status_pc.project_management import ProjectManagement, work_day
from oi_status_pc.project_management_view import ProjectManagementDialog


class AggregateJournalTodoTest(unittest.TestCase):
    def test_project_and_daily_area_items_open_their_space(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_aggregate_') as tmp:
            base = Path(tmp)
            lib = Library(base / 'library')
            with lib.db:
                lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",
                               (str(base / 'workspace'),))
            service = ProjectManagement(lib)
            project_id = service.create_project('발표 준비', '발표 완성')
            area_id = service.daily_area_id()
            service.add_task(project_id, '발표 순서 정리')
            service.add_task(area_id, '장보기')
            service.save_journal(project_id, work_day(), '발표 일지', '초안을 만들었다.')
            service.save_journal(area_id, work_day(), '하루 일지', '집안일을 했다.')
            record_id = uid()
            with lib.db:
                lib.db.execute("INSERT INTO record(id,title,body,created_by,created_at,updated_at) "
                               "VALUES (?,?,?,'user',?,?)",
                               (record_id, '발표 개요', '슬라이드 구성', now(), now()))
                lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) "
                               "VALUES (?,?,?,'발표 자료','confirmed','user')",
                               (uid(), record_id, project_id))
                lib.db.execute('INSERT INTO pc_setting VALUES (?,?)',
                               ('journal:' + work_day(), '예전 방식의 자유 메모'))
                lib.db.execute('CREATE TABLE pc_journal_entry('
                               'id INTEGER PRIMARY KEY,day TEXT,mode TEXT,title TEXT,body TEXT,records TEXT)')
                lib.db.execute('INSERT INTO pc_journal_entry(day,mode,title,body,records) '
                               'VALUES (?,?,?,?,?)',
                               (work_day(), '최근 변화', '기존 작업 일지', '그날 한 일', '[]'))
                lib.db.execute('INSERT INTO pc_journal_entry(day,mode,title,body,records) '
                               'VALUES (?,?,?,?,?)',
                               (work_day(), '최근 변화', '발표 기록 일지', '초안을 봤다',
                                json.dumps([record_id])))

            dialog = ProjectManagementDialog(lib)
            self.assertIsNone(dialog.project_id)
            self.assertEqual(dialog.pages.currentIndex(), 0)
            self.assertEqual(dialog.all_task_list.count(), 2)
            self.assertEqual(dialog.all_journal_list.count(), 5)
            project_task = next(dialog.all_task_list.item(i) for i in range(dialog.all_task_list.count())
                                if dialog.all_task_list.item(i).data(Qt.ItemDataRole.UserRole)[0] == project_id)
            dialog.open_aggregate_task(project_task)
            self.assertEqual(dialog.project_id, project_id)
            self.assertEqual(dialog.tabs.currentIndex(), 0)
            self.assertEqual(dialog.progress_tasks.currentItem().text(), '발표 순서 정리')

            dialog.projects.setCurrentRow(0)
            linked_legacy = next(dialog.all_journal_list.item(i)
                                 for i in range(dialog.all_journal_list.count())
                                 if '발표 기록 일지' in dialog.all_journal_list.item(i).text())
            dialog.open_aggregate_journal(linked_legacy)
            self.assertEqual(dialog.project_id, project_id)
            self.assertEqual(dialog.journal_body.toPlainText(), '초안을 봤다')

            dialog.projects.setCurrentRow(0)
            daily = next(dialog.all_journal_list.item(i) for i in range(dialog.all_journal_list.count())
                         if dialog.all_journal_list.item(i).data(Qt.ItemDataRole.UserRole)[1].startswith('daily:'))
            dialog.open_aggregate_journal(daily)
            self.assertEqual(dialog.project_id, area_id)
            self.assertEqual(dialog.journal_body.toPlainText(), '예전 방식의 자유 메모')
            service.save_journal(area_id, work_day(), '자유 일지', '수정한 메모', journal_id='daily:' + work_day())
            self.assertEqual(lib.db.execute('SELECT value FROM pc_setting WHERE key=?',
                                            ('journal:' + work_day(),)).fetchone()[0], '수정한 메모')
            dialog.close()
            lib.db.close()


if __name__ == '__main__':
    unittest.main()
