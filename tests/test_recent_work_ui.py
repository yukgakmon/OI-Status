# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication,QPushButton,QLabel
from oi_status_pc.core import Library,uid,now
from oi_status_pc.__main__ import Window

class RecentWorkUITest(unittest.TestCase):
    def test_progressive_navigation_and_older_question(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'input';source.mkdir()
            file=source/'draft.md';file.write_text('first',encoding='utf-8')
            lib=Library(root/'vault');lib.add_source(source,consent=True);lib.capture()
            old=lib.db.execute('SELECT id FROM record').fetchone()[0]
            lib.db.execute('INSERT INTO context_question(id,record_id,question,created_at) VALUES (?,?,?,?)',(uid(),old,'이전 작업의 이유는?',now()));lib.db.commit()
            file.write_text('second',encoding='utf-8');lib.capture();lib.db.close()
            with patch.object(Window,'startup'),patch.object(Window,'resume_pending'):
                w=Window(root/'vault');w.show();app.processEvents();w.show_all_recent();app.processEvents()
                try:
                    self.assertTrue(w.overview.isVisible());self.assertFalse(w.timeline_panel.isVisible())
                    self.assertNotIn(old,w.capture_period())
                    self.assertTrue(any(x.text()=='이전 작업의 이유는?' for x in w.overview.findChildren(QLabel)))
                    next(x for x in w.overview.findChildren(QPushButton) if '작업 흐름 보기' in x.text()).click();app.processEvents()
                    self.assertFalse(w.overview.isVisible());self.assertTrue(w.timeline_panel.isVisible())
                    w.open_journal_records(list(w.journal_bodies)[:1]);app.processEvents()
                    self.assertTrue(w.detail_dialog.isVisible())
                    w.detail_dialog.close();self.assertTrue(w.timeline_panel.isVisible())
                    next(x for x in w.timeline_panel.findChildren(QPushButton) if x.text()=='‹ 최근 작업').click()
                    self.assertTrue(w.overview.isVisible());self.assertFalse(w.timeline_panel.isVisible())
                    w.open_questions([old]);app.processEvents()
                    self.assertEqual(w.question_label.text(),'이전 작업의 이유는?')
                    self.assertTrue(w.answer_row.isVisible());self.assertEqual(w.selected(),[old])
                    w.detail_dialog.close();w.show_journal();w.journal.edit.setPlainText('my note')
                    self.assertEqual(w.lib.db.execute('SELECT value FROM pc_setting WHERE key=?',(w.note_key,)).fetchone()[0],'my note')
                    self.assertEqual(w.lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0],2)
                finally:
                    w.close();w.lib.db.close();w.deleteLater();app.processEvents()
