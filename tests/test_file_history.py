# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from oi_status_pc.core import Library
from oi_status_pc.project_workspace import ProjectWorkspace
from oi_status_pc.file_history import FileHistory,recover_checkouts
from oi_status_pc.continuation_view import FileHistoryDialog
from PySide6.QtWidgets import QApplication

class FileHistoryTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.lib=Library(self.root/'Library')
        with self.lib.db:self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.ws=ProjectWorkspace(self.lib);self.pid=self.ws.create('발표','발표 준비','free');self.file=self.ws.pm.project_folder(self.pid)/'작업'/'발표.txt';self.other=self.file.with_name('다른자료.txt');self.other.write_text('other')
        self.history=FileHistory(self.lib);self.app=QApplication.instance() or QApplication([])
    def tearDown(self):self.lib.db.close();self.tmp.cleanup()
    def capture(self,text):
        self.file.write_text(text,encoding='utf-8');_,errors=self.lib.capture('manual');self.assertFalse(errors,errors)
        return self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(self.file),)).fetchone()[0]
    def test_checkout_keeps_old_branch_and_next_capture_forks(self):
        r1=self.capture('first');r2=self.capture('second');r3=self.capture('third')
        self.assertEqual(['v1','v2','v3'],[x['label'] for x in self.history.nodes(self.file)])
        self.history.checkout(self.file,r2);self.assertEqual('second',self.file.read_text());self.assertEqual('other',self.other.read_text());result,errors=self.lib.capture('manual');self.assertFalse(errors);self.assertIn('0개',result)
        self.assertEqual(r2,next(x for x in self.history.nodes(self.file) if x['current'])['record_id'])
        r4=self.capture('new direction');nodes=self.history.nodes(self.file);self.assertEqual(['v1','v2','v3','v3-1'],[n['label'] for n in nodes]);self.assertEqual(r2,next(n for n in nodes if n['record_id']==r4)['parent_record_id']);self.assertEqual(r2,next(n for n in nodes if n['record_id']==r3)['parent_record_id'])
        self.history.checkout(self.file,r3);self.assertEqual('third',self.file.read_text());self.assertEqual(4,len(self.history.nodes(self.file)));self.assertEqual(2,len(list(self.file.parent.iterdir())))
        folder,files=self.history.copies(self.file,[r2,r3,r4]);self.assertEqual(['second','third','new direction'],[p.read_text() for p in files]);self.assertTrue(folder.is_relative_to(self.lib.home));self.assertEqual(2,len(list(self.file.parent.iterdir())));self.history.cleanup_comparison(folder);self.assertFalse(folder.exists())
        dialog=FileHistoryDialog(self.lib,self.file);self.assertEqual(2,dialog.tree.topLevelItemCount());dialog.deleteLater()
    def test_real_pptx_can_be_compared_and_restored_without_numbered_copy(self):
        from pptx import Presentation
        target=self.file.with_suffix('.pptx')
        def make(count):
            deck=Presentation()
            for _ in range(count):deck.slides.add_slide(deck.slide_layouts[6])
            deck.save(target);_,errors=self.lib.capture('manual');self.assertFalse(errors)
            return self.lib.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',(str(target),)).fetchone()[0]
        r1=make(1);r2=make(2);self.history.nodes(target)
        folder,copies=self.history.copies(target,[r1,r2]);self.assertEqual([1,2],[len(Presentation(p).slides) for p in copies]);self.history.cleanup_comparison(folder)
        self.history.checkout(target,r1);self.assertEqual(1,len(Presentation(target).slides));self.assertEqual([target],list(target.parent.glob('*.pptx')))
        r3=make(3);self.assertEqual(['v1','v2','v2-1'],[n['label'] for n in self.history.nodes(target)]);self.assertEqual(r3,next(n for n in self.history.nodes(target) if n['current'])['record_id'])
    def test_unrecorded_edit_blocks_checkout_and_explicit_export(self):
        r1=self.capture('one');r2=self.capture('two');self.history.nodes(self.file);self.file.write_text('unrecorded')
        with self.assertRaises(ValueError):self.history.checkout(self.file,r1)
        self.assertEqual('unrecorded',self.file.read_text());self.assertEqual(r2,next(n for n in self.history.nodes(self.file) if n['current'])['record_id'])
        dest=self.root/'previous.txt';self.history.export(self.file,r1,dest);self.assertEqual('one',dest.read_text())
        with self.assertRaises(FileExistsError):self.history.export(self.file,r2,dest)
        self.assertEqual('one',dest.read_text())
    def test_checkout_recovery_and_same_content_branch(self):
        r1=self.capture('one');r2=self.capture('two');self.history.nodes(self.file);fid=self.history.ensure(self.file);old=self.lib.source(r2);new=self.lib.source(r1)
        with self.lib.db:self.lib.db.execute('INSERT INTO pc_file_checkout_pending VALUES (?,?,?,?,?,?)',(fid,str(self.file),r2,r1,old['sha'],new['sha']))
        self.file.write_text('one');recover_checkouts(self.lib);self.assertEqual(r1,next(n for n in self.history.nodes(self.file) if n['current'])['record_id'])
        r3=self.capture('two');nodes=self.history.nodes(self.file);self.assertEqual(['v1','v2','v2-1'],[n['label'] for n in nodes]);self.assertEqual(r3,next(n for n in nodes if n['current'])['record_id'])
