# SPDX-License-Identifier: GPL-3.0-only
"""First collection checkpoints use synthetic folders only."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from oi_status_pc.core import Library


def exit_after_first_chunk(root):
    from oi_status_pc import initial_collection

    original = initial_collection._notify

    def interrupted(progress, **state):
        original(progress, **state)
        if state['phase'] == 'collecting' and state['completed_chunks'] == 1:
            os._exit(73)

    initial_collection._notify = interrupted
    lib = Library(root / 'library')
    lib.capture('startup')


class InitialCollectionTests(unittest.TestCase):
    def make_library(self, root):
        source = root / 'source'
        for folder in (source, source / 'study', source / 'work'):
            folder.mkdir(parents=True, exist_ok=True)
        for index, folder in enumerate((source, source / 'study', source / 'work')):
            for number in range(2):
                (folder / f'{index}-{number}.md').write_text(f'fake {index} {number}', encoding='utf-8')
        lib = Library(root / 'library')
        lib.add_source(source, consent=True)
        return lib

    def test_imported_gitignore_does_not_hide_selected_files(self):
        with tempfile.TemporaryDirectory(prefix='oi_gitignore_capture_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / '.gitignore').write_text('settings.json\n', encoding='utf-8')
            (source / 'settings.json').write_text('{"example": true}', encoding='utf-8')
            (source / 'note.md').write_text('work', encoding='utf-8')
            lib = Library(root / 'library')
            try:
                lib.add_source(source, consent=True)
                self.assertEqual(lib.capture('startup'), ('3개 파일 반영', []))
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
            finally:
                lib.db.close()

    def test_imported_gitattributes_preserves_crlf_bytes(self):
        with tempfile.TemporaryDirectory(prefix='oi_attributes_capture_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / '.gitattributes').write_text('*.txt text=auto\n', encoding='utf-8')
            original = b'first line\r\nsecond line\r\n'
            note = source / 'note.txt'
            note.write_bytes(original)
            lib = Library(root / 'library')
            try:
                lib.add_source(source, consent=True)
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                row = lib.db.execute(
                    'SELECT repo_path FROM pc_snapshot WHERE path=?', (str(note),)).fetchone()
                self.assertEqual(subprocess.run(
                    ['git', '-c', f'safe.directory={lib.repo.as_posix()}',
                     'show', 'HEAD:' + row['repo_path']], cwd=lib.repo,
                    capture_output=True, check=True).stdout, original)
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                if os.name == 'nt':
                    self.assertEqual(lib.git('config', '--local', '--get', 'core.longpaths'), 'true')
            finally:
                lib.db.close()

    def test_restart_repairs_commit_normalized_by_imported_attributes(self):
        with tempfile.TemporaryDirectory(prefix='oi_attributes_retry_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / '.gitattributes').write_text('*.txt text=auto\n', encoding='utf-8')
            original = b'first line\r\nsecond line\r\n'
            note = source / 'note.txt'
            note.write_bytes(original)
            lib = Library(root / 'library')
            lib.add_source(source, consent=True)
            attributes = lib.repo / '.git' / 'info' / 'attributes'
            attributes.unlink()
            try:
                with self.assertRaisesRegex(OSError, 'Git 버전과 수집 임시 사본이 다릅니다'):
                    lib.capture('startup')
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_capture_batch WHERE state<>'completed'").fetchone()[0], 1)
            finally:
                lib.db.close()

            lib = Library(root / 'library')
            try:
                self.assertTrue(attributes.exists())
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_capture_batch WHERE state<>'completed'").fetchone()[0], 0)
                row = lib.db.execute(
                    'SELECT repo_path FROM pc_snapshot WHERE path=?', (str(note),)).fetchone()
                self.assertEqual(subprocess.run(
                    ['git', '-c', f'safe.directory={lib.repo.as_posix()}',
                     'show', 'HEAD:' + row['repo_path']], cwd=lib.repo,
                    capture_output=True, check=True).stdout, original)
            finally:
                lib.db.close()

    def test_git_failure_keeps_staged_chunk_for_restart(self):
        with tempfile.TemporaryDirectory(prefix='oi_git_retry_') as tmp:
            root = Path(tmp)
            lib = self.make_library(root)
            original_git = lib.git
            failed = False

            def fail_first_add(*args):
                nonlocal failed
                if args and args[0] == 'add' and not failed:
                    failed = True
                    raise OSError('simulated Git add failure')
                return original_git(*args)

            try:
                with patch.object(lib, 'git', side_effect=fail_first_add):
                    with self.assertRaisesRegex(OSError, 'simulated Git add failure'):
                        lib.capture('startup')
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_chunk WHERE state='completed'").fetchone()[0], 0)
            finally:
                lib.db.close()

            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.capture('startup'), ('6개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 6)
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
            finally:
                lib.db.close()

    def test_restart_repairs_legacy_commit_missing_ignored_file(self):
        with tempfile.TemporaryDirectory(prefix='oi_gitignore_repair_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / '.gitignore').write_text('settings.json\n', encoding='utf-8')
            (source / 'settings.json').write_text('{"example": true}', encoding='utf-8')
            (source / 'note.md').write_text('work', encoding='utf-8')
            lib = Library(root / 'library')
            lib.add_source(source, consent=True)
            original_git = lib.git

            def legacy_add(*args):
                if args == ('add', '--all', '--force'):
                    return original_git('add', '--all')
                return original_git(*args)

            try:
                with patch.object(lib, 'git', side_effect=legacy_add):
                    with self.assertRaisesRegex(OSError, 'Git 버전에서 수집 파일을 찾을 수 없습니다'):
                        lib.capture('startup')
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_chunk WHERE state='completed'").fetchone()[0], 0)
            finally:
                lib.db.close()

            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.capture('startup'), ('3개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
            finally:
                lib.db.close()

    def test_planning_restarts_from_saved_folder_tree(self):
        with tempfile.TemporaryDirectory(prefix='oi_folder_plan_restart_') as tmp:
            root = Path(tmp)
            lib = self.make_library(root)

            def interrupt_after_root(state):
                if state['phase'] == 'planning' and state['scanned_folders'] == 1:
                    raise RuntimeError('simulated planning interruption')

            try:
                with self.assertRaisesRegex(RuntimeError, 'planning interruption'):
                    lib.capture('startup', interrupt_after_root)
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_folder WHERE state='planned'").fetchone()[0], 1)
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_folder WHERE state='pending'").fetchone()[0], 2)
            finally:
                lib.db.close()
            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.capture('startup'), ('6개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 6)
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_folder WHERE state='planned'").fetchone()[0], 3)
            finally:
                lib.db.close()

    def test_unreadable_folder_does_not_block_other_folders(self):
        from oi_status_pc import initial_collection
        with tempfile.TemporaryDirectory(prefix='oi_folder_scan_retry_') as tmp:
            root = Path(tmp)
            lib = self.make_library(root)
            original_scandir = initial_collection.os.scandir

            def fail_study(path):
                if Path(path).name == 'study':
                    raise PermissionError('simulated locked folder')
                return original_scandir(path)

            try:
                with patch.object(initial_collection.os, 'scandir', side_effect=fail_study):
                    result, errors = lib.capture('startup')
                self.assertEqual(result, '4개 파일 반영')
                self.assertTrue(any('simulated locked folder' in error for error in errors))
                self.assertEqual(lib.db.execute('SELECT state FROM pc_initial_collection').fetchone()[0], 'planned')
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 6)
            finally:
                lib.db.close()

    def test_documents_source_skips_its_library_but_tracks_workspace(self):
        with tempfile.TemporaryDirectory(prefix='oi_nested_library_') as tmp:
            documents = Path(tmp) / 'Documents'
            workspace = documents / 'workspace' / 'Project' / 'Example'
            workspace.mkdir(parents=True)
            (documents / 'note.md').write_text('first', encoding='utf-8')
            (workspace / 'plan.md').write_text('plan', encoding='utf-8')
            lib = Library(documents / 'OI Status' / 'Library')
            try:
                lib.add_source(documents, consent=True)
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                (documents / 'note.md').write_text('second', encoding='utf-8')
                self.assertEqual(lib.capture('manual'), ('1개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
                self.assertFalse(any(Path(row[0]).is_relative_to(lib.home) for row in
                    lib.db.execute('SELECT path FROM pc_snapshot')))
            finally:
                lib.db.close()

    def test_desktop_exclusions_skip_launchers_and_selected_program_folders(self):
        with tempfile.TemporaryDirectory(prefix='oi_desktop_exclusions_') as tmp:
            root = Path(tmp)
            desktop = root / 'Desktop'
            program = desktop / 'program files'
            notes = desktop / 'notes'
            program.mkdir(parents=True)
            notes.mkdir()
            (program / 'config.json').write_text('{}', encoding='utf-8')
            (program / 'readme.txt').write_text('installer readme', encoding='utf-8')
            (desktop / 'app.lnk').write_text('shortcut', encoding='utf-8')
            (desktop / 'desktop.ini').write_text('system', encoding='utf-8')
            (desktop / 'memo.txt').write_text('work memo', encoding='utf-8')
            (notes / 'plan.md').write_text('plan', encoding='utf-8')
            lib = Library(root / 'Library')
            try:
                lib.add_source(desktop, consent=True)
                lib.set_capture_exclusions([program])
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                (program / 'config.json').write_text('{"changed":true}', encoding='utf-8')
                (notes / 'plan.md').write_text('updated plan', encoding='utf-8')
                self.assertEqual(lib.capture('manual'), ('1개 파일 반영', []))
                paths = [row[0] for row in lib.db.execute('SELECT path FROM pc_snapshot')]
                self.assertTrue(all(not Path(path).is_relative_to(program) for path in paths))
            finally:
                lib.db.close()

    def test_exclusion_reduces_an_existing_unfinished_plan(self):
        from oi_status_pc.initial_collection import ensure_plan
        with tempfile.TemporaryDirectory(prefix='oi_exclusion_replan_') as tmp:
            root = Path(tmp)
            desktop = root / 'Desktop'
            program = desktop / 'large program'
            program.mkdir(parents=True)
            (program / 'data.txt').write_text('program data', encoding='utf-8')
            (desktop / 'memo.txt').write_text('memo', encoding='utf-8')
            lib = Library(root / 'Library')
            try:
                lib.add_source(desktop, consent=True)
                source = lib.db.execute('SELECT * FROM source_root').fetchone()
                self.assertEqual(ensure_plan(lib, source)['planned_files'], 2)
                lib.set_capture_exclusions([program])
                self.assertEqual(lib.capture('startup'), ('1개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT planned_files FROM pc_initial_collection').fetchone()[0], 1)
            finally:
                lib.db.close()

    def test_parent_and_child_sources_are_collected_once_each(self):
        with tempfile.TemporaryDirectory(prefix='oi_nested_sources_') as tmp:
            root = Path(tmp)
            parent = root / 'Documents'
            child = parent / 'study'
            child.mkdir(parents=True)
            (parent / 'overview.md').write_text('overview', encoding='utf-8')
            (child / 'notes.md').write_text('notes', encoding='utf-8')
            lib = Library(root / 'Library')
            try:
                lib.add_source(parent, consent=True)
                lib.add_source(child, consent=True)
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM source_root').fetchone()[0], 1)
                self.assertEqual(lib.capture('startup'), ('2개 파일 반영', []))
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                (child / 'notes.md').write_text('more notes', encoding='utf-8')
                self.assertEqual(lib.capture('manual'), ('1개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
            finally:
                lib.db.close()

    def test_adding_parent_after_child_keeps_each_file_once(self):
        with tempfile.TemporaryDirectory(prefix='oi_parent_after_child_') as tmp:
            root = Path(tmp)
            parent = root / 'Documents'
            child = parent / 'study'
            child.mkdir(parents=True)
            (child / 'notes.md').write_text('notes', encoding='utf-8')
            (parent / 'overview.md').write_text('overview', encoding='utf-8')
            lib = Library(root / 'Library')
            try:
                lib.add_source(child, consent=True)
                self.assertEqual(lib.capture('startup'), ('1개 파일 반영', []))
                lib.add_source(parent, consent=True)
                self.assertEqual(lib.capture('startup'), ('1개 파일 반영', []))
                self.assertEqual(lib.capture('startup'), ('0개 파일 반영', []))
                (child / 'notes.md').write_text('more notes', encoding='utf-8')
                self.assertEqual(lib.capture('manual'), ('1개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 3)
            finally:
                lib.db.close()

    def test_plan_progress_and_completed_baseline(self):
        with tempfile.TemporaryDirectory(prefix='oi_initial_plan_') as tmp:
            lib = self.make_library(Path(tmp))
            try:
                updates = []
                self.assertEqual(lib.capture('startup', updates.append), ('6개 파일 반영', []))
                self.assertEqual([row['planned_files'] for row in lib.db.execute(
                    'SELECT planned_files FROM pc_initial_chunk ORDER BY rowid')], [2, 2, 2])
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_chunk WHERE state='completed'").fetchone()[0], 3)
                self.assertEqual(lib.db.execute('SELECT state FROM pc_initial_collection').fetchone()[0], 'completed')
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
                planned = next(update for update in updates if update['phase'] == 'planned')
                self.assertEqual(planned['total_files'], 6)
                self.assertGreater(planned['estimated_library_bytes'], planned['planned_bytes'])
                self.assertEqual(updates[-1]['phase'], 'completed')
                self.assertFalse(lib.db.execute('PRAGMA foreign_key_check').fetchall())
            finally:
                lib.db.close()

    def test_completed_folder_is_skipped_after_process_exit(self):
        with tempfile.TemporaryDirectory(prefix='oi_initial_restart_') as tmp:
            root = Path(tmp)
            lib = self.make_library(root)
            lib.db.close()
            process = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), '--child', str(root)],
                capture_output=True, text=True,
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
            self.assertEqual(process.returncode, 73, process.stderr)
            lib = Library(root / 'library')
            try:
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_chunk WHERE state='completed'").fetchone()[0], 1)
                staged = []
                original = lib._stage_changed_file

                def observe(root_row, path, *args):
                    staged.append(path)
                    return original(root_row, path, *args)

                lib._stage_changed_file = observe
                self.assertEqual(lib.capture('startup'), ('4개 파일 반영', []))
                self.assertFalse(any(path.parent == root / 'source' for path in staged))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 6)
                self.assertEqual(lib.capture('startup')[0], '0개 파일 반영')
            finally:
                lib.db.close()

    def test_low_disk_space_pauses_and_resumes(self):
        with tempfile.TemporaryDirectory(prefix='oi_initial_space_') as tmp:
            lib = self.make_library(Path(tmp))
            try:
                from oi_status_pc import initial_collection

                actual = initial_collection._free_bytes
                calls = 0

                def partial(path):
                    nonlocal calls
                    calls += 1
                    return 0 if calls >= 3 else actual(path)

                with patch.object(initial_collection, '_free_bytes', partial):
                    result, errors = lib.capture('startup')
                self.assertEqual(result, '2개 파일 반영')
                self.assertTrue(any('여유 공간' in error for error in errors))
                self.assertEqual(lib.db.execute(
                    "SELECT COUNT(*) FROM pc_initial_chunk WHERE state='completed'").fetchone()[0], 1)
                self.assertEqual(lib.db.execute('SELECT state FROM pc_initial_collection').fetchone()[0], 'planned')
                self.assertEqual(lib.capture('startup'), ('4개 파일 반영', []))
                self.assertEqual(lib.db.execute('SELECT COUNT(*) FROM record').fetchone()[0], 6)
            finally:
                lib.db.close()

    def test_large_folder_has_more_than_one_checkpoint(self):
        with tempfile.TemporaryDirectory(prefix='oi_initial_many_') as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            for number in range(101):
                (source / f'{number:03}.txt').write_text('fake', encoding='utf-8')
            lib = Library(root / 'library')
            try:
                lib.add_source(source, consent=True)
                from oi_status_pc.initial_collection import ensure_plan

                source_row = lib.db.execute('SELECT * FROM source_root').fetchone()
                ensure_plan(lib, source_row)
                self.assertEqual([row[0] for row in lib.db.execute(
                    'SELECT planned_files FROM pc_initial_chunk ORDER BY rowid')], [100, 1])
            finally:
                lib.db.close()


if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--child':
        exit_after_first_chunk(Path(sys.argv[2]))
    else:
        unittest.main()
