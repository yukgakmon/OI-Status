# SPDX-License-Identifier: GPL-3.0-only
"""Logical PARA hierarchy and project lifecycle, without moving existing files."""
from datetime import datetime, timedelta, timezone
import sqlite3
from .core import now


class ParaStructure:
    def __init__(self, library):
        self.lib = library
        self.db = library.db

    def connect(self, parent_id, child_id, relation, reason=''):
        """Idempotent relationship creation; the DB rejects cycles and invalid kinds."""
        with self.db:
            try:
                self.db.execute('''INSERT INTO pc_para_edge(parent_id,child_id,relation,reason,created_at)
                    VALUES (?,?,?,?,?) ON CONFLICT(parent_id,child_id,relation) DO NOTHING''',
                    (parent_id, child_id, relation, reason, now()))
            except sqlite3.IntegrityError as exc:
                raise ValueError(str(exc)) from exc

    def disconnect(self, parent_id, child_id, relation):
        with self.db:
            self.db.execute('DELETE FROM pc_para_edge WHERE parent_id=? AND child_id=? AND relation=?',
                            (parent_id, child_id, relation))

    def children(self, space_id, relation='project_child'):
        return self.db.execute('''SELECT p.*, e.relation FROM pc_para_edge e
            JOIN para_space p ON p.id=e.child_id WHERE e.parent_id=? AND e.relation=? ORDER BY p.name,p.id''',
            (space_id, relation)).fetchall()

    def parents(self, space_id, relation='project_child'):
        return self.db.execute('''SELECT p.*, e.relation FROM pc_para_edge e
            JOIN para_space p ON p.id=e.parent_id WHERE e.child_id=? AND e.relation=? ORDER BY p.name,p.id''',
            (space_id, relation)).fetchall()

    def descendants(self, space_id):
        return [r[0] for r in self.db.execute('''WITH RECURSIVE tree(id) AS (
            SELECT ? UNION SELECT e.child_id FROM pc_para_edge e JOIN tree t ON e.parent_id=t.id
            WHERE e.relation='project_child') SELECT id FROM tree''', (space_id,))]

    def lifecycle(self, project_id):
        row = self.db.execute('SELECT * FROM pc_project_lifecycle WHERE project_id=?', (project_id,)).fetchone()
        if row is None:
            raise ValueError('Project 공간을 선택하세요.')
        return row

    def set_status(self, project_id, status):
        """Explicit user decision. Identity, links, versions and recorded paths survive."""
        if status not in ('active','paused','completed','abandoned'):
            raise ValueError('지원하지 않는 프로젝트 상태입니다.')
        self.lifecycle(project_id)
        with self.db:
            self.db.execute('UPDATE pc_project_lifecycle SET status=?, changed_at=? WHERE project_id=? AND status<>?',
                            (status, now(), project_id, status))

    def note_user_activity(self, project_id, occurred_at=None):
        """Only call for verified user activity, never first import or background wiki writes."""
        row = self.lifecycle(project_id)
        occurred_at = occurred_at or now()
        stamp = datetime.fromisoformat(occurred_at.replace('Z','+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('활동 시각에는 시간대가 필요합니다.')
        stamp = stamp.astimezone(timezone.utc).isoformat()
        with self.db:
            old = row['last_user_activity_at']
            if old and datetime.fromisoformat(old.replace('Z','+00:00')) >= datetime.fromisoformat(stamp):
                return
            self.db.execute('UPDATE pc_project_lifecycle SET last_user_activity_at=? WHERE project_id=?', (stamp, project_id))
            # Archived projects require explicit resume; an older import does not reopen one.
            if row['status']=='paused' and (not row['changed_at'] or datetime.fromisoformat(stamp) > datetime.fromisoformat(row['changed_at'].replace('Z','+00:00'))):
                self.db.execute("UPDATE pc_project_lifecycle SET status='active',changed_at=? WHERE project_id=?", (now(), project_id))

    def pause_inactive(self, days=30, at=None):
        """Pause only known-active projects with real observed activity dates."""
        if days < 1:
            raise ValueError('보류 기간은 하루 이상이어야 합니다.')
        cutoff = (at or datetime.now(timezone.utc)) - timedelta(days=days)
        paused = []
        for row in self.db.execute("SELECT * FROM pc_project_lifecycle WHERE status='active' AND (last_user_activity_at IS NOT NULL OR changed_at IS NOT NULL)").fetchall():
            last = max(datetime.fromisoformat(value.replace('Z','+00:00')) for value in (row['last_user_activity_at'],row['changed_at']) if value)
            if last <= cutoff:
                self.set_status(row['project_id'], 'paused')
                paused.append(row['project_id'])
        return paused