# SPDX-License-Identifier: GPL-3.0-only
"""Folder-sized checkpoints for the first permitted local collection."""

import json
import os
import shutil
from pathlib import Path

from .core import now, uid
from .capture_filters import SKIPPED_DIRS, skip_dir, skip_file

MAX_FILES_PER_CHUNK = 100
MAX_BYTES_PER_CHUNK = 16 * 1024 * 1024


def _free_bytes(path):
    return shutil.disk_usage(path).free


def _notify(progress, **state):
    if progress:
        progress(state)


def _chunks_in_folder(directory, files):
    chunk, bytes_in_chunk = [], 0
    for name in sorted(files):
        path = Path(directory) / name
        if skip_file(path):
            continue
        try:
            size = path.stat().st_size
        except OSError:
            # Keep the name in the plan so collection can report and retry it.
            size = 0
        if chunk and (len(chunk) >= MAX_FILES_PER_CHUNK or
                      bytes_in_chunk + size > MAX_BYTES_PER_CHUNK):
            yield chunk, bytes_in_chunk
            chunk, bytes_in_chunk = [], 0
        chunk.append(name)
        bytes_in_chunk += size
    if chunk:
        yield chunk, bytes_in_chunk


def ensure_plan(library, root, progress=None):
    db = library.db
    base = Path(root['location'])
    existing = db.execute('SELECT * FROM pc_initial_collection WHERE root_id=?',
                          (root['id'],)).fetchone()
    if not existing:
        with db:
            db.execute('INSERT INTO pc_initial_collection VALUES (?,?,?,?,?,NULL)',
                       (root['id'], 'planned', 0, 0, now()))
            db.execute('INSERT INTO pc_initial_folder VALUES (?,?,?,NULL,NULL)',
                       (root['id'], '.', 'pending'))
    if existing and existing['state'] == 'completed':
        return existing

    excluded = library.excluded_capture_dirs(root)
    # Existing plans created before schema 8 have no folder rows. Their chunk
    # checkpoints remain valid; new plans persist the tree one folder at a time.
    folders = db.execute('SELECT 1 FROM pc_initial_folder WHERE root_id=? LIMIT 1',
                         (root['id'],)).fetchone()
    if folders:
        rows = [row['relative_dir'] for row in db.execute(
            "SELECT relative_dir FROM pc_initial_folder WHERE root_id=? AND state IN ('pending','failed') ORDER BY length(relative_dir),relative_dir",
            (root['id'],)).fetchall()]
        for relative in rows:
            current = db.execute('SELECT state FROM pc_initial_folder WHERE root_id=? AND relative_dir=?',
                                 (root['id'], relative)).fetchone()
            if not current or current['state'] == 'planned':
                continue
            directory = base if relative == '.' else base / relative
            if relative != '.' and skip_dir(directory, excluded):
                with db:
                    db.execute("UPDATE pc_initial_folder SET state='planned',error=NULL,scanned_at=? WHERE root_id=? AND relative_dir=?",
                               (now(), root['id'], relative))
                continue
            try:
                with os.scandir(directory) as entries:
                    children = list(entries)
                dirs = sorted(entry.name for entry in children if entry.is_dir(follow_symlinks=False)
                              and not skip_dir(Path(entry.path), excluded))
                files = [entry.name for entry in children if entry.is_file(follow_symlinks=False)]
            except OSError as exc:
                with db:
                    db.execute("UPDATE pc_initial_folder SET state='failed',error=? WHERE root_id=? AND relative_dir=?",
                               (str(exc), root['id'], relative))
                _notify(progress, phase='planning_problem', root=str(base),
                        relative_dir=relative, reason=str(exc))
                continue
            chunks = [(uid(), root['id'], relative, json.dumps(names, ensure_ascii=False),
                       len(names), byte_count, 'pending', None)
                      for names, byte_count in _chunks_in_folder(directory, files)]
            with db:
                db.execute("DELETE FROM pc_initial_chunk WHERE root_id=? AND relative_dir=? AND state='pending'",
                           (root['id'], relative))
                for name in dirs:
                    child = (Path(relative) / name).as_posix() if relative != '.' else name
                    added = db.execute('INSERT OR IGNORE INTO pc_initial_folder VALUES (?,?,?,NULL,NULL)',
                                       (root['id'], child, 'pending'))
                    if added.rowcount:
                        rows.append(child)
                db.executemany('INSERT INTO pc_initial_chunk VALUES (?,?,?,?,?,?,?,?)', chunks)
                db.execute("UPDATE pc_initial_folder SET state='planned',error=NULL,scanned_at=? WHERE root_id=? AND relative_dir=?",
                           (now(), root['id'], relative))
                totals = db.execute('SELECT COALESCE(SUM(planned_files),0),COALESCE(SUM(planned_bytes),0) '
                                    'FROM pc_initial_chunk WHERE root_id=?', (root['id'],)).fetchone()
                db.execute('UPDATE pc_initial_collection SET planned_files=?,planned_bytes=? WHERE root_id=?',
                           (*totals, root['id']))
            scanned = db.execute("SELECT COUNT(*) FROM pc_initial_folder WHERE root_id=? AND state='planned'",
                                 (root['id'],)).fetchone()[0]
            _notify(progress, phase='planning', root=str(base), done_files=0,
                    total_files=totals[0], scanned_folders=scanned)

    # A user may have excluded a folder or file since the plan was saved.
    with db:
        for chunk in db.execute('SELECT * FROM pc_initial_chunk WHERE root_id=? AND state=?',
                                (root['id'], 'pending')).fetchall():
            directory = base if chunk['relative_dir'] == '.' else base / chunk['relative_dir']
            if (any(part in SKIPPED_DIRS for part in Path(chunk['relative_dir']).parts) or
                    any(directory.resolve().is_relative_to(path) for path in excluded)):
                db.execute('DELETE FROM pc_initial_chunk WHERE id=?', (chunk['id'],))
                continue
            names = [name for name in json.loads(chunk['file_names_json'])
                     if not skip_file(directory / name)]
            if not names:
                db.execute('DELETE FROM pc_initial_chunk WHERE id=?', (chunk['id'],))
                continue
            bytes_count = 0
            for name in names:
                try:
                    bytes_count += (directory / name).stat().st_size
                except OSError:
                    pass
            db.execute('UPDATE pc_initial_chunk SET file_names_json=?,planned_files=?,planned_bytes=? WHERE id=?',
                       (json.dumps(names, ensure_ascii=False), len(names), bytes_count, chunk['id']))
        totals = db.execute('SELECT COALESCE(SUM(planned_files),0),COALESCE(SUM(planned_bytes),0) '
                            'FROM pc_initial_chunk WHERE root_id=?', (root['id'],)).fetchone()
        db.execute('UPDATE pc_initial_collection SET planned_files=?,planned_bytes=? WHERE root_id=?',
                   (*totals, root['id']))
    return db.execute('SELECT * FROM pc_initial_collection WHERE root_id=?',
                      (root['id'],)).fetchone()


