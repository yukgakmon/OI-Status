import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication

from oi_status_pc.core import Library
from oi_status_pc.para_graph import ParaGraph


class ParaGraphRenameTest(unittest.TestCase):
    def test_rename_keeps_project_links_and_scopes_shared_record_topic(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / 'vault')
            try:
                first = lib.project('OI Status', '앱 개발')
                second = lib.project('OI 글쓰기', '글 작성')
                lib.db.execute("INSERT INTO record(id,title,body,created_by,created_at,updated_at) VALUES ('r','기록','', 'user','2026-11-08','2026-11-08')")
                for project_id in (first, second):
                    lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,state,created_by) VALUES (?,?,?,'confirmed','user')",(project_id,'r',project_id))
                lib.db.execute("INSERT INTO pc_topic(record_id,name) VALUES ('r','자료찾기')")
                lib.db.executemany('INSERT INTO pc_project_topic(project_id,name) VALUES (?,?)',[(first,'자료찾기'),(second,'자료찾기')])
                lib.db.commit()

                graph = ParaGraph(lib, None)
                graph.reload()
                graph.select(('topic', first, '자료찾기'))
                with patch('oi_status_pc.para_graph.QInputDialog.getText', return_value=('검색 경험', True)):
                    graph.rename_topic()

                self.assertIn(('topic', first, '검색 경험'), graph.nodes)
                self.assertNotIn(('topic', first, '자료찾기'), graph.nodes)
                self.assertIn(('topic', second, '자료찾기'), graph.nodes)
                self.assertEqual(lib.db.execute('SELECT name FROM pc_topic WHERE record_id=\'r\'').fetchone()[0], '자료찾기')
                self.assertEqual(lib.db.execute('SELECT name FROM pc_project_record_topic WHERE project_id=? AND record_id=\'r\'',(first,)).fetchone()[0], '검색 경험')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM para_link WHERE record_id=\'r\'').fetchone()[0], 2)

                folder = lib.project_folder(first)
                folder.mkdir(parents=True)
                graph.select(('space', first))
                with patch('oi_status_pc.para_graph.QInputDialog.getText', return_value=('OI Status 새 이름', True)):
                    graph.rename_project()
                self.assertEqual(lib.db.execute('SELECT name FROM para_space WHERE id=?',(first,)).fetchone()[0], 'OI Status 새 이름')
                self.assertEqual(lib.project_folder(first), folder)
                self.assertIn(('topic', first, '검색 경험'), graph.nodes)
                graph.close()
                reopened = ParaGraph(lib, None)
                reopened.reload()
                self.assertIn(('topic', first, '검색 경험'), reopened.nodes)
                self.assertIn(('topic', second, '자료찾기'), reopened.nodes)
                reopened.close()
            finally:
                lib.db.close()


if __name__ == '__main__':
    unittest.main()
