# SPDX-License-Identifier: GPL-3.0-only
"""A collection-only notebook run must not trigger saved automatic AI consent."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from oi_status_pc.__main__ import Window
from oi_status_pc.core import Library


class CaptureOnlyModeTests(unittest.TestCase):
    def test_idle_does_not_schedule_collection_or_review(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_idle_') as temp:
            home = Path(temp) / 'library'
            lib = Library(home)
            with lib.db:
                lib.db.execute("INSERT INTO pc_setting VALUES ('first_use_stage','review')")
                lib.db.execute("INSERT INTO pc_setting VALUES ('codex_auto_consent','yes')")
            lib.db.close()

            with (patch.object(Window,'startup') as startup,
                  patch.object(Window,'resume_pending') as resume,
                  patch.object(Window,'show_first_use') as review):
                window = Window(home, idle=True)
                try:
                    QTest.qWait(150)
                    startup.assert_not_called()
                    resume.assert_not_called()
                    review.assert_not_called()
                    self.assertEqual(window.lib.db.execute(
                        "SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()[0],
                        'yes')
                finally:
                    window.close()

    def test_full_startup_collection_does_not_call_ai(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory(prefix='oi_capture_only_') as temp:
            base = Path(temp)
            source = base / 'source'
            source.mkdir()
            (source / 'note.md').write_text('synthetic record', encoding='utf-8')
            home = base / 'library'
            lib = Library(home)
            lib.add_source(source, consent=True)
            with lib.db:
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('first_capture','yes')")
                lib.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('codex_auto_consent','yes')")
            lib.db.close()

            window = Window(home, login_capture=True, capture_only=True)
            timer = QTimer()
            completed = [False]

            def inspect():
                count = window.lib.db.execute('SELECT COUNT(*) FROM pc_snapshot').fetchone()[0]
                if count == 1 and window.worker and not window.worker.isRunning():
                    completed[0] = True
                    app.quit()

            timer.timeout.connect(inspect)
            timer.start(50)
            with patch('oi_status_pc.__main__.process_pending',
                       side_effect=AssertionError('AI must not run')) as ai:
                QTimer.singleShot(10000, app.quit)
                app.exec()
                self.assertFalse(ai.called)
            timer.stop()
            self.assertTrue(completed[0], 'synthetic collection did not finish')
            self.assertEqual(window.lib.db.execute(
                "SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()[0],
                'yes', 'capture-only must not change saved consent')
            if getattr(window, 'first_use_dialog', None):
                window.first_use_dialog.close()
            window.close()


if __name__ == '__main__':
    unittest.main()
