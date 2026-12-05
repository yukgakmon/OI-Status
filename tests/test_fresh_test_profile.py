# SPDX-License-Identifier: GPL-3.0-only
"""A fresh first-use test must not alter the saved personal Library."""

import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QSettings, QStandardPaths
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from oi_status_pc.navigation import default_storage_paths, setup_library, storage_paths


class FixedClock:
    @staticmethod
    def now():
        return datetime(2026, 11, 10, 12, 0, 0)


class FreshTestProfileTest(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])

    def test_default_locations_share_workspace_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            documents = Path(tmp) / 'Documents'
            library, para = default_storage_paths(documents)
            self.assertEqual(library, documents / 'workspace' / 'Library')
            self.assertEqual(para, documents / 'workspace' / 'PARA')

    def test_overlapping_storage_choices_get_separate_children(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            library, workspace = storage_paths(base, base)
            self.assertEqual(library.parent, workspace.parent)
            self.assertNotEqual(library, workspace)
            self.assertTrue(library.is_relative_to(base))
            self.assertTrue(workspace.is_relative_to(base))

            nested = base / 'workspace'
            library, workspace = storage_paths(base, nested)
            self.assertEqual(workspace, nested)
            self.assertTrue(library.is_relative_to(base))
            self.assertFalse(library.is_relative_to(workspace))

            library, workspace = storage_paths(base / 'Library', base)
            self.assertEqual(library, base / 'Library')
            self.assertTrue(workspace.is_relative_to(base))
            self.assertFalse(workspace.is_relative_to(library))

    def test_new_profile_keeps_saved_library_and_starts_empty(self):
        saved = QSettings('OI', 'OI Status').value('library')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with patch.object(Path, 'home', return_value=root), patch.object(
                    QStandardPaths, 'writableLocation', return_value=str(root / 'unused')), patch.object(
                    QDialog, 'exec', return_value=1), patch(
                    'oi_status_pc.navigation.datetime', FixedClock):
                home = Path(setup_library(fresh_test=True))
            self.assertEqual(home, root / 'OI Status Test' / '20261110_120000_000000' / 'workspace' / 'Library')
            self.assertTrue((home / 'originals' / '.git').is_dir())
            self.assertTrue((home.parent / 'PARA').is_dir())
            with closing(sqlite3.connect(home / 'library.sqlite3')) as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM source_root').fetchone()[0], 0)
                self.assertEqual(db.execute(
                    "SELECT value FROM pc_setting WHERE key='first_capture'").fetchone()[0], 'yes')
                self.assertEqual(db.execute(
                    "SELECT value FROM pc_setting WHERE key='codex_auto_consent'").fetchone()[0], 'no')
                self.assertEqual(db.execute(
                    "SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()[0],
                    str(home.parent / 'PARA'))
        self.assertEqual(QSettings('OI', 'OI Status').value('library'), saved)

    def test_existing_data_folder_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / 'OI Status Test' / '20261110_120000_000000' / 'workspace' / 'Library'
            home.mkdir(parents=True)
            (home / 'existing.txt').write_text('keep', encoding='utf-8')
            with patch.object(Path, 'home', return_value=root), patch.object(
                    QStandardPaths, 'writableLocation', return_value=str(root / 'unused')), patch.object(
                    QDialog, 'exec', side_effect=[1, 0]), patch.object(
                    QMessageBox, 'warning') as warning, patch(
                    'oi_status_pc.navigation.datetime', FixedClock):
                result = setup_library(fresh_test=True)
            self.assertIsNone(result)
            self.assertTrue(warning.called)
            self.assertEqual((home / 'existing.txt').read_text(encoding='utf-8'), 'keep')
            self.assertFalse((home / 'library.sqlite3').exists())


if __name__ == '__main__':
    unittest.main()
