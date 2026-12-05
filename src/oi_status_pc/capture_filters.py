# SPDX-License-Identifier: GPL-3.0-only
"""Files that are desktop launchers or generated program data, not work records."""

from pathlib import Path


SKIPPED_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv', '.cache'}
SKIPPED_SUFFIXES = {'.exe', '.msi', '.msix', '.tmp', '.part', '.crdownload',
                    '.lnk', '.url', '.dll', '.pdb', '.pyc'}
SKIPPED_NAMES = {'desktop.ini', 'thumbs.db'}


def skip_file(path):
    path = Path(path)
    return (path.is_symlink() or path.name.startswith('~$') or
            path.name.casefold() in SKIPPED_NAMES or
            path.suffix.casefold() in SKIPPED_SUFFIXES)


def skip_dir(path, excluded):
    path = Path(path)
    return (path.name in SKIPPED_DIRS or path.name.startswith(('.oi-share-stage-','.oi-share-backup-','.oi-share-export-')) or path.is_symlink() or
            any(path.resolve().is_relative_to(folder) for folder in excluded))
