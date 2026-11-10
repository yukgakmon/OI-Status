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
    if existing:
        if existing['state'] == 'planned':
            excluded = library.excluded_capture_dirs(root)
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
            existing = db.execute('SELECT * FROM pc_initial_collection WHERE root_id=?',
                                  (root['id'],)).fetchone()
        return existing
    _notify(progress, phase='planning', root=str(base), done_files=0, total_files=0)
    chunks = []
    seen_folders = 0
    seen_files = 0
    excluded = library.excluded_capture_dirs(root)
    for directory, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = sorted(d for d in dirs if not skip_dir(Path(directory) / d, excluded))
        relative = Path(directory).relative_to(base).as_posix()
        for names, byte_count in _chunks_in_folder(directory, files):
            chunks.append((uid(), root['id'], relative, json.dumps(names, ensure_ascii=False),
                           len(names), byte_count, 'pending', None))
            seen_files += len(names)
        seen_folders += 1
        _notify(progress, phase='planning', root=str(base), done_files=0,
                total_files=seen_files, scanned_folders=seen_folders)
    total_files = sum(chunk[4] for chunk in chunks)
    total_bytes = sum(chunk[5] for chunk in chunks)
    with db:
        db.execute('INSERT INTO pc_initial_collection VALUES (?,?,?,?,?,NULL)',
                   (root['id'], 'planned', total_files, total_bytes, now()))
        db.executemany('INSERT INTO pc_initial_chunk VALUES (?,?,?,?,?,?,?,?)', chunks)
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
    if not pending:
        with db:
            db.execute("UPDATE pc_initial_collection SET state='completed',completed_at=? WHERE root_id=?",
                       (now(), root['id']))
            db.execute("INSERT OR REPLACE INTO pc_setting VALUES (?,?)",
                       ('baseline:' + root['id'], 'yes'))
        _notify(progress, phase='completed', root=str(base), done_files=plan['planned_files'],
                total_files=plan['planned_files'])
    return count, errors
