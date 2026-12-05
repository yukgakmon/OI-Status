# SPDX-License-Identifier: GPL-3.0-only
"""First launch reaches a usable PARA folder without touching personal files."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from oi_status_pc.__main__ import Window
from oi_status_pc.core import Library
from oi_status_pc.managed_workspace import ManagedWorkspace


class FirstUseFlowTest(unittest.TestCase):
    def test_first_collection_has_visible_resume_action(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_first_resume_button_') as tmp:
            home = Path(tmp) / 'library'
            lib = Library(home)
            with lib.db:
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_capture','yes')")
            lib.db.close()
            window = Window(home)
            try:
                self.assertFalse(window.first_use_resume.isHidden())
                self.assertEqual(window.first_use_resume.text(), '첫 자료 수집 계속하기')
            finally:
                window.close()

    def test_new_project_uses_same_managed_workspace(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_first_new_') as tmp:
            root = Path(tmp)
            lib = Library(root / 'library')
            with lib.db:
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('managed_workspace_root',?)",
                               (str(root / 'workspace'),))
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_use_stage','review')")
            lib.db.close()
            window = Window(root / 'library')
            with patch('oi_status_pc.__main__.QInputDialog.getItem',
                       return_value=('새 Project 시작', True)), patch(
                           'oi_status_pc.__main__.QInputDialog.getText',
                           side_effect=[('OI/새 작업', True), ('작은 결과물', True)]), patch(
                           'oi_status_pc.__main__.QDesktopServices.openUrl', return_value=True):
                window.start_managed_project()
            self.assertTrue((root / 'workspace' / 'Project' / 'OI' / '새 작업').is_dir())
            self.assertEqual(window.lib.db.execute(
                "SELECT grouping_criterion FROM para_space WHERE name='OI/새 작업'").fetchone()[0],
                '작은 결과물')
            window.close()

    def test_capture_review_place_and_continue_existing_project(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_first_use_') as tmp:
            root = Path(tmp)
            source = root / 'incoming'
            source.mkdir()
            (source / 'plan.md').write_text('Synthetic plan, not a completed task.', encoding='utf-8')
            home = root / 'library'
            lib = Library(home)
            lib.add_source(source, consent=True)
            with lib.db:
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_capture','yes')")
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_auto_consent','no')")
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('managed_workspace_root',?)",
                               (str(root / 'workspace'),))
            lib.db.close()

            window = Window(home)
            reached_review = [False]
            timer = QTimer()
            def check_review():
                stage = window.lib.db.execute(
                    "SELECT value FROM pc_setting WHERE key='first_use_stage'").fetchone()
                dialog = getattr(window, 'first_use_dialog', None)
                if stage and stage[0] == 'review' and dialog and dialog.isVisible():
                    reached_review[0] = True
                    app.quit()
            timer.timeout.connect(check_review)
            timer.start(50)
            QTimer.singleShot(10000, app.quit)
            app.exec()
            timer.stop()
            self.assertTrue(reached_review[0], '첫 수집 후 검토 화면에 도달하지 못함')
            window.first_use_dialog.close()

            record_id = window.lib.db.execute('SELECT record_id FROM pc_snapshot').fetchone()[0]
            project_id = window.lib.project('OI/Status', '실제로 남길 결과물')
            window.lib.link(record_id, project_id, '합성 시험의 연결')
            manager = ManagedWorkspace(window.lib)
            candidate = manager.candidates()[0]
            transfer_ids = manager.plan(root / 'workspace', [(candidate['path'], project_id, 'move')])
            self.assertTrue((source / 'plan.md').exists(), '검토만으로 원본이 움직임')
            self.assertEqual(manager.apply(transfer_ids), (1, []))

            with patch('oi_status_pc.__main__.QInputDialog.getItem',
                       return_value=('OI/Status', True)), patch(
                           'oi_status_pc.__main__.QDesktopServices.openUrl', return_value=True):
                window.start_managed_project()
            target = root / 'workspace' / 'Project' / 'OI' / 'Status' / 'plan.md'
            self.assertTrue(target.is_file())
            self.assertFalse((source / 'plan.md').exists())
            self.assertEqual(window.lib.db.execute(
                "SELECT value FROM pc_setting WHERE key='first_use_stage'").fetchone()[0],
                'complete')
            window.close()


if __name__ == '__main__':
    unittest.main()
