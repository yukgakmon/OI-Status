# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from PySide6.QtWidgets import QApplication
from oi_status_pc.core import Library
from oi_status_pc.retrieval_view import RetrievalPanel

class RetrievalUITest(unittest.TestCase):
    def test_rooms_keep_separate_histories_and_restore_after_reopen(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            lib=Library(Path(tmp)/'vault')
            try:
                view=RetrievalPanel(lib)
                first=view.sid
                view.state['turns']=[{'role':'user','text':'토익 자료 찾아줘'}]
                view.persist();view.new();second=view.sid
                self.assertNotEqual(first,second)
                self.assertEqual(view.state,{'turns':[],'basket':[]})
                self.assertEqual(view.input.text(),'')
                view.state['turns']=[{'role':'user','text':'개발 자료 찾아줘'}];view.persist()
                view.select_session(first)
                self.assertEqual([t['text'] for t in view.state['turns']],['토익 자료 찾아줘'])
                view.close()
                reopened=RetrievalPanel(lib);reopened.select_session(second)
                self.assertEqual([t['text'] for t in reopened.state['turns']],['개발 자료 찾아줘'])
                self.assertEqual(reopened.sessions.count(),2)
                reopened.close()
            finally:lib.db.close()

    def test_selection_restore_and_export_captured_version(self):
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);source=root/'source';source.mkdir()
            file=source/'record.md';file.write_text('# 근거\n첫 기록',encoding='utf-8')
            lib=Library(root/'vault')
            try:
                lib.add_source(source,consent=True);lib.capture()
                rid=lib.db.execute('SELECT id FROM record').fetchone()[0];stored=lib.source(rid)
                view=RetrievalPanel(lib)
                view.state['turns']=[{'role':'user','text':'기록 찾아줘'},{'role':'assistant','text':'근거 확인','result':{'results':[{'record_id':rid,'commit':stored['commit'],'group':'기록 경험','reason':'원본 제목 확인'}]}}]
                view.persist();view.show_state()
                item=view.tree.topLevelItem(0).child(0);item.setSelected(True)
                self.assertTrue(view.nodes[rid].isSelected())
                view.scene.clearSelection();view.nodes[rid].setSelected(True)
                self.assertEqual(view.selected(),[rid])
                view.state['basket']=[rid];view.persist();sid=view.sid
                view.new();view.select_session(sid);view.load()
                self.assertEqual(view.state['basket'],[rid])
                file.write_text('수집 이후 변경',encoding='utf-8')
                out=root/'out';out.mkdir()
                with patch('oi_status_pc.retrieval_view.QFileDialog.getExistingDirectory',return_value=str(out)),patch('oi_status_pc.retrieval_view.QDesktopServices.openUrl'):
                    view.export()
                exports=list(out.rglob('record.md'))
                self.assertEqual(len(exports),1)
                self.assertEqual(exports[0].read_bytes(),lib.version_bytes(stored))
                view.close()
            finally:lib.db.close()
