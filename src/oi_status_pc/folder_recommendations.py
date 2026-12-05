# SPDX-License-Identifier: GPL-3.0-only
"""Suggest active child folders without reading file contents."""

import os
import time
from collections import defaultdict
from pathlib import Path


IGNORED_DIRS = {'.git', 'node_modules', '__pycache__', '.venv', 'venv',
                'AppData', '$RECYCLE.BIN', 'System Volume Information'}
IGNORED_SUFFIXES = {'.exe', '.msi', '.tmp', '.part', '.crdownload', '.log',
                    '.cache', '.pyc'}


def recommend_folders(parent, *, recent_days=30, max_files=3000, max_seconds=3):
    """Rank immediate child folders by recently modified, usable files.

    A single scan cannot establish a change history. The result is only an
    activity hint until subsequent captures confirm actual changes.
    """
    parent = Path(parent).resolve()
    if not parent.is_dir():
        raise ValueError('살펴볼 폴더에 접근할 수 없습니다.')
    deadline = time.monotonic() + max_seconds
    cutoff = time.time() - recent_days * 86400
    counts = defaultdict(lambda: [0, set()])
    inspected = 0
    limited = False
    for directory, dirs, files in os.walk(parent, followlinks=False):
        dirs[:] = [name for name in dirs if name not in IGNORED_DIRS
                   and not (Path(directory) / name).is_symlink()]
        for name in files:
            if inspected >= max_files or time.monotonic() >= deadline:
                limited = True
                break
            inspected += 1
            path = Path(directory) / name
            if path.is_symlink() or name.startswith('~$') or path.suffix.lower() in IGNORED_SUFFIXES:
                continue
            try:
                stat = path.stat()
            except OSError:
                continue
            if not stat.st_size or stat.st_mtime < cutoff:
                continue
            relative = path.relative_to(parent)
            if len(relative.parts) < 2:
                continue
            child = parent / relative.parts[0]
            counts[child][0] += 1
            counts[child][1].add(int(stat.st_mtime // 86400))
        if limited:
            break
    ranked = sorted(((folder, count, len(days)) for folder, (count, days) in counts.items()),
                    key=lambda row: (-row[1], -row[2], str(row[0]).lower()))
    return ranked[:8], inspected, limited
