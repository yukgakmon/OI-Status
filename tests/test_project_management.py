# SPDX-License-Identifier: GPL-3.0-only
"""Project workspace keeps file provenance, tasks, and optional journals together."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path

from PySide6.QtWidgets import QApplication

from oi_status_pc.core import Library
from oi_status_pc.project_management import ProjectManagement, work_day
from oi_status_pc.project_management_view import ProjectManagementDialog


class ProjectManagementTest(unittest.TestCase):
    def test_captured_file_move_rename_and_followup_capture(self):
        with tempfile.TemporaryDirectory(prefix='oi_project_manage_') as tmp:
            base = Path(tmp)
            incoming = base / 'incoming'
            incoming.mkdir()
            source = incoming / 'plan.md'
            source.write_text('first plan', encoding='utf-8')
            lib = Library(base / 'library')
            lib.add_source(incoming, consent=True)
            with lib.db:
                lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",
                               (str(base / 'workspace'),))
            result, errors = lib.capture('manual')
            self.assertFalse(errors)
            self.assertIn('1개', result)

            service = ProjectManagement(lib)
            project_id = service.create_project('OI/Status', '첫 결과물')
            target = service.import_file(project_id, source, 'move')
            self.assertTrue(target.is_file())
            self.assertFalse(source.exists())
            self.assertEqual(lib.db.execute('SELECT target_path FROM pc_managed_transfer '
                                            "WHERE state='completed'").fetchone()[0], str(target))
            renamed = service.rename_entry(project_id, target, 'scope.md')
            self.assertTrue(renamed.is_file())
            self.assertIsNone(lib.db.execute('SELECT 1 FROM pc_snapshot WHERE path=?',
                                              (str(target),)).fetchone())
            self.assertEqual(lib.db.execute('SELECT path FROM pc_snapshot WHERE path=?',
                                            (str(renamed),)).fetchone()[0], str(renamed))
            subfolder = service.create_folder(project_id, renamed.parent, '결과')
            moved_inside = service.move_entry(project_id, renamed, subfolder)
            self.assertTrue(moved_inside.is_file())
            self.assertEqual(lib.db.execute('SELECT location FROM file_location WHERE active=1 '
                                            'AND location=?', (str(moved_inside),)).fetchone()[0],
                             str(moved_inside))
            moved_inside.write_text('second plan', encoding='utf-8')
            result, errors = lib.capture('manual')
            self.assertFalse(errors)
            self.assertIn('1개', result)
            self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM pc_snapshot WHERE path=?',
                                            (str(moved_inside),)).fetchone()[0], 1)
            lib.db.close()

    def test_project_tasks_journal_and_uncaptured_import(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_project_journal_') as tmp:
            base = Path(tmp)
            lib = Library(base / 'library')
            with lib.db:
                lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",
                               (str(base / 'workspace'),))
            service = ProjectManagement(lib)
            project_id = service.create_project('발표 준비', '5분 발표 자료')
            folder = service.project_folder(project_id)
            self.assertEqual(service.create_folder(project_id, folder, '자료'), folder / '자료')
            self.assertTrue(service.create_note(project_id, folder / '자료', '생각').is_file())
            for extension in ('.pptx', '.docx', '.xlsx'):
                created = service.create_document(project_id, folder, '새 작업', extension)
                self.assertTrue(created.is_file())
                if extension == '.pptx':
                    from pptx import Presentation
                    Presentation(created)
                elif extension == '.docx':
                    from docx import Document
                    Document(created)
                else:
                    from openpyxl import load_workbook
                    load_workbook(created)
            outside = base / 'download.txt'
            outside.write_text('reference', encoding='utf-8')
            imported = service.import_file(project_id, outside, 'copy')
            self.assertTrue(outside.exists())
            self.assertEqual(imported.read_text(encoding='utf-8'), 'reference')
            task_id = service.add_task(project_id, '발표 순서 정리')
            self.assertEqual(service.tasks(project_id)[0]['state'], 'open')
            title, body, ids = service.journal_template(project_id)
            self.assertIn('발표 순서 정리', body)
            journal_id = service.save_journal(project_id, work_day(), title, body, ids)
            service.set_task_done(task_id, True)
            self.assertEqual(service.tasks(project_id)[0]['state'], 'done')
            self.assertEqual(service.journals(project_id)[0]['id'], journal_id)
            dialog = ProjectManagementDialog(lib, selected_project=project_id)
            self.assertEqual(dialog.project_id, project_id)
            self.assertEqual(dialog.tasks.count(), 1)
            self.assertEqual(dialog.journal_list.count(), 1)
            dialog.close()
            lib.db.close()


if __name__ == '__main__':
    unittest.main()
