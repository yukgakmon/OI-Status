# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import json
import tempfile
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QDialog, QListWidget

from oi_status_pc.core import Library
from oi_status_pc.para_graph import GRAPH_FILES, PAGE_SIZE, ParaGraph
from oi_status_pc.para_layout import distance, setting_key


class ParaGraphRenameTest(unittest.TestCase):
    def test_record_review_changes_only_selected_link_and_can_hold_it(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / 'vault')
            try:
                first = lib.project('OI Status', '앱 개발')
                shared = lib.project('OI 글쓰기', '글 작성')
                target = lib.project('OI 발표', '발표 준비')
                lib.db.execute("INSERT INTO record(id,title,body,created_by,created_at,updated_at) "
                               "VALUES ('r','기록','', 'user','2026-11-10','2026-11-10')")
                lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,state,created_by) "
                               "VALUES ('old','r',?,'proposed','ai')", (first,))
                lib.db.execute("INSERT INTO para_link(id,record_id,para_space_id,state,created_by) "
                               "VALUES ('shared','r',?,'confirmed','user')", (shared,))
                lib.db.commit()
                graph = ParaGraph(lib, None)
                graph.reload()
                graph.change_record_link('r', 'old', target)
                active = lib.db.execute("SELECT para_space_id,state FROM para_link WHERE record_id='r' "
                                        "AND state IN ('proposed','confirmed')").fetchall()
                self.assertEqual({row['para_space_id'] for row in active}, {shared, target})
                self.assertEqual(lib.db.execute("SELECT state FROM para_link WHERE id='old'").fetchone()[0],
                                 'rejected')
                target_link = lib.db.execute("SELECT id FROM para_link WHERE record_id='r' "
                                             "AND para_space_id=?", (target,)).fetchone()[0]
                graph.hold_record_link('r', target_link)
                self.assertEqual([row[0] for row in lib.db.execute(
                    "SELECT para_space_id FROM para_link WHERE record_id='r' AND state='confirmed'")],
                    [shared])
                graph.close()
            finally:
                lib.db.close()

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
                old_point=graph.positions_store.cells['topic',first,'자료찾기']
                graph.select(('topic', first, '자료찾기'))
                with patch('oi_status_pc.para_graph.QInputDialog.getText', return_value=('검색 경험', True)):
                    graph.rename_topic()

                self.assertIn(('topic', first, '검색 경험'), graph.nodes)
                self.assertNotIn(('topic', first, '자료찾기'), graph.nodes)
                self.assertNotIn(('topic', second, '자료찾기'), graph.nodes)
                self.assertEqual(graph.positions_store.cells['topic',first,'검색 경험'],old_point)
                self.assertIsNone(lib.db.execute("SELECT 1 FROM pc_setting WHERE key=?",
                                                (setting_key(('topic',first,'자료찾기')),)).fetchone())
                self.assertEqual(lib.db.execute('SELECT name FROM pc_topic WHERE record_id=\'r\'').fetchone()[0], '자료찾기')
                self.assertEqual(lib.db.execute('SELECT name FROM pc_project_record_topic WHERE project_id=? AND record_id=\'r\'',(first,)).fetchone()[0], '검색 경험')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM para_link WHERE record_id=\'r\'').fetchone()[0], 2)
                graph.select(('space', second))
                self.assertIn(('topic', second, '자료찾기'), graph.nodes)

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
                reopened.select(('space', first))
                self.assertIn(('topic', first, '검색 경험'), reopened.nodes)
                reopened.select(('space', second))
                self.assertIn(('topic', second, '자료찾기'), reopened.nodes)
                reopened.close()
            finally:
                lib.db.close()

    def test_large_library_loads_only_open_scope_and_tree_keeps_build_files(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as cleanup:
            lib = Library(Path(tmp) / 'vault')
            cleanup.callback(lib.db.close)
            project = lib.project('게임', '배포')
            unity_settings = 'root/Game/ProjectSettings/ProjectVersion.txt'
            rows = [
                ('settings', unity_settings),
                ('solution', 'root/Game/Game.sln'),
                ('object', 'root/Game/build/game.obj'),
                ('deliverable', 'root/Game/build/game.zip'),
            ]
            rows.extend((f'cache-{i}', f'root/Game/Library/cache-{i}.bin') for i in range(24995))
            rows.append(('notes', 'root/Game/개발 일지.md'))
            with lib.db:
                lib.db.execute("INSERT INTO pc_snapshot VALUES (?,?,?,?,?)",
                               (unity_settings, 'root', '', 'settings', unity_settings))
                lib.db.execute("INSERT INTO pc_snapshot VALUES (?,?,?,?,?)",
                               (rows[1][1], 'root', '', 'solution', rows[1][1]))
                lib.db.executemany("""INSERT INTO record(id,title,body,created_by,created_at,updated_at)
                    VALUES (?,?,'','user','2026-11-23','2026-11-23')""",
                    ((rid,Path(path).name if rid.startswith('cache-') else '00 '+Path(path).name)
                     for rid,path in rows))
                lib.db.executemany("""INSERT INTO para_link(id,record_id,para_space_id,state,created_by)
                    VALUES (?,?,?,'confirmed','user')""", ((rid,rid,project) for rid,_ in rows))
                lib.db.executemany("INSERT INTO pc_setting VALUES (?,?)",
                    (('source:'+rid,json.dumps({'repo_path':path})) for rid,path in rows))
                lib.db.executemany("INSERT INTO pc_topic(record_id,name) VALUES (?,'개발')",
                    ((rid,) for rid,_ in rows))
            graph = ParaGraph(lib, None)
            started = time.perf_counter()
            graph.reload()
            overview_elapsed = time.perf_counter() - started
            self.assertIn(('space',project),graph.nodes)
            self.assertFalse(any(key[0]=='record' for key in graph.nodes))
            topic=('topic',project,'개발')
            self.assertIn(topic,graph.nodes)
            self.assertEqual(graph.catalog.topics[project]['개발'],3)
            self.assertEqual(graph.tree.topLevelItem(0).childCount(),0)
            self.assertEqual(graph.layout().count(),2)
            self.assertIs(graph.stack.currentWidget(),graph.view)

            graph.view.resetTransform()
            graph.view.scale(2.5,2.5)
            graph.zoom_graph(graph.nodes[topic].pos())
            self.assertIn(('record','deliverable'),graph.nodes)
            self.assertNotIn(('record','object'),graph.nodes)
            self.assertLessEqual(len(graph.zoom_nodes),GRAPH_FILES)
            graph.view.resetTransform()
            graph.view.scale(.6,.6)
            graph.zoom_graph(graph.nodes[topic].pos())
            self.assertFalse(graph.zoom_nodes)
            graph.activate_node(('space',project))
            graph.activate_node(('topic',project,'개발'))
            self.assertLessEqual(len(graph.nodes),1+GRAPH_FILES)
            self.assertIn(('record','deliverable'),graph.nodes)
            self.assertIn(('record','notes'),graph.nodes)
            self.assertNotIn(('record','object'),graph.nodes)
            self.assertNotIn(('record','settings'),graph.nodes)
            self.assertFalse(any(key[0]=='record' and key[1].startswith('cache-') for key in graph.nodes))

            graph.show_tree()
            self.assertTrue(graph.tree_button.isChecked())
            self.assertIs(graph.stack.currentWidget(),graph.tree)
            branch=graph.tree.currentItem()
            self.assertEqual(graph.tree_key(branch),('topic',project,'개발'))
            self.assertEqual(branch.childCount(),PAGE_SIZE+1)
            first_page={graph.tree_key(branch.child(i)):branch.child(i) for i in range(PAGE_SIZE)}
            self.assertEqual(first_page['record','object'].text(2),'Game/build')
            self.assertIn(('record','settings'),first_page)
            with patch.object(graph,'preview_record') as preview:
                graph.activate_tree_item(first_page['record','object'],0)
                preview.assert_called_once_with(('record','object'))
            more=branch.child(PAGE_SIZE)
            graph.activate_tree_item(more,0)
            self.assertEqual(branch.childCount(),PAGE_SIZE*2+1)
            graph.show_graph()
            self.assertTrue(graph.graph_button.isChecked())
            self.assertEqual(graph.scope,('topic',project,'개발'))
            graph.go_up()
            self.assertEqual(graph.scope,('space',project))
            graph.close()
            print(f'25,000-record graph overview: {overview_elapsed:.3f}s')

    def test_shared_records_position_projects_once_and_reveal_at_zoom(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as cleanup:
            lib = Library(Path(tmp) / 'vault')
            cleanup.callback(lib.db.close)
            status = lib.project('OI Status', '앱 개발')
            landing = lib.project('LandingPage', '웹사이트')
            study = lib.project('영어', '학습')

            def link_record(rid,title,*projects):
                with lib.db:
                    lib.db.execute("""INSERT INTO record(id,title,body,created_by,created_at,updated_at)
                        VALUES (?,?,'','user','2026-11-23','2026-11-23')""",(rid,title))
                    lib.db.executemany("""INSERT INTO para_link(id,record_id,para_space_id,state,created_by)
                        VALUES (?,?,?,'confirmed','user')""",((rid+pid,rid,pid) for pid in projects))

            link_record('brand','브랜딩 문서',status,landing)
            link_record('ui','앱 UI',status)
            link_record('copy','출시 안내문',status)
            with lib.db:
                lib.db.executemany('INSERT INTO pc_topic VALUES (?,?)',
                                   (('ui','OI Status UI'),('copy','출시 준비')))
                lib.db.execute("""INSERT INTO record_relation VALUES
                    ('ui-copy','ui','copy','reference','같은 출시 준비','confirmed')""")
            graph=ParaGraph(lib,None)
            graph.reload()
            before={key:node.pos() for key,node in graph.nodes.items() if key[0]=='space'}
            anchors=graph.positions_store.cells
            self.assertEqual(distance(anchors['space',status],anchors['space',landing]),1)
            bridge=('shared',*sorted((status,landing)))
            self.assertEqual(graph.nodes[bridge].pos(),
                             (before['space',status]+before['space',landing])/2)
            topic_bridge=('shared',status,'OI Status UI','출시 준비')
            self.assertEqual(set(graph.shared[topic_bridge]),{'ui','copy'})
            graph.view.resetTransform()
            graph.view.scale(2.5,2.5)
            graph.zoom_graph(graph.nodes[bridge].pos())
            self.assertIn(('record','brand'),graph.nodes)
            def open_evidence(dialog):
                files=dialog.findChild(QListWidget)
                self.assertEqual(files.count(),1)
                self.assertEqual(files.item(0).text(),'브랜딩 문서')
                files.itemActivated.emit(files.item(0))
            with patch.object(QDialog,'exec',new=open_evidence), patch.object(
                    graph,'preview_record') as preview:
                graph.activate_node(bridge)
                preview.assert_called_once_with(('record','brand'))
            graph.close()

            tutorials=lib.project('사용 안내', '사용자 교육')
            link_record('intro','공통 소개 자료',status,tutorials)
            link_record('study','발표용 영어 자료',landing,study)
            reopened=ParaGraph(lib,None)
            reopened.reload()
            for key,position in before.items():
                self.assertEqual(reopened.nodes[key].pos(),position)
            self.assertEqual(reopened.catalog.counts[status],4)
            self.assertIn(('shared',*sorted((landing,study))),reopened.nodes)
            new_anchors=reopened.positions_store.cells
            self.assertEqual(distance(new_anchors['space',status],new_anchors['space',tutorials]),1)
            reopened.close()

if __name__ == '__main__':
    unittest.main()
