# SPDX-License-Identifier: GPL-3.0-only
"""Reviewed placement of captured files in a physical PARA workspace."""

import hashlib
import os
import re
import shutil
from pathlib import Path

from .core import now, uid


def digest(path):
    sha = hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            sha.update(block)
    return sha.hexdigest()


def safe_part(value):
    part = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', value).strip(' .')[:80]
    if not part or part.upper() in {'CON', 'PRN', 'AUX', 'NUL'} or re.fullmatch(
            r'(COM|LPT)[1-9]', part, re.IGNORECASE):
        raise ValueError(f'폴더 이름으로 사용할 수 없습니다: {value}')
    return part


def suggested_mode(path):
    parts = {part.casefold() for part in Path(path).parts}
    return 'copy' if any(part.startswith(('onedrive', 'google drive', 'my drive', '내 드라이브',
                                          'dropbox', 'icloud drive'))
                         for part in parts) else 'move'


class ManagedWorkspace:
    def __init__(self, library):
        self.lib = library
        self.db = library.db

    def candidates(self):
        rows = self.db.execute('''
            SELECT s.path,s.root_id,s.sha,s.record_id,r.title,p.id AS para_id,
                   p.kind AS para_kind,p.name AS para_name,l.state AS link_state
            FROM pc_snapshot s JOIN record r ON r.id=s.record_id
            LEFT JOIN para_link l ON l.id=(
                SELECT id FROM para_link WHERE record_id=s.record_id AND state<>'rejected'
                ORDER BY CASE state WHEN 'confirmed' THEN 0 ELSE 1 END,rowid LIMIT 1)
            LEFT JOIN para_space p ON p.id=l.para_space_id
            WHERE NOT EXISTS (SELECT 1 FROM pc_managed_transfer t
                              WHERE t.source_path=s.path AND t.state IN ('ready','copying','completed'))
            ORDER BY s.path''').fetchall()
        saved = self.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        managed = Path(saved[0]) if saved else None
        return [dict(row, suggested_mode=suggested_mode(row['path'])) for row in rows
                if not managed or not Path(row['path']).is_relative_to(managed)]

    def _workspace_root(self, location):
        root = Path(location).expanduser().resolve()
        if root == self.lib.home or root.is_relative_to(self.lib.home) or self.lib.home.is_relative_to(root):
            raise ValueError('PARA 작업 공간은 Library 저장소와 분리해 선택하세요.')
        saved = self.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        if saved and Path(saved[0]) != root:
            raise ValueError('이미 설정한 PARA 작업 공간 위치와 다릅니다.')
        root.mkdir(parents=True, exist_ok=True)
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('managed_workspace_root',?)", (str(root),))
        return root

    def _covering_root(self, path):
        roots = [row for row in self.db.execute('SELECT * FROM source_root WHERE enabled=1')
                 if Path(path).is_relative_to(Path(row['location']))]
        return max(roots, key=lambda row: len(Path(row['location']).parts)) if roots else None

    def _target_root(self, workspace):
        existing = self._covering_root(workspace)
        if existing:
            return existing
        root_id = uid()
        with self.db:
            self.db.execute('INSERT INTO source_root(id,device_id,kind,location,consented_at) '
                            'VALUES (?,?,?,?,?)',
                            (root_id, self.lib.device, 'folder', str(workspace), now()))
            self.db.execute('INSERT INTO pc_setting VALUES (?,?)', ('baseline:' + root_id, 'yes'))
        return self.db.execute('SELECT * FROM source_root WHERE id=?', (root_id,)).fetchone()

    def _space_path(self, space_id):
        saved = self.db.execute('SELECT relative_path FROM pc_managed_space_path WHERE para_space_id=?',
                                (space_id,)).fetchone()
        if saved:
            return Path(saved[0])
        space = self.db.execute('SELECT kind,name FROM para_space WHERE id=?', (space_id,)).fetchone()
        if not space:
            raise ValueError('존재하지 않는 PARA 공간입니다.')
        kind = 'Resource' if space['kind'] == 'Recource' else space['kind']
        parts = [safe_part(part) for part in re.split(r'[/\\]+', space['name'])]
        # Existing mapped paths are authoritative. Nest only previously unplaced children.
        parent = self.db.execute("SELECT parent_id FROM pc_para_edge WHERE child_id=? AND relation='project_child'", (space_id,)).fetchone()
        relative = self._space_path(parent[0]).joinpath(*parts) if parent else Path(kind, *parts)
        if self.db.execute('SELECT 1 FROM pc_managed_space_path WHERE lower(relative_path)=lower(?)',
                           (relative.as_posix(),)).fetchone():
            relative = relative.with_name(relative.name + '_' + space_id[:8])
        with self.db:
            self.db.execute('INSERT INTO pc_managed_space_path VALUES (?,?)',
                            (space_id, relative.as_posix()))
        return relative

    def plan(self, workspace_path, decisions):
        """Save reviewed (captured path, PARA id or None, move/copy) decisions."""
        if self.db.execute("SELECT 1 FROM pc_first_sort_run WHERE mode='initial' AND state IN ('inventory','classify','reconcile','review') LIMIT 1").fetchone():
            raise ValueError('첫 자료 구조 검토를 마친 뒤 실제 파일 위치를 정하세요.')
        if self.db.execute("SELECT 1 FROM pc_initial_collection WHERE state='planned' LIMIT 1").fetchone():
            raise ValueError('첫 수집이 끝난 뒤 실제 파일 위치를 정하세요.')
        workspace = self._workspace_root(workspace_path)
        target_root = self._target_root(workspace)
        prepared = []
        chosen_targets = set()
        for path_value, space_id, mode in decisions:
            if not space_id:
                continue
            if mode not in ('move', 'copy'):
                raise ValueError('원본 이동 또는 원본 유지 복사를 선택하세요.')
            path = Path(path_value).resolve()
            if path.is_symlink() or path.is_relative_to(workspace):
                raise ValueError('관리 공간의 파일이나 링크는 다시 배치하지 않습니다.')
            snapshot = self.db.execute('SELECT * FROM pc_snapshot WHERE path=?', (str(path),)).fetchone()
            if not snapshot or not path.is_file() or digest(path) != snapshot['sha']:
                raise ValueError(f'수집 후 바뀐 파일입니다. 다시 기록하세요: {path}')
            source_root = self.db.execute('SELECT * FROM source_root WHERE id=? AND enabled=1',
                                          (snapshot['root_id'],)).fetchone()
            if not source_root or not path.is_relative_to(Path(source_root['location'])):
                raise PermissionError('허용한 수집 폴더의 파일만 배치할 수 있습니다.')
            item = self.db.execute('SELECT file_item_id FROM file_location '
                                   'WHERE location=? AND active=1', (str(path),)).fetchone()
            if not item:
                raise ValueError(f'원본의 파일 ID를 찾을 수 없습니다: {path}')
            target = workspace / self._space_path(space_id) / path.relative_to(
                Path(source_root['location']))
            if target in chosen_targets or target.exists() or self.db.execute(
                    "SELECT 1 FROM pc_managed_transfer WHERE target_path=? AND state<>'reverted'",
                    (str(target),)).fetchone():
                raise FileExistsError(f'같은 위치에 파일이 있습니다: {target}')
            chosen_targets.add(target)
            transfer_id = uid()
            prepared.append((transfer_id, str(path), str(target), source_root['id'], target_root['id'],
                             item[0], uid() if mode == 'copy' else None,
                             snapshot['record_id'], space_id, mode, snapshot['sha'], now()))
        with self.db:
            for values in prepared:
                self.db.execute('INSERT INTO pc_managed_transfer '
                                '(id,source_path,target_path,source_root_id,target_root_id,file_item_id,'
                                'target_file_item_id,record_id,para_space_id,mode,expected_sha256,state,created_at) '
                                "VALUES (?,?,?,?,?,?,?,?,?,?,?,'ready',?)", values)
        return [values[0] for values in prepared]

    def _repo_path(self, target, root_id):
        location = Path(self.db.execute('SELECT location FROM source_root WHERE id=?',
                                        (root_id,)).fetchone()[0])
        return (Path(root_id) / target.relative_to(location)).as_posix()

    def _copy_verified(self, source, target, expected, transfer_id):
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.parent / ('.oi-transfer-' + transfer_id + '.tmp')
        if target.exists():
            if digest(target) != expected:
                raise FileExistsError(f'목표 위치의 내용이 다릅니다: {target}')
            return
        if not source.is_file() or digest(source) != expected:
            raise OSError(f'원본이 변경되거나 없어져 자동 이동을 멈췄습니다: {source}')
        if shutil.disk_usage(target.parent).free < source.stat().st_size + 1024 * 1024:
            raise OSError(f'목표 드라이브의 저장 공간이 부족합니다: {target.parent}')
        with source.open('rb') as old, temporary.open('wb') as new:
            shutil.copyfileobj(old, new, 1024 * 1024)
            new.flush()
            os.fsync(new.fileno())
        if digest(temporary) != expected or target.exists():
            raise OSError(f'복사 검증 또는 이름 충돌: {target}')
        temporary.replace(target)

    def _complete(self, row):
        source, target = Path(row['source_path']), Path(row['target_path'])
        if not target.is_file() or digest(target) != row['expected_sha256']:
            raise OSError(f'목표 파일 확인이 필요합니다: {target}')
        if row['mode'] == 'move':
            if source.exists():
                if digest(source) != row['expected_sha256']:
                    raise OSError(f'원본이 복사 후 변경돼 삭제하지 않았습니다: {source}')
                source.unlink()
            with self.db:
                old = self.db.execute('SELECT id FROM file_location WHERE file_item_id=? AND location=? AND active=1',
                                      (row['file_item_id'], str(source))).fetchone()
                if not old:
                    raise OSError('원래 파일 위치 연결을 찾을 수 없습니다.')
                self.db.execute('UPDATE file_location SET active=0,last_seen_at=? WHERE id=?', (now(), old['id']))
                location_id = uid()
                self.db.execute('INSERT INTO file_location(id,file_item_id,device_id,location,first_seen_at,last_seen_at) '
                                'VALUES (?,?,?,?,?,?)',
                                (location_id, row['file_item_id'], self.lib.device, str(target), now(), now()))
                self.db.execute('INSERT INTO source_membership VALUES (?,?,?)',
                                (row['target_root_id'], location_id, now()))
                self.db.execute('DELETE FROM pc_snapshot WHERE path=?', (str(source),))
                self.db.execute('INSERT INTO pc_snapshot VALUES (?,?,?,?,?)',
                                (str(target), row['target_root_id'], row['expected_sha256'],
                                 row['record_id'], self._repo_path(target, row['target_root_id'])))
                self.db.execute('INSERT INTO activity_event(id,device_id,file_item_id,kind,occurred_at,detected_at) '
                                "VALUES (?,?,?,'moved',?,?)",
                                (uid(), self.lib.device, row['file_item_id'], now(), now()))
                self._confirm_link(row)
                self.db.execute("UPDATE pc_managed_transfer SET state='completed',error=NULL,completed_at=? WHERE id=?",
                                (now(), row['id']))
        else:
            with self.db:
                self.db.execute('INSERT INTO file_item(id,original_name,first_seen_at,last_seen_at) '
                                'VALUES (?,?,?,?)',
                                (row['target_file_item_id'], target.name, now(), now()))
                location_id = uid()
                self.db.execute('INSERT INTO file_location(id,file_item_id,device_id,location,first_seen_at,last_seen_at) '
                                'VALUES (?,?,?,?,?,?)',
                                (location_id, row['target_file_item_id'], self.lib.device, str(target), now(), now()))
                self.db.execute('INSERT INTO source_membership VALUES (?,?,?)',
                                (row['target_root_id'], location_id, now()))
                self.db.execute('INSERT INTO pc_managed_copy_origin VALUES (?,?,?,?,?)',
                                (row['target_file_item_id'], row['file_item_id'], row['record_id'],
                                 row['para_space_id'], now()))
                self.db.execute('INSERT INTO pc_snapshot VALUES (?,?,?,?,?)',
                                (str(target), row['target_root_id'], row['expected_sha256'],
                                 row['record_id'], self._repo_path(target, row['target_root_id'])))
                self._confirm_link(row)
                self.db.execute("UPDATE pc_managed_transfer SET state='completed',error=NULL,completed_at=? WHERE id=?",
                                (now(), row['id']))

    def _confirm_link(self, row):
        # Choosing the physical home resolves competing primary proposals, not
        # shared Resource references (which have an independent logical role).
        target=self.db.execute("SELECT kind FROM para_space WHERE id=?",(row['para_space_id'],)).fetchone()
        if target and target['kind']!='Recource':
            self.db.execute("UPDATE para_link SET state='rejected' WHERE record_id=? "
                            "AND state='proposed' AND para_space_id<>? AND para_space_id IN "
                            "(SELECT id FROM para_space WHERE kind<>'Recource')",
                            (row['record_id'], row['para_space_id']))
        self.db.execute('INSERT INTO para_link(id,record_id,para_space_id,reason,state,created_by) '
                        "VALUES (?,?,?,'검토한 실제 파일 위치','confirmed','user') "
                        "ON CONFLICT(record_id,para_space_id) DO UPDATE SET state='confirmed',"
                        "reason=excluded.reason,created_by='user'",
                        (uid(), row['record_id'], row['para_space_id']))

    def apply(self, ids=None, recovery_only=False):
        states = "('copying')" if recovery_only else "('ready','copying','failed')"
        rows = self.db.execute(f'SELECT * FROM pc_managed_transfer WHERE state IN {states} ORDER BY rowid').fetchall()
        completed, errors = 0, []
        for row in rows:
            if ids is not None and row['id'] not in ids:
                continue
            try:
                workspace = self.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
                target = Path(row['target_path'])
                target.parent.mkdir(parents=True, exist_ok=True)
                if not workspace or not target.parent.resolve().is_relative_to(Path(workspace[0])):
                    raise PermissionError('목표 폴더가 PARA 작업 공간 밖을 가리킵니다.')
                if row['state'] == 'ready':
                    if Path(row['target_path']).exists():
                        raise FileExistsError(f'목표 파일이 새로 생겼습니다: {row["target_path"]}')
                    with self.db:
                        self.db.execute("UPDATE pc_managed_transfer SET state='copying',error=NULL WHERE id=?",
                                        (row['id'],))
                self._copy_verified(Path(row['source_path']), Path(row['target_path']),
                                    row['expected_sha256'], row['id'])
                self._complete(row)
                completed += 1
            except (OSError, ValueError) as exc:
                with self.db:
                    self.db.execute("UPDATE pc_managed_transfer SET state='failed',error=? WHERE id=?",
                                    (str(exc), row['id']))
                errors.append(str(exc))
        return completed, errors

    def recover(self):
        return self.apply(recovery_only=True)

    def revert(self, transfer_id):
        row = self.db.execute("SELECT * FROM pc_managed_transfer WHERE id=? AND state='completed'",
                              (transfer_id,)).fetchone()
        if not row:
            raise ValueError('완료한 배치만 되돌릴 수 있습니다.')
        source, target = Path(row['source_path']), Path(row['target_path'])
        if not target.is_file() or digest(target) != row['expected_sha256']:
            raise ValueError('배치 후 수정된 파일은 자동으로 되돌리지 않습니다.')
        if row['mode'] == 'move':
            if source.exists():
                raise FileExistsError(f'원래 위치에 다른 파일이 있습니다: {source}')
            self._copy_verified(target, source, row['expected_sha256'], transfer_id + '-undo')
            target.unlink()
            with self.db:
                self.db.execute('UPDATE file_location SET active=0,last_seen_at=? WHERE location=? AND active=1',
                                (now(), str(target)))
                self.db.execute('UPDATE file_location SET active=1,last_seen_at=? WHERE file_item_id=? AND location=?',
                                (now(), row['file_item_id'], str(source)))
                self.db.execute('DELETE FROM pc_snapshot WHERE path=?', (str(target),))
                self.db.execute('INSERT INTO pc_snapshot VALUES (?,?,?,?,?)',
                                (str(source), row['source_root_id'], row['expected_sha256'],
                                 row['record_id'], self._repo_path(source, row['source_root_id'])))
                self.db.execute("UPDATE para_link SET state='proposed',reason='파일 배치를 되돌려 연결 재검토 필요' "
                                'WHERE record_id=? AND para_space_id=?',
                                (row['record_id'], row['para_space_id']))
                self.db.execute("UPDATE pc_managed_transfer SET state='reverted' WHERE id=?", (transfer_id,))
        else:
            target.unlink()
            with self.db:
                self.db.execute('UPDATE file_location SET active=0,last_seen_at=? WHERE file_item_id=? AND location=?',
                                (now(), row['target_file_item_id'], str(target)))
                self.db.execute("UPDATE file_item SET state='hidden' WHERE id=?", (row['target_file_item_id'],))
                self.db.execute('DELETE FROM pc_snapshot WHERE path=?', (str(target),))
                self.db.execute("UPDATE para_link SET state='proposed',reason='파일 배치를 되돌려 연결 재검토 필요' "
                                'WHERE record_id=? AND para_space_id=?',
                                (row['record_id'], row['para_space_id']))
                self.db.execute("UPDATE pc_managed_transfer SET state='reverted' WHERE id=?", (transfer_id,))
