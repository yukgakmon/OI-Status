# SPDX-License-Identifier: GPL-3.0-only
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from oi_status_pc.core import Library
from oi_status_pc.project_workspace import ProjectWorkspace
from oi_status_pc.manual_work import create_requested, document_request, import_reference, save_scrap, validate_url, role_folder


class ManualWorkTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.root=Path(self.tmp.name)
        self.lib=Library(self.root/'library')
        with self.lib.db:self.lib.db.execute("INSERT INTO pc_setting VALUES ('managed_workspace_root',?)",(str(self.root/'workspace'),))
        self.ws=ProjectWorkspace(self.lib); self.pid=self.ws.create('발표','발표를 준비','assignment',['참고자료','작업물','제출물'])
        self.pm=self.ws.pm

    def tearDown(self):self.lib.db.close();self.tmp.cleanup()

    def test_starter_and_natural_language_work_files(self):
        from openpyxl import load_workbook
        from pptx import Presentation
        root=self.pm.project_folder(self.pid)
        self.assertTrue((root/'작업'/'작업물').is_dir())
        self.assertTrue((root/'공유·제출'/'제출물').is_dir())
        self.assertIsNotNone(Presentation(root/'작업'/'발표 초안.pptx'))
        first=create_requested(self.pm,self.pid,'엑셀 파일 생성해줘')
        second=create_requested(self.pm,self.pid,'엑셀 파일 생성해줘')
        self.assertEqual(root/'작업',first.parent);self.assertNotEqual(first,second)
        book=load_workbook(first); self.assertEqual(['Sheet'],book.sheetnames); book.close()
        self.assertEqual(('시장조사','.xlsx'),document_request('시장조사 엑셀 파일 생성해줘'))
        with self.assertRaises(ValueError):document_request('파일 만들어줘')

    def test_reference_copy_deduplicates_and_preserves_source_and_origin(self):
        source=self.root/'강의자료.pdf';source.write_bytes(b'actual content')
        path=import_reference(self.pm,self.pid,source,'강의자료')
        self.assertEqual(self.pm.project_folder(self.pid)/'참고자료'/'강의자료',path.parent)
        self.assertEqual(b'actual content',source.read_bytes())
        self.assertEqual(path,import_reference(self.pm,self.pid,source,'강의자료'))
        self.assertEqual(path,import_reference(self.pm,self.pid,source,'문서'))
        self.assertEqual(1,self.lib.db.execute('SELECT COUNT(*) FROM pc_project_import').fetchone()[0])
        source.write_bytes(b'new content');next_path=import_reference(self.pm,self.pid,source,'강의자료')
        self.assertNotEqual(path,next_path);self.assertEqual(b'actual content',path.read_bytes())
        self.assertEqual(b'new content',next_path.read_bytes())
        with self.assertRaises(ValueError):import_reference(self.pm,self.pid,source,'../outside')

    def test_scrap_is_durable_and_deduplicated(self):
        path=save_scrap(self.pm,self.pid,'https://example.com/video','Reference video')
        self.assertEqual(path,save_scrap(self.pm,self.pid,'https://example.com/video','Changed title'))
        self.assertIn('URL: https://example.com/video',path.read_text(encoding='utf-8'))
        self.assertIn('스크랩 시각:',path.read_text(encoding='utf-8'))
        for url in ('file:///C:/secret','chrome://settings','https://user:password@example.com','not a url'):
            with self.assertRaises(ValueError):validate_url(url)

    def test_existing_project_is_not_migrated(self):
        pid=self.pm.create_project('예전 프로젝트','이어가기')
        old=self.pm.project_folder(pid)/'예전 파일.txt';old.write_text('original')
        file=create_requested(self.pm,pid,'텍스트 파일 만들어줘')
        self.assertTrue(old.exists());self.assertEqual('original',old.read_text());self.assertTrue(file.is_file())
