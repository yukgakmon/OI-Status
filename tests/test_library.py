# SPDX-License-Identifier: GPL-3.0-only
import tempfile
import unittest
from pathlib import Path
from oi_status_pc.core import Library

class LibraryTests(unittest.TestCase):
    def test_consent_capture_search_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            base=Path(tmp);source=base/'source';source.mkdir()
            lib=Library(base/'vault')
            try:
                with self.assertRaises(PermissionError):lib.add_source(source)
                with self.assertRaisesRegex(ValueError, 'Library'):
                    lib.add_source(lib.home, True)
                lib.add_source(source,True)
                with self.assertRaises(ValueError):lib.add_source(source,True)
                self.assertEqual(lib.capture()[0],'0개 파일 반영')
                file=source/'toeic.md';file.write_text('시제 오답',encoding='utf-8')
                (source/'setup.exe').write_bytes(b'not executable')
                self.assertEqual(lib.capture()[0],'1개 파일 반영')
                self.assertEqual(lib.capture()[0],'0개 파일 반영')
                initial=lib.search()[0]['id']
                self.assertTrue(lib.source(initial)['file_baseline'])
                file.write_text('시제 오답과 풀이 추가',encoding='utf-8')
                self.assertEqual(lib.capture('manual')[0],'1개 파일 반영')
                self.assertEqual(lib.capture()[0],'0개 파일 반영')
                records=lib.search('toeic');self.assertEqual(len(records),2)
                self.assertFalse(lib.source(records[0]['id'])['file_baseline'])
                self.assertTrue(lib.source(initial)['file_baseline'])
                rid=records[0]['id'];pid=lib.project('토익 공부','오답을 복습하기')
                lib.link(rid,pid,'공부 기록')
                self.assertEqual(len(lib.search('토익 공부')),1)
                target=base/'context.md';lib.export([rid],'영상 만들기',target)
                self.assertIn('근거 커밋:',target.read_text(encoding='utf-8'))
                with self.assertRaises(FileExistsError):lib.export([rid],'다시',target)
                self.assertEqual(lib.db.execute('PRAGMA foreign_key_check').fetchall(),[])
            finally:lib.db.close()

if __name__=='__main__':unittest.main()
