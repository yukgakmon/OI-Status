# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from oi_status_pc.core import Library
from oi_status_pc.para_structure import ParaStructure
from oi_status_pc.para_browser import ParaBrowser
from oi_status_pc.project_management import ProjectManagement


class ParaStructureTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='oi_para_structure_')
        self.root = Path(self.tmp.name)
        self.lib = Library(self.root/'library')
        self.service = ParaStructure(self.lib)
        self.browser = ParaBrowser(self.lib.db)
        self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)", (str(self.root/'workspace'),))
        self.lib.db.commit()

    def tearDown(self):
        self.lib.db.close()
        self.tmp.cleanup()

    def test_project_hierarchy_and_stable_paths(self):
        management = ProjectManagement(self.lib)
        parent = management.create_project('OI','브랜드 작업')
        child = management.create_project('Status','PC 앱',parent_id=parent)
        other = management.create_project('개인','독립 활동')
        other_child = management.create_project('Status','별개의 결과',parent_id=other)
        self.assertEqual(management.project_folder(child).parent, management.project_folder(parent))
        self.assertEqual(management.project_folder(other_child).parent, management.project_folder(other))
        with self.assertRaises(ValueError): self.service.connect(child,parent,'project_child')
        with self.assertRaises(ValueError): self.service.connect(other,child,'project_child')
        self.assertEqual(set(self.service.descendants(parent)), {parent,child})
        self.assertEqual({r['id'] for r in self.browser.spaces('Project',100)}, {parent,other})
        self.assertEqual([r['id'] for r in self.browser.hierarchy_children(parent,100)], [child])
        original = management.project_folder(child)
        with self.assertRaises((PermissionError,ValueError)):
            management.rename_entry(parent, original, 'moved')
        with self.assertRaises(PermissionError):
            management.create_note(parent, original, 'should-not-create')
        self.assertTrue(management.create_note(child, original, 'allowed').exists())
        self.service.disconnect(parent,child,'project_child')
        self.service.connect(other,child,'project_child')
        self.assertEqual(management.project_folder(child),original) # no implicit source move

    def test_resource_dag_and_provenance(self):
        d=self.lib.project('데이터베이스','분야','Recource')
        p=self.lib.project('프로그래밍','분야','Recource')
        sqlite=self.lib.project('SQLite','주제','Recource')
        project=self.lib.project('DB 과제','목표')
        self.service.connect(d,sqlite,'resource_parent')
        self.service.connect(p,sqlite,'resource_parent')
        self.service.connect(project,sqlite,'resource_reference')
        self.service.connect(project,sqlite,'resource_reference')
        self.assertEqual({r['id'] for r in self.service.parents(sqlite,'resource_parent')},{p,d})
        self.assertEqual([r['id'] for r in self.browser.hierarchy_children(d,100)],[sqlite])
        self.assertEqual([r['id'] for r in self.browser.hierarchy_children(p,100)],[sqlite])
        self.assertEqual(len(self.browser.structure_edges()),3)
        self.assertEqual(len(self.browser.spaces('Recource',100)),2)
        with self.assertRaises(ValueError): self.service.connect(sqlite,d,'resource_parent')
        with self.assertRaises(ValueError): self.service.connect(d,project,'resource_reference')
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM pc_para_structure_event WHERE action='edge_added'").fetchone()[0],3)

    def test_archive_resume_same_identity_and_file_version(self):
        src=self.root/'source'; src.mkdir(); f=src/'outline.md'; f.write_text('before',encoding='utf-8')
        self.lib.add_source(src,consent=True); _,errors=self.lib.capture('manual'); self.assertFalse(errors)
        record=self.lib.db.execute('SELECT id FROM record').fetchone()[0]
        project=self.lib.project('발표','결과물')
        resource=self.lib.project('발표 방법','지식','Recource')
        self.service.connect(project,resource,'resource_reference')
        self.lib.link(record,project,'source')
        before=self.lib.version_bytes(self.lib.source(record))
        self.service.set_status(project,'completed')
        self.assertEqual(self.browser.kind(project),'Archive')
        self.assertIn(project,[r['id'] for r in self.browser.spaces('Archive',100)])
        self.assertEqual(self.lib.db.execute('SELECT kind FROM para_space WHERE id=?',(project,)).fetchone()[0],'Project')
        self.service.set_status(project,'active')
        self.assertEqual(self.browser.kind(project),'Project')
        self.assertEqual(self.lib.version_bytes(self.lib.source(record)),before)
        self.assertEqual(self.lib.db.execute('SELECT count(*) FROM para_link WHERE para_space_id=?',(project,)).fetchone()[0],1)
        self.assertEqual(len(self.browser.structure_edges()),1)
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM pc_para_structure_event WHERE action='status_changed'").fetchone()[0],2)
        self.assertFalse(self.lib.db.execute('PRAGMA foreign_key_check').fetchall())

    def test_no_fake_activity_and_pause_resume(self):
        project=self.lib.project('known','goal')
        unknown=self.lib.project('unknown','goal')
        self.lib.db.execute('UPDATE pc_project_lifecycle SET changed_at=NULL WHERE project_id=?',(unknown,))
        self.lib.db.commit()  # legacy project without a trustworthy date
        current=datetime.now(timezone.utc)
        self.service.note_user_activity(project,(current-timedelta(days=40)).isoformat())
        # Advance simulated date only; new project creation itself has a grace window.
        self.assertEqual(self.service.pause_inactive(at=current+timedelta(days=31)),[project])
        self.assertEqual(self.service.lifecycle(unknown)['status'],'active')
        self.assertIsNone(self.service.lifecycle(unknown)['last_user_activity_at'])
        self.service.note_user_activity(project,(current+timedelta(seconds=2)).isoformat())
        self.assertEqual(self.service.lifecycle(project)['status'],'active')
        self.service.set_status(project,'abandoned')
        self.service.note_user_activity(project,(current+timedelta(seconds=4)).isoformat())
        self.assertEqual(self.service.lifecycle(project)['status'],'abandoned')

    def test_graph_draws_shared_resource_and_tree_reaches_child(self):
        from PySide6.QtWidgets import QApplication
        from oi_status_pc.para_graph import ParaGraph
        app=QApplication.instance() or QApplication([])
        project=self.lib.project('상위','goal')
        child=self.lib.project('하위','goal')
        left=self.lib.project('데이터베이스','topic','Recource')
        right=self.lib.project('프로그래밍','topic','Recource')
        wiki=self.lib.project('SQLite','topic','Recource')
        self.service.connect(project,child,'project_child')
        self.service.connect(left,wiki,'resource_parent')
        self.service.connect(right,wiki,'resource_parent')
        self.service.connect(child,wiki,'resource_reference')
        graph=ParaGraph(self.lib,None); graph.reload()
        try:
            self.assertIn(('space',wiki),graph.nodes)
            for a,b in ((project,child),(left,wiki),(right,wiki),(child,wiki)):
                self.assertIn(('space',b),graph.neighbors[('space',a)])
            graph.open_scope(('space',child)); graph.show_tree()
            self.assertEqual(graph.tree_key(graph.tree.currentItem()),('space',child))
            self.assertEqual(graph.tree_key(graph.tree.currentItem().parent()),('space',project))
        finally: graph.close()

    def test_v9_migration_keeps_legacy_links_and_unknown_status(self):
        home=self.root/'legacy'; home.mkdir()
        db=sqlite3.connect(home/'library.sqlite3')
        schema=Path(__file__).resolve().parents[1]/'schema'
        for script in sorted(schema.glob('000*.sql')): db.executescript(script.read_text(encoding='utf-8'))
        db.execute("INSERT INTO para_space(id,kind,name,grouping_criterion,state,created_by) VALUES ('proj','Project','old','goal','proposed','ai')")
        db.execute("INSERT INTO para_space(id,kind,name,grouping_criterion,state,created_by) VALUES ('closed','Project','old closed','goal','closed','user')")
        db.execute("INSERT INTO record(id,title,body,state,created_by,created_at,updated_at) VALUES ('record','old','text','confirmed','user','before','before')")
        db.execute("INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) VALUES ('link','record','proj','old','confirmed','user')")
        db.commit(); db.close()
        legacy=Library(home)
        try:
            self.assertEqual(legacy.db.execute('PRAGMA user_version').fetchone()[0],18)
            self.assertEqual(legacy.db.execute("SELECT body FROM record WHERE id='record'").fetchone()[0],'text')
            self.assertEqual(legacy.db.execute("SELECT record_id,para_space_id FROM para_link WHERE id='link'").fetchone()[:],('record','proj'))
            for key in ('proj','closed'):
                lifecycle=ParaStructure(legacy).lifecycle(key)
                self.assertEqual(lifecycle['status'],'unknown')
                self.assertIsNone(lifecycle['last_user_activity_at'])
            self.assertEqual(ParaBrowser(legacy.db).kind('closed'),'Archive')
            self.assertFalse(legacy.db.execute('PRAGMA foreign_key_check').fetchall())
        finally: legacy.db.close()

if __name__=='__main__': unittest.main()