# SPDX-License-Identifier: GPL-3.0-only
"""Physical PARA placement uses synthetic files, never personal folders."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from oi_status_pc.core import Library
from oi_status_pc.managed_workspace import ManagedWorkspace


def interrupted_apply(root, point):
    lib = Library(root / 'library')
    manager = ManagedWorkspace(lib)
    if point == 'after_copy':
        def crash_before_db(row):
            os._exit(73)
        manager._complete = crash_before_db
    elif point == 'after_source_remove':
        original = Path.unlink

        def crash_after_delete(path, *args, **kwargs):
            original(path, *args, **kwargs)
            if path == root / 'incoming' / '0.md':
                os._exit(73)
        Path.unlink = crash_after_delete
    manager.apply()


class ManagedWorkspaceTests(unittest.TestCase):
    def setup(self, root, count=1):
        source = root / 'incoming'
        source.mkdir()
        for index in range(count):
            (source / f'{index}.md').write_text(f'fake {index}', encoding='utf-8')
        lib = Library(root / 'library')
        lib.add_source(source, consent=True)
        self.assertEqual(lib.capture('initial')[0], f'{count}개 파일 반영')
        pid = lib.project('OI/Status', 'prototype work')
        for row in lib.db.execute('SELECT record_id FROM pc_snapshot'):
            lib.link(row['record_id'], pid, 'same work')
        return lib, source, pid

    def test_reviewed_move_keeps_identity_and_history_then_reverts(self):
        with tempfile.TemporaryDirectory(prefix='oi_para_move_') as tmp:
            root = Path(tmp)
            lib, source, pid = self.setup(root)
            manager = ManagedWorkspace(lib)
            try:
                candidate = manager.candidates()[0]
                self.assertEqual(candidate['para_id'], pid)
                old_file_id = lib.db.execute('SELECT file_item_id FROM file_location WHERE location=?',
                                             (candidate['path'],)).fetchone()[0]
                old_version = lib.source(candidate['record_id'])
                decision = [(candidate['path'], pid, 'move')]
                transfer_id = manager.plan(root / 'workspace', decision)[0]
                self.assertTrue(Path(candidate['path']).exists())  # Review alone changes no files.
                self.assertEqual(manager.apply([transfer_id]), (1, []))
                target = root / 'workspace' / 'Project' / 'OI' / 'Status' / '0.md'
                self.assertTrue(target.is_file())
                self.assertFalse((source / '0.md').exists())
                self.assertEqual(lib.db.execute('SELECT file_item_id FROM file_location WHERE location=? AND active=1',
                                                (str(target),)).fetchone()[0], old_file_id)
                self.assertEqual(lib.version_bytes(old_version), b'fake 0')
                self.assertEqual(lib.source(candidate['record_id'])['current_path'], str(target))
                self.assertEqual(lib.db.execute('SELECT state FROM para_link WHERE record_id=? AND para_space_id=?',
                                                (candidate['record_id'], pid)).fetchone()[0], 'confirmed')
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertEqual(manager.candidates(), [])
                manager.revert(transfer_id)
                self.assertTrue((source / '0.md').is_file())
                self.assertFalse(target.exists())
                self.assertEqual(lib.db.execute('SELECT state FROM para_link WHERE record_id=? AND para_space_id=?',
                                                (candidate['record_id'], pid)).fetchone()[0], 'proposed')
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
            finally:
                lib.db.close()

    def test_copy_keeps_original_and_creates_independent_file(self):
        with tempfile.TemporaryDirectory(prefix='oi_para_copy_') as tmp:
            root = Path(tmp)
            lib, source, pid = self.setup(root)
            manager = ManagedWorkspace(lib)
            try:
                candidate = manager.candidates()[0]
                transfer_id = manager.plan(root / 'workspace',
                                           [(candidate['path'], pid, 'copy')])[0]
                self.assertEqual(manager.apply([transfer_id]), (1, []))
                target = root / 'workspace' / 'Project' / 'OI' / 'Status' / '0.md'
                self.assertTrue((source / '0.md').exists())
                self.assertEqual(target.read_bytes(), (source / '0.md').read_bytes())
                self.assertEqual(lib.source(candidate['record_id'])['current_path'], str(target))
                origin = lib.db.execute('SELECT * FROM pc_managed_copy_origin').fetchone()
                self.assertNotEqual(origin['target_file_item_id'], origin['source_file_item_id'])
                target.write_text('edited work', encoding='utf-8')
                self.assertEqual(lib.capture('manual')[0], '1개 파일 반영')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM file_item').fetchone()[0], 2)
                with self.assertRaises(ValueError):
                    manager.revert(transfer_id)
            finally:
                lib.db.close()

    def test_unmodified_copy_can_be_reverted(self):
        with tempfile.TemporaryDirectory(prefix='oi_para_copy_undo_') as tmp:
            root = Path(tmp)
            lib, source, pid = self.setup(root)
            manager = ManagedWorkspace(lib)
            try:
                candidate = manager.candidates()[0]
                transfer_id = manager.plan(root / 'workspace',
                                           [(candidate['path'], pid, 'copy')])[0]
                self.assertEqual(manager.apply([transfer_id]), (1, []))
                manager.revert(transfer_id)
                self.assertTrue((source / '0.md').is_file())
                self.assertFalse((root / 'workspace' / 'Project' / 'OI' / 'Status' / '0.md').exists())
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
            finally:
                lib.db.close()

    def test_workspace_inside_an_existing_permitted_folder(self):
        with tempfile.TemporaryDirectory(prefix='oi_para_nested_') as tmp:
            root = Path(tmp)
            lib, source, pid = self.setup(root)
            manager = ManagedWorkspace(lib)
            try:
                candidate = manager.candidates()[0]
                ids = manager.plan(source / 'workspace',
                                   [(candidate['path'], pid, 'move')])
                self.assertEqual(manager.apply(ids), (1, []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM source_root').fetchone()[0], 1)
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 1)
            finally:
                lib.db.close()

    def test_crash_during_move_resumes_without_duplicate_record(self):
        for point in ('after_copy', 'after_source_remove'):
            with self.subTest(point=point), tempfile.TemporaryDirectory(prefix='oi_para_recovery_') as tmp:
                root = Path(tmp)
                lib, source, pid = self.setup(root)
                manager = ManagedWorkspace(lib)
                candidate = manager.candidates()[0]
                transfer_id = manager.plan(root / 'workspace',
                                           [(candidate['path'], pid, 'move')])[0]
                lib.db.close()
                worker = subprocess.run([sys.executable, str(Path(__file__).resolve()), '--child', str(root), point],
                                        capture_output=True, text=True,
                                        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                self.assertEqual(worker.returncode, 73, worker.stderr)
                lib = Library(root / 'library')
                try:
                    self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                    self.assertEqual(lib.db.execute('SELECT state FROM pc_managed_transfer WHERE id=?',
                                                    (transfer_id,)).fetchone()[0], 'completed')
                    self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 1)
                    self.assertFalse((source / '0.md').exists())
                    self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
                finally:
                    lib.db.close()

    def test_conflict_and_changed_file_leave_source_untouched(self):
        with tempfile.TemporaryDirectory(prefix='oi_para_conflict_') as tmp:
            root = Path(tmp)
            lib, source, pid = self.setup(root)
            manager = ManagedWorkspace(lib)
            try:
                candidate = manager.candidates()[0]
                transfer_id = manager.plan(root / 'workspace',
                                           [(candidate['path'], pid, 'move')])[0]
                target = root / 'workspace' / 'Project' / 'OI' / 'Status' / '0.md'
                target.parent.mkdir(parents=True)
                target.write_text('another file', encoding='utf-8')
                completed, errors = manager.apply([transfer_id])
                self.assertEqual(completed, 0)
                self.assertTrue(errors)
                self.assertTrue((source / '0.md').is_file())
                self.assertEqual(target.read_text(encoding='utf-8'), 'another file')
            finally:
                lib.db.close()


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] == '--child':
        interrupted_apply(Path(sys.argv[2]), sys.argv[3])
    else:
        unittest.main()
