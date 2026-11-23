"""Scoped queries for the PARA graph and project tree."""
from pathlib import PurePosixPath

from .ai_input_policy import build_context, classify


KINDS = {
    'Project': '#a99beb',
    'Area': '#81adca',
    'Recource': '#d4ad7e',
    'Archive': '#9a96a6',
}
ACTIVE = "('confirmed','proposed')"
TOPIC = "COALESCE(NULLIF(o.name,''),NULLIF(t.name,''))"
TOPIC_JOINS = """
    LEFT JOIN pc_topic t ON t.record_id=l.record_id
    LEFT JOIN pc_project_record_topic o ON o.project_id=l.para_space_id AND o.record_id=l.record_id
"""
TREE_ONLY_REASONS = {
    'ide_configuration_review', 'unity_asset_meta_keep_with_asset',
    'personal_ide_state_candidate', 'secret_or_credential_candidate',
}


class ParaBrowser:
    def __init__(self, db):
        self.db = db
        self.context = None

    def spaces(self, kind, limit, offset=0):
        return self.db.execute(f"""
            SELECT p.id,p.name,(
                SELECT COUNT(*) FROM para_link l JOIN record r ON r.id=l.record_id
                WHERE l.para_space_id=p.id AND l.state IN {ACTIVE} AND r.state<>'hidden'
            ) AS total
            FROM para_space p WHERE p.kind=? ORDER BY p.name,p.id LIMIT ? OFFSET ?
        """, (kind, limit, offset)).fetchall()

    def kind(self, space_id):
        row = self.db.execute('SELECT kind FROM para_space WHERE id=?', (space_id,)).fetchone()
        return row[0] if row else None

    def topics(self, space_id, limit, offset=0):
        return self.db.execute(f"""
            WITH assigned AS (
                SELECT {TOPIC} AS name FROM para_link l JOIN record r ON r.id=l.record_id
                {TOPIC_JOINS}
                WHERE l.para_space_id=? AND l.state IN {ACTIVE} AND r.state<>'hidden'
            )
            SELECT name,SUM(total) AS total FROM (
                SELECT name,COUNT(*) AS total FROM assigned WHERE name IS NOT NULL GROUP BY name
                UNION ALL
                SELECT name,0 FROM pc_project_topic WHERE project_id=?
            ) GROUP BY name ORDER BY name LIMIT ? OFFSET ?
        """, (space_id, space_id, limit, offset)).fetchall()

    def pending_count(self):
        return self.db.execute(f"""
            SELECT COUNT(*) FROM record r WHERE r.state<>'hidden'
            AND NOT EXISTS (SELECT 1 FROM para_link l WHERE l.record_id=r.id AND l.state IN {ACTIVE})
        """).fetchone()[0]

    def records(self, scope, limit=-1, offset=0):
        path = "CASE WHEN json_valid(s.value) THEN json_extract(s.value,'$.repo_path') END"
        source = "LEFT JOIN pc_setting s ON s.key='source:' || r.id"
        fields = f"r.id,r.title,{path} AS repo_path"
        if scope[0] == 'pending':
            return self.db.execute(f"""
                SELECT {fields},'PARA 연결 대기' AS reason,'confirmed' AS state
                FROM record r {source} WHERE r.state<>'hidden'
                AND NOT EXISTS (SELECT 1 FROM para_link l WHERE l.record_id=r.id AND l.state IN {ACTIVE})
                ORDER BY r.title,r.id LIMIT ? OFFSET ?
            """, (limit, offset))
        return self.db.execute(f"""
            SELECT {fields},COALESCE(l.reason,'관련 기록') AS reason,l.state
            FROM para_link l JOIN record r ON r.id=l.record_id
            {source} {TOPIC_JOINS}
            WHERE l.para_space_id=? AND l.state IN {ACTIVE} AND r.state<>'hidden'
            AND {TOPIC} IS ?
            ORDER BY r.title,r.id LIMIT ? OFFSET ?
        """, (scope[1], scope[2] if scope[0] == 'topic' else None, limit, offset))

    def record_scopes(self, record_id):
        return self.db.execute(f"""
            SELECT p.id,p.name,{TOPIC} AS topic FROM para_link l
            JOIN para_space p ON p.id=l.para_space_id {TOPIC_JOINS}
            WHERE l.record_id=? AND l.state IN {ACTIVE} ORDER BY p.name,p.id
        """, (record_id,)).fetchall()

    def visible_relations(self, record_ids):
        if len(record_ids)<2:
            return []
        slots=','.join('?' for _ in record_ids)
        return self.db.execute(f"""
            SELECT from_record_id,to_record_id,reason,state FROM record_relation
            WHERE from_record_id IN ({slots}) AND to_record_id IN ({slots}) AND state IN {ACTIVE}
        """, (*record_ids,*record_ids))

    def graph_visible(self, row):
        repo_path = row['repo_path']
        if not isinstance(repo_path, str) or '/' not in repo_path:
            return True
        root_id, relative_path = repo_path.split('/', 1)
        if not relative_path:
            return True
        if self.context is None:
            self.context = build_context([
                {'root_id': root, 'relative_path': path.split('/', 1)[1]}
                for root, path in self.db.execute("""
                    SELECT root_id,repo_path FROM pc_snapshot WHERE
                    lower(repo_path) LIKE '%/projectsettings/projectversion.txt'
                    OR lower(repo_path) LIKE '%.sln' OR lower(repo_path) LIKE '%.vcxproj'
                """) if path and '/' in path
            ])
        decision = classify(dict(root_id=root_id, relative_path=relative_path,
                                 record_id=row['id'], size_bytes=0), self.context)
        parts = tuple(part.casefold() for part in PurePosixPath(relative_path).parts)
        unity_settings = parts[-2:] in {
            ('projectsettings','projectversion.txt'), ('projectsettings','projectsettings.asset'),
            ('projectsettings','editorbuildsettings.asset'), ('projectsettings','tagmanager.asset'),
            ('projectsettings','qualitysettings.asset'), ('packages','packages-lock.json'),
        } and (root_id, parts[:-2]) in self.context['unity_roots']
        return (decision['ai_input_action'] != 'summary_only'
                and decision['reason'] not in TREE_ONLY_REASONS and not unity_settings)
