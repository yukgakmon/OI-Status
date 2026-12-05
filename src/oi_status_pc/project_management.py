# SPDX-License-Identifier: GPL-3.0-only
"""Project working folders with optional tasks and journals."""

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .core import now, uid
from .managed_workspace import ManagedWorkspace, digest, safe_part, suggested_mode
from .para_structure import ParaStructure
from .work_records import WorkRecords, install_guidelines


def work_day():
    return (datetime.now(timezone(timedelta(hours=9))) - timedelta(hours=5)).date().isoformat()


class ProjectManagement:
    def __init__(self, library):
        self.lib = library
        self.db = library.db
        self.managed = ManagedWorkspace(library)
        self.structure = ParaStructure(library)
        self.work = WorkRecords(library)

    def projects(self):
        return self.db.execute("SELECT id,name,kind,grouping_criterion FROM pc_visible_para_space "
                               "WHERE kind='Project' AND state<>'closed' ORDER BY name").fetchall()

    def daily_area_id(self):
        """One continuing Area for tasks and notes without a finite Project."""
        saved = self.db.execute("SELECT value FROM pc_setting WHERE key='daily_area_id'").fetchone()
        if saved and self.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind='Area' AND state<>'closed'",
                                     (saved[0],)).fetchone():
            return saved[0]
        existing = self.db.execute("SELECT id FROM para_space WHERE kind='Area' AND name='일상' "
                                   "AND state<>'closed' ORDER BY rowid LIMIT 1").fetchone()
        area_id = existing[0] if existing else self.lib.project(
            '일상', '완료 날짜가 정해진 Project에 속하지 않는 일상의 할 일과 기록', kind='Area')
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO pc_setting VALUES ('daily_area_id',?)", (area_id,))
        return area_id

    def spaces(self):
        area_id = self.daily_area_id()
        area = self.db.execute('SELECT id,name,kind,grouping_criterion FROM para_space WHERE id=?',
                               (area_id,)).fetchone()
        return [area, *self.projects()]

    def workspace_root(self):
        saved = self.db.execute("SELECT value FROM pc_setting WHERE key='managed_workspace_root'").fetchone()
        if not saved:
            raise ValueError('먼저 첫 설정에서 PARA 작업 공간을 정하세요.')
        return self.managed._workspace_root(saved[0])

    def project_folder(self, project_id):
        space = self.db.execute("SELECT id,kind FROM para_space WHERE id=? AND state<>'closed'",
                                (project_id,)).fetchone()
        if not space or (space['kind'] != 'Project' and project_id != self.daily_area_id()):
            raise ValueError('Project 또는 일상 Area를 선택하세요.')
        root = self.workspace_root()
        self.managed._target_root(root)
        folder = root / self.managed._space_path(project_id)
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def create_project(self, name, criterion, parent_id=None):
        name, criterion = name.strip(), criterion.strip()
        if not name or not criterion:
            raise ValueError('Project 이름과 목표 또는 결과물을 입력하세요.')
        for part in name.replace('\\', '/').split('/'):
            safe_part(part)
        if parent_id:
            parent = self.db.execute("SELECT 1 FROM para_space WHERE id=? AND kind='Project' AND state<>'closed'", (parent_id,)).fetchone()
            if not parent:
                raise ValueError('진행할 수 있는 상위 Project를 선택하세요.')
            siblings = self.structure.children(parent_id)
        else:
            siblings = [row for row in self.projects() if not self.structure.parents(row['id'])]
        if any(row['name'].casefold() == name.casefold() for row in siblings):
            raise ValueError('같은 위치에 같은 이름의 Project가 있습니다. 기존 Project를 이어서 사용하세요.')
        self.workspace_root()
        project_id = self.lib.project(name, criterion)
        try:
            if parent_id:
                self.structure.connect(parent_id, project_id, 'project_child', '사용자가 생성한 소프로젝트')
            folder=self.project_folder(project_id)
            guide=install_guidelines(folder)
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',('oi-guideline:'+str(guide),digest(guide)))
            from .project_agent import install_project_agent
            try:install_project_agent(self.lib,project_id)
            except (OSError,ValueError,RuntimeError):
                import logging
                logging.getLogger(__name__).exception('Project AI integration can be retried from Codex shortcut.')
        except Exception:
            with self.db:
                self.db.execute('DELETE FROM pc_managed_space_path WHERE para_space_id=?', (project_id,))
                self.db.execute('DELETE FROM para_space WHERE id=?', (project_id,))
            raise
        return project_id

    def _inside(self, project_id, path, directory=False):
        root = self.project_folder(project_id).resolve()
        candidate = Path(path).resolve()
        if not candidate.is_relative_to(root) or (directory and not candidate.is_dir()):
            raise PermissionError('선택한 Project 폴더 안의 위치만 사용할 수 있습니다.')
        # A child Project has its own identity and managed path. Use that project to edit its files.
        for child in self._nested_spaces(project_id, root):
            if candidate.is_relative_to(child):
                raise PermissionError('별도의 하위 Project를 선택해 해당 자료를 관리하세요.')
        return candidate

    def _nested_spaces(self, project_id, root):
        workspace=self.workspace_root()
        for row in self.db.execute('SELECT relative_path FROM pc_managed_space_path WHERE para_space_id<>?',(project_id,)):
            path=(workspace / row[0]).resolve()
            if path != root and path.is_relative_to(root):
                yield path

    def create_folder(self, project_id, parent, name):
        parent = self._inside(project_id, parent, directory=True)
        cleaned = safe_part(name)
        target = parent / cleaned
        if target.exists():
            raise FileExistsError('같은 이름의 폴더나 파일이 있습니다.')
        target.mkdir()
        return target

    def create_note(self, project_id, parent, name):
        parent = self._inside(project_id, parent, directory=True)
        cleaned = safe_part(name)
        if not cleaned.lower().endswith(('.md', '.txt')):
            cleaned += '.md'
        target = parent / cleaned
        with target.open('x', encoding='utf-8') as stream:
            stream.write('')
        return target

    def create_document(self, project_id, parent, name, extension):
        """Prepare a valid blank file where the user will keep working."""
        if extension not in ('.md', '.txt', '.pptx', '.docx', '.xlsx'):
            raise ValueError('지원하지 않는 새 파일 형식입니다.')
        parent = self._inside(project_id, parent, directory=True)
        cleaned = safe_part(name)
        if not cleaned.casefold().endswith(extension):
            cleaned += extension
        target = parent / cleaned
        if target.exists() or target.is_symlink():
            raise FileExistsError('같은 이름의 파일이나 폴더가 있습니다.')
        try:
            if extension in ('.md', '.txt'):
                target.write_text('', encoding='utf-8')
            elif extension == '.pptx':
                from pptx import Presentation
                Presentation().save(target)
            elif extension == '.docx':
                from docx import Document
                Document().save(target)
            elif extension == '.xlsx':
                from openpyxl import Workbook
                Workbook().save(target)
        except Exception:
            target.unlink(missing_ok=True)
            raise
        return target

    def import_file(self, project_id, source, mode='move'):
        """Import to Project. Reuse the reviewed transfer for captured originals."""
        if mode not in ('move', 'copy'):
            raise ValueError('이동 또는 복사를 고르세요.')
        raw_source = Path(source)
        if raw_source.is_symlink():
            raise ValueError('바로가기나 링크는 가져오지 않습니다.')
        source = raw_source.resolve()
        if not source.is_file():
            raise ValueError('일반 파일만 가져올 수 있습니다.')
        if mode == 'move' and suggested_mode(source) == 'copy':
            raise ValueError('클라우드 동기화 폴더의 파일은 원본 유지·복사로 가져오세요.')
        workspace = self.workspace_root()
        destination = self.project_folder(project_id)
        if source.is_relative_to(self.lib.home):
            raise PermissionError('Library 내부 파일은 직접 옮기지 않습니다.')
        if source.is_relative_to(workspace) and mode == 'move':
            raise ValueError('이미 PARA 공간에 있는 파일은 다른 Project로 이동하지 않습니다. 복사를 선택하세요.')
        snapshot = self.db.execute('SELECT record_id FROM pc_snapshot WHERE path=?',
                                   (str(source),)).fetchone()
        if snapshot and not source.is_relative_to(workspace):
            ids = self.managed.plan(str(workspace), [(str(source), project_id, mode)])
            count, errors = self.managed.apply(ids)
            if count != 1 or errors:
                raise OSError(errors[0] if errors else '파일 배치를 마치지 못했습니다.')
            row = self.db.execute('SELECT target_path FROM pc_managed_transfer WHERE id=?',
                                  (ids[0],)).fetchone()
            return Path(row[0])

        target = destination / source.name
        if target.exists() or target.is_symlink() or target.resolve() == source:
            raise FileExistsError('Project 폴더에 같은 이름의 파일이 있습니다.')
        transfer_id = uid()
        expected = digest(source)
        self.managed._copy_verified(source, target, expected, transfer_id)
        if mode == 'move':
            if digest(source) != expected:
                raise OSError('복사 도중 원본이 바뀌어 원본을 유지했습니다.')
            source.unlink()
        with self.db:
            self.db.execute('INSERT INTO pc_project_import VALUES (?,?,?,?,?,?,?,?)',
                            (transfer_id, project_id, str(source), str(target), mode,
                             expected, 'moved' if mode == 'move' else 'copied', now()))
            if snapshot:
                self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',
                                ('origin:' + str(target), snapshot['record_id']))
        return target

    def rename_entry(self, project_id, path, name):
        """Rename an item inside a Project and keep captured locations aligned."""
        old = self._inside(project_id, path)
        return self._relocate_entry(project_id, old, old.with_name(safe_part(name)))

    def move_entry(self, project_id, path, destination_directory):
        old = self._inside(project_id, path)
        parent = self._inside(project_id, destination_directory, directory=True)
        return self._relocate_entry(project_id, old, parent / old.name)

    def _relocate_entry(self, project_id, old, target):
        root = self.project_folder(project_id).resolve()
        if old == root or not old.exists() or old.is_symlink():
            raise ValueError('Project 폴더 자체나 링크는 이 화면에서 이동하지 않습니다.')
        if target == old or target.is_relative_to(old):
            raise ValueError('같은 위치나 자신의 하위 폴더로 이동할 수 없습니다.')
        if not target.parent.resolve().is_relative_to(root) or target.exists() or target.is_symlink():
            raise FileExistsError('같은 이름의 파일이나 폴더가 있습니다.')
        if old.is_dir():
            if any(child.is_relative_to(old) for child in self._nested_spaces(project_id, root)):
                raise ValueError('하위 Project를 포함한 폴더는 일반 파일 이동으로 변경할 수 없습니다.')
            for row in self.db.execute('SELECT location FROM source_root WHERE enabled=1'):
                source_root = Path(row['location'])
                if source_root == old or source_root.is_relative_to(old):
                    raise ValueError('별도로 수집 중인 폴더를 포함해 이동할 수 없습니다.')
        for row in self.db.execute("SELECT source_path,target_path FROM pc_managed_transfer WHERE state IN ('ready','copying','failed')"):
            if any(Path(value) == old or Path(value).is_relative_to(old) for value in row):
                raise ValueError('파일 배치를 마치거나 보류한 뒤 이동하세요.')

        def changed(value):
            location = Path(value)
            if location == old or location.is_relative_to(old):
                return str(target / location.relative_to(old)) if location != old else str(target)
            return None

        snapshots = [(row, changed(row['path'])) for row in self.db.execute('SELECT * FROM pc_snapshot')]
        locations = [(row, changed(row['location'])) for row in self.db.execute(
            'SELECT id,file_item_id,location FROM file_location WHERE active=1')]
        transfers = [(row, changed(row['target_path'])) for row in self.db.execute(
            "SELECT id,target_path FROM pc_managed_transfer WHERE state='completed'")]
        imports = [(row, changed(row['target_path'])) for row in self.db.execute(
            'SELECT id,target_path FROM pc_project_import')]
        origins = [(row, changed(row['key'][7:])) for row in self.db.execute(
            "SELECT key,value FROM pc_setting WHERE key LIKE 'origin:%'")]
        old.rename(target)
        try:
            with self.db:
                for row, new in snapshots:
                    if new:
                        root_row = self.db.execute('SELECT location FROM source_root WHERE id=?',
                                                   (row['root_id'],)).fetchone()
                        repo_path = row['repo_path']
                        if root_row and Path(new).is_relative_to(Path(root_row[0])):
                            repo_path = (Path(row['root_id']) / Path(new).relative_to(root_row[0])).as_posix()
                        self.db.execute('UPDATE pc_snapshot SET path=?,repo_path=? WHERE path=?',
                                        (new, repo_path, row['path']))
                for row, new in locations:
                    if new:
                        self.db.execute('UPDATE file_location SET location=?,last_seen_at=? WHERE id=?',
                                        (new, now(), row['id']))
                        self.db.execute("INSERT INTO activity_event(id,device_id,file_item_id,kind,occurred_at,detected_at) "
                                        "VALUES (?,?,?,'moved',?,?)",
                                        (uid(), self.lib.device, row['file_item_id'], now(), now()))
                for row, new in transfers:
                    if new:
                        self.db.execute('UPDATE pc_managed_transfer SET target_path=? WHERE id=?',
                                        (new, row['id']))
                for row, new in imports:
                    if new:
                        self.db.execute('UPDATE pc_project_import SET target_path=? WHERE id=?',
                                        (new, row['id']))
                for row, new in origins:
                    if new:
                        self.db.execute('DELETE FROM pc_setting WHERE key=?', (row['key'],))
                        self.db.execute('INSERT INTO pc_setting VALUES (?,?)', ('origin:' + new, row['value']))
        except Exception:
            target.rename(old)
            raise
        return target

    def linked_records(self, project_id, limit=8):
        return self.db.execute('''
            SELECT r.id,r.title,r.body,r.created_at FROM para_link l
            JOIN record r ON r.id=l.record_id
            WHERE l.para_space_id=? AND l.state IN ('proposed','confirmed') AND r.state<>'hidden'
            GROUP BY r.id ORDER BY r.created_at DESC LIMIT ?''',
            (project_id, limit)).fetchall()

    def tasks(self, project_id):
        return self.db.execute("SELECT * FROM pc_project_task WHERE project_id=? "
                               "ORDER BY CASE state WHEN 'open' THEN 0 ELSE 1 END,created_at DESC",
                               (project_id,)).fetchall()

    def all_tasks(self):
        area_id = self.daily_area_id()
        return self.db.execute('''
            SELECT t.*,s.name AS space_name,s.kind AS space_kind
            FROM pc_project_task t JOIN para_space s ON s.id=t.project_id
            WHERE s.kind='Project' OR s.id=?
            ORDER BY CASE t.state WHEN 'open' THEN 0 ELSE 1 END,t.created_at DESC''',
            (area_id,)).fetchall()

    def add_task(self, project_id, title):
        title = title.strip()
        if not title:
            raise ValueError('할 일을 입력하세요.')
        self.project_folder(project_id)
        task_id = uid()
        with self.db:
            self.db.execute('INSERT INTO pc_project_task(id,project_id,title,created_at) VALUES (?,?,?,?)',
                            (task_id, project_id, title, now()))
            self.work.record_task(task_id,project_id,title,'created')
        if self.db.execute('SELECT 1 FROM pc_project_lifecycle WHERE project_id=?',(project_id,)).fetchone():
            self.structure.note_user_activity(project_id)
        return task_id

    def set_task_done(self, task_id, done):
        row=self.db.execute('SELECT * FROM pc_project_task WHERE id=?',(task_id,)).fetchone()
        if not row: raise ValueError('할 일을 찾을 수 없습니다.')
        state='done' if done else 'open'
        if row['state']==state: return
        with self.db:
            self.db.execute("UPDATE pc_project_task SET state=?,completed_at=? WHERE id=?",(state,now() if done else None,task_id))
            self.work.record_task(task_id,row['project_id'],row['title'],state)
        if self.db.execute('SELECT 1 FROM pc_project_lifecycle WHERE project_id=?',(row['project_id'],)).fetchone():
            self.structure.note_user_activity(row['project_id'])

    def _legacy_journal_owner(self, record_ids):
        projects = set()
        for record_id in record_ids:
            projects.update(row[0] for row in self.db.execute('''
                SELECT DISTINCT p.id FROM para_link l JOIN para_space p ON p.id=l.para_space_id
                WHERE l.record_id=? AND p.kind='Project' AND p.state<>'closed'
                  AND l.state IN ('proposed','confirmed')
            ''', (record_id,)))
        return next(iter(projects)) if len(projects) == 1 else self.daily_area_id()

    def all_journals(self):
        area_id = self.daily_area_id()
        journals = [dict(row, source='project') for row in self.db.execute('''
            SELECT j.*,s.name AS space_name,s.kind AS space_kind
            FROM pc_project_journal j JOIN para_space s ON s.id=j.project_id
            WHERE s.kind='Project' OR s.id=?
        ''', (area_id,))]
        has_legacy = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                                     "AND name='pc_journal_entry'").fetchone()
        if has_legacy:
            for row in self.db.execute('SELECT * FROM pc_journal_entry'):
                try:
                    record_ids = json.loads(row['records'] or '[]')
                except (TypeError, ValueError):
                    record_ids = []
                owner = self._legacy_journal_owner(record_ids)
                space = self.db.execute('SELECT name,kind FROM para_space WHERE id=?', (owner,)).fetchone()
                journals.append(dict(id='legacy:' + str(row['id']), project_id=owner,
                                     day=row['day'], title=row['title'], body=row['body'],
                                     record_ids_json=json.dumps(record_ids), source='legacy',
                                     space_name=space['name'], space_kind=space['kind']))
        area_name = self.db.execute('SELECT name FROM para_space WHERE id=?', (area_id,)).fetchone()[0]
        for row in self.db.execute("SELECT key,value FROM pc_setting WHERE key LIKE 'journal:%' "
                                   "AND trim(value)<>''"):
            day = row['key'][8:]
            if len(day) != 10:
                continue
            journals.append(dict(id='daily:' + day, project_id=area_id, day=day,
                                 title='자유 일지', body=row['value'], record_ids_json='[]',
                                 source='daily', space_name=area_name, space_kind='Area'))
        return sorted(journals, key=lambda row: (row['day'] or '', row['id']), reverse=True)

    def journals(self, project_id):
        return [row for row in self.all_journals() if row['project_id'] == project_id]

    def journal(self, project_id, journal_id):
        return next((row for row in self.journals(project_id) if row['id'] == journal_id), None)

    def journal_template(self, project_id):
        project = self.db.execute('SELECT name FROM para_space WHERE id=?', (project_id,)).fetchone()
        if not project:
            raise ValueError('Project를 선택하세요.')
        records = self.linked_records(project_id, 5)
        tasks = [row['title'] for row in self.tasks(project_id) if row['state'] == 'open'][:5]
        lines = ['## 연결된 기록 · 확인용']
        lines.extend('- ' + row['title'] for row in records)
        if not records:
            lines.append('- 아직 연결된 기록이 없습니다.')
        lines.extend(['', '## 내 생각', '', '## 다음에 할 일'])
        lines.extend('- [ ] ' + title for title in tasks)
        if not tasks:
            lines.append('- [ ] ')
        return f"{project['name']} · {work_day()}", '\n'.join(lines), [row['id'] for row in records]

    def save_journal(self, project_id, day, title, body, record_ids=(), journal_id=None):
        self.project_folder(project_id)
        title = title.strip()
        if not title or not body.strip():
            raise ValueError('일지 제목과 내용을 입력하세요.')
        datetime.fromisoformat(day)
        stamp = now()
        if journal_id and journal_id.startswith('daily:'):
            if project_id != self.daily_area_id():
                raise ValueError('자유 일지는 일상 Area에서 수정하세요.')
            with self.db:
                self.db.execute('INSERT OR REPLACE INTO pc_setting VALUES (?,?)',
                                ('journal:' + day, body))
                if journal_id != 'daily:' + day:
                    self.db.execute('DELETE FROM pc_setting WHERE key=?',
                                    ('journal:' + journal_id[6:],))
            return 'daily:' + day
        if journal_id and journal_id.startswith('legacy:'):
            with self.db:
                updated = self.db.execute('UPDATE pc_journal_entry SET day=?,title=?,body=? WHERE id=?',
                                          (day, title, body, int(journal_id[7:])))
                if not updated.rowcount:
                    raise ValueError('기존 작업 일지를 찾을 수 없습니다.')
            return journal_id
        if journal_id:
            with self.db:
                updated = self.db.execute('UPDATE pc_project_journal SET day=?,title=?,body=?,updated_at=? '
                                          'WHERE id=? AND project_id=?',
                                          (day, title, body, stamp, journal_id, project_id))
                if not updated.rowcount:
                    raise ValueError('저장할 Project 일지를 찾을 수 없습니다.')
            return journal_id
        journal_id = uid()
        with self.db:
            self.db.execute('INSERT INTO pc_project_journal VALUES (?,?,?,?,?,?,?,?)',
                            (journal_id, project_id, day, title, body,
                             json.dumps(list(record_ids)), stamp, stamp))
        return journal_id