def collect_root(library, root, workspace, recovery, trigger, progress=None):
    db = library.db
    base = Path(root['location'])
    plan = ensure_plan(library, root, progress)
    excluded = library.excluded_capture_dirs(root)
    chunks = db.execute('SELECT * FROM pc_initial_chunk WHERE root_id=? ORDER BY rowid',
                        (root['id'],)).fetchall()
    done = sum(chunk['planned_files'] for chunk in chunks if chunk['state'] == 'completed')
    largest = max((chunk['planned_bytes'] for chunk in chunks), default=0)
    estimate = 2 * plan['planned_bytes'] + largest
    _notify(progress, phase='planned', root=str(base), done_files=done,
            total_files=plan['planned_files'], planned_bytes=plan['planned_bytes'],
            estimated_library_bytes=estimate, free_bytes=_free_bytes(library.home),
            completed_chunks=sum(chunk['state'] == 'completed' for chunk in chunks),
            total_chunks=len(chunks))
    count, errors = 0, []
    for chunk in chunks:
        if chunk['state'] == 'completed':
            continue
        remaining = max(1 * 1024 * 1024, 3 * chunk['planned_bytes'])
        if _free_bytes(library.home) < remaining:
            errors.append(f"{base}: 임시 사본과 Git 기록에 필요한 여유 공간이 부족합니다.")
            _notify(progress, phase='blocked', root=str(base), done_files=done,
                    total_files=plan['planned_files'], reason='저장 공간 부족')
            break
        directory = base if chunk['relative_dir'] == '.' else base / chunk['relative_dir']
        batch_id, chunk_errors = None, []
        for name in json.loads(chunk['file_names_json']):
            path = directory / name
            if (any(path.resolve().is_relative_to(skip) for skip in excluded) or
                    not path.exists() or skip_file(path)):
                # A file removed after planning has no bytes to collect.
                continue
            try:
                batch_id, added = library._stage_changed_file(
                    root, path, True, workspace, recovery, batch_id, trigger)
                count += added
            except OSError as exc:
                chunk_errors.append(f'{path}: {exc}')
        if batch_id:
            recovery.finish(batch_id)
        if chunk_errors:
            errors.extend(chunk_errors)
            _notify(progress, phase='retry_needed', root=str(base), done_files=done,
                    total_files=plan['planned_files'], reason=f'읽기 오류 {len(chunk_errors)}건')
            continue
        with db:
            db.execute("UPDATE pc_initial_chunk SET state='completed',completed_at=? WHERE id=?",
                       (now(), chunk['id']))
        done += chunk['planned_files']
        _notify(progress, phase='collecting', root=str(base), done_files=done,
                total_files=plan['planned_files'], completed_chunks=sum(
                    row['state'] == 'completed' for row in db.execute(
                        'SELECT state FROM pc_initial_chunk WHERE root_id=?', (root['id'],))),
                total_chunks=len(chunks))
    pending = db.execute("SELECT 1 FROM pc_initial_chunk WHERE root_id=? AND state='pending' LIMIT 1",
                         (root['id'],)).fetchone()
    failed_folders = db.execute("SELECT relative_dir,error FROM pc_initial_folder WHERE root_id=? AND state='failed'",
                                (root['id'],)).fetchall()
    for folder in failed_folders:
        errors.append(f"{base / folder['relative_dir']}: 폴더 탐색 실패: {folder['error']}")
    pending_folders = db.execute("SELECT 1 FROM pc_initial_folder WHERE root_id=? AND state='pending' LIMIT 1",
                                 (root['id'],)).fetchone()
    if not pending and not failed_folders and not pending_folders:
        with db:
            db.execute("UPDATE pc_initial_collection SET state='completed',completed_at=? WHERE root_id=?",
                       (now(), root['id']))
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES (?,?)",
                       ('baseline:' + root['id'], 'yes'))
        _notify(progress, phase='completed', root=str(base), done_files=plan['planned_files'],
                total_files=plan['planned_files'])
    return count, errors
