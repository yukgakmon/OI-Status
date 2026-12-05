# SPDX-License-Identifier: GPL-3.0-only
"""Process-crash regression for the product Library capture path."""

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from oi_status_pc.core import Library


def crash_worker(root, point):
    lib = Library(root / 'library')
    if point == 'after_stage':
        from oi_status_pc.capture_recovery import CaptureRecovery

        original = CaptureRecovery.stage

        def interrupted(self, *args):
            result = original(self, *args)
            os._exit(73)

        CaptureRecovery.stage = interrupted
    elif point == 'after_git_add':
        original = lib.git

        def interrupted(*args):
            result = original(*args)
            if args and args[0] == 'add':
                os._exit(73)
            return result

        lib.git = interrupted
    elif point == 'after_git_commit':
        original = lib.git

        def interrupted(*args):
            result = original(*args)
            if args and args[0] == 'commit':
                os._exit(73)
            return result

        lib.git = interrupted
    elif point == 'after_db_commit':
        from oi_status_pc.capture_recovery import CaptureRecovery

        original = CaptureRecovery._finalize

        def interrupted(self, *args):
            original(self, *args)
            os._exit(73)

        CaptureRecovery._finalize = interrupted
    else:
        raise ValueError(point)
    lib.capture('startup')


class CaptureRecoveryTests(unittest.TestCase):
    def test_existing_version_three_library_keeps_its_rows(self):
        with tempfile.TemporaryDirectory(prefix='oi_capture_migration_') as tmp:
            home = Path(tmp) / 'library'
            home.mkdir()
            schema = Path(__file__).resolve().parents[1] / 'schema'
            db = sqlite3.connect(home / 'library.sqlite3')
            for name in ('0001_local_library.sql', '0002_git_capture.sql',
                         '0003_manual_capture_and_collection.sql'):
                db.executescript((schema / name).read_text(encoding='utf-8'))
            db.execute("INSERT INTO vault(id,created_at,display_name) VALUES ('old-vault','before','기존 기록')")
            db.execute("INSERT INTO device(id,vault_id,kind,display_name) VALUES ('old-device','old-vault','pc','이 PC')")
            db.commit()
            db.close()
            lib = Library(home)
            try:
                self.assertEqual(lib.db.execute('PRAGMA user_version').fetchone()[0], 18)
                self.assertEqual(lib.db.execute("SELECT display_name FROM vault WHERE id='old-vault'").fetchone()[0], '기존 기록')
                self.assertTrue(lib.db.execute(
                    "SELECT name FROM sqlite_master WHERE name='pc_capture_batch'").fetchone())
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
            finally:
                lib.db.close()

    def test_first_capture_resumes_after_first_file_was_staged(self):
        with tempfile.TemporaryDirectory(prefix='oi_capture_first_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / 'a.md').write_bytes(b'first file\n')
            (source / 'b.md').write_bytes(b'second file\n')
            lib = Library(root / 'library')
            lib.add_source(source, consent=True)
            lib.db.close()
            process = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), '--child', str(root), 'after_stage'],
                capture_output=True, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(process.returncode, 73, process.stderr)
            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 2)
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM file_item').fetchone()[0], 2)
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM pc_capture_batch WHERE state<>\'completed\'').fetchone()[0], 0)
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
            finally:
                lib.db.close()

    def test_multi_file_commit_recovers_before_a_later_edit(self):
        with tempfile.TemporaryDirectory(prefix='oi_capture_multi_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            first = source / 'a.md'
            second = source / 'b.md'
            first.write_bytes(b'a first\n')
            second.write_bytes(b'b first\n')
            lib = Library(root / 'library')
            lib.add_source(source, consent=True)
            self.assertEqual(lib.capture('initial')[0], '2개 파일 반영')
            lib.db.close()
            first.write_bytes(b'a second\n')
            second.write_bytes(b'b second\n')
            process = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), '--child', str(root), 'after_git_commit'],
                capture_output=True, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(process.returncode, 73, process.stderr)
            first.write_bytes(b'a third\n')
            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.capture('startup'), ('3개 파일 반영', []))
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 5)
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM file_item').fetchone()[0], 2)
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM git_capture').fetchone()[0], 3)
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
                sources = [json.loads(row[0]) for row in lib.db.execute(
                    "SELECT value FROM pc_setting WHERE key LIKE 'source:%'")]
                for data in (b'a first\n', b'a second\n', b'a third\n', b'b first\n', b'b second\n'):
                    matching = [entry for entry in sources if entry['sha'] == hashlib.sha256(data).hexdigest()]
                    self.assertEqual(len(matching), 1)
                    self.assertEqual(lib.version_bytes(matching[0]), data)
            finally:
                lib.db.close()

    def test_recover_interrupted_version_before_capturing_next_edit(self):
        for point in ('after_stage', 'after_git_add', 'after_git_commit', 'after_db_commit'):
            with self.subTest(point=point), tempfile.TemporaryDirectory(prefix='oi_capture_recovery_') as tmp:
                root = Path(tmp)
                source = root / 'source'
                source.mkdir()
                file = source / 'file.md'
                versions = [b'first version\n', b'second version\n', b'third version\n']
                file.write_bytes(versions[0])
                lib = Library(root / 'library')
                lib.add_source(source, consent=True)
                self.assertEqual(lib.capture('initial')[0], '1개 파일 반영')
                lib.db.close()

                file.write_bytes(versions[1])
                process = subprocess.run(
                    [sys.executable, str(Path(__file__).resolve()), '--child', str(root), point],
                    capture_output=True, text=True,
                    creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(process.returncode, 73, process.stderr)
                file.write_bytes(versions[2])

                lib = Library(root / 'library')
                try:
                    started = time.perf_counter()
                    result, errors = lib.capture('startup')
                    recovery_seconds = time.perf_counter() - started
                    expected_count = 1 if point == 'after_db_commit' else 2
                    self.assertEqual((result, errors), (f'{expected_count}개 파일 반영', []))
                    self.assertLess(recovery_seconds, 20)
                    self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                    self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
                    self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM file_item').fetchone()[0], 1)
                    self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM git_capture').fetchone()[0], 3)
                    self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM pc_capture_batch WHERE state<>\'completed\'').fetchone()[0], 0)
                    self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
                    saved = [json.loads(row[0]) for row in lib.db.execute(
                        "SELECT value FROM pc_setting WHERE key LIKE 'source:%'")]
                    for data in versions:
                        digest = hashlib.sha256(data).hexdigest()
                        matching = [entry for entry in saved if entry['sha'] == digest]
                        self.assertEqual(len(matching), 1)
                        self.assertEqual(lib.version_bytes(matching[0]), data)
                    self.assertEqual(lib.git('rev-list', '--count', 'HEAD'), '3')
                    stage = root / 'library' / '.capture-stage'
                    self.assertFalse(any(stage.rglob('*.bin')))
                finally:
                    lib.db.close()


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--child':
        crash_worker(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
