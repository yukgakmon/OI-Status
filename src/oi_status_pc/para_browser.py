# SPDX-License-Identifier: GPL-3.0-only
"""Scoped queries for the PARA graph and project tree."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import combinations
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


@dataclass
class GraphCatalog:
    direct: Counter
    topics: dict
    counts: Counter
    pairs: dict
    evidence: dict
    visible_ids: set
    topic_pairs: dict
    topic_evidence: dict

    def neighbors(self):
        related=defaultdict(dict)
        for (left,right),weight in self.pairs.items():
            related['space',left]['space',right]=weight
            related['space',right]['space',left]=weight
        return related


class ParaBrowser:
    def __init__(self, db):
        self.db = db
        self.context = None

    def graph_catalog(self):
        """Read metadata once per refresh; QGraphics items are made from the summary."""
        direct=Counter()
        topics=defaultdict(Counter)
        counts=Counter()
        evidence=defaultdict(dict)
        pairs=Counter()
        topic_pairs=defaultdict(Counter)
        topic_evidence=defaultdict(dict)
        memberships=defaultdict(set)
        topic_memberships=defaultdict(dict)
        paths={}
        for pid,name in self.db.execute("SELECT project_id,name FROM pc_project_topic"):
            topics[pid][name]=0
        for row in self.db.execute(f"""
            SELECT r.id,r.title,l.para_space_id AS pid,{TOPIC} AS topic,
                CASE WHEN json_valid(s.value) THEN json_extract(s.value,'$.repo_path') END AS repo_path
            FROM para_link l JOIN record r ON r.id=l.record_id
            LEFT JOIN pc_setting s ON s.key='source:' || r.id {TOPIC_JOINS}
            WHERE l.state IN {ACTIVE} AND r.state<>'hidden'
        """):
            path=row['repo_path'] if isinstance(row['repo_path'],str) else None
            if path not in paths:
                paths[path]=self.graph_visible(row)
            if not paths[path]:
                continue
            pid,topic=row['pid'],row['topic']
            counts[pid]+=1
            if topic:
                topics[pid][topic]+=1
                topic_memberships[row['id']][pid]=topic
            else:
                direct[pid]+=1
            memberships[row['id']].add(pid)

        def connect(pair,weight,*ids):
            pairs[pair]+=weight
            samples=evidence[pair]
            for rid in ids:
                if len(samples)<12:
                    samples[rid]=None

        for rid,spaces in memberships.items():
            if len(spaces)>1:
                # A reference shared across many projects has less influence on placement.
                for pair in combinations(sorted(spaces),2) if len(spaces)<=12 else ():
                    connect(pair,1/(len(spaces)-1)**2,rid)
        for a,b in self.db.execute(f"""SELECT from_record_id,to_record_id FROM record_relation
                                             WHERE state IN {ACTIVE}"""):
            a_topics,b_topics=topic_memberships.get(a,{}),topic_memberships.get(b,{})
            for pid in a_topics.keys() & b_topics.keys():
                if a_topics[pid]==b_topics[pid]:
                    continue
                left,right=sorted((a_topics[pid],b_topics[pid]))
                topic_pairs[pid][left,right]+=1
                samples=topic_evidence.setdefault((pid,left,right),{})
                for rid in (a,b):
                    if len(samples)<12:
                        samples[rid]=None
            left_spaces,right_spaces=memberships.get(a,()),memberships.get(b,())
            if len(left_spaces)*len(right_spaces)>144:
                continue
            linked={tuple(sorted((left,right))) for left in left_spaces
                    for right in right_spaces if left!=right}
            if len(linked)<=66:
                for pair in linked:
                    connect(pair,.5,a,b)
        return GraphCatalog(direct,topics,counts,pairs,evidence,set(memberships),topic_pairs,topic_evidence)

    def titles(self, record_ids):
        if not record_ids:
            return {}
        slots=','.join('?' for _ in record_ids)
        return dict(self.db.execute(f"SELECT id,title FROM record WHERE id IN ({slots})",tuple(record_ids)))

    def structure_edges(self):
        return self.db.execute('SELECT parent_id,child_id,relation,reason FROM pc_para_edge ORDER BY relation,parent_id,child_id').fetchall()

    def hierarchy_parents(self, space_id):
        return self.db.execute("""SELECT p.id,p.name FROM pc_para_edge e JOIN para_space p ON p.id=e.parent_id
            WHERE e.child_id=? AND e.relation IN ('project_child','resource_parent')
            AND (CASE WHEN p.kind='Project' AND p.state='closed' THEN 'Archive' ELSE p.kind END)=?
            ORDER BY p.name,p.id""", (space_id,self.kind(space_id))).fetchall()

    def hierarchy_children(self, space_id, limit, offset=0):
        return self.db.execute(f"""SELECT p.id,p.name,(SELECT COUNT(*) FROM para_link l JOIN record r ON r.id=l.record_id
            WHERE l.para_space_id=p.id AND l.state IN {ACTIVE} AND r.state<>'hidden') AS total
            FROM pc_para_edge e JOIN para_space p ON p.id=e.child_id WHERE e.parent_id=?
            AND e.relation IN ('project_child','resource_parent')
            AND (CASE WHEN p.kind='Project' AND p.state='closed' THEN 'Archive' ELSE p.kind END)=?
            ORDER BY p.name,p.id LIMIT ? OFFSET ?""", (space_id,self.kind(space_id),limit,offset)).fetchall()

    def spaces(self, kind, limit, offset=0):
        return self.db.execute(f"""
            SELECT p.id,p.name,(
                SELECT COUNT(*) FROM para_link l JOIN record r ON r.id=l.record_id
                WHERE l.para_space_id=p.id AND l.state IN {ACTIVE} AND r.state<>'hidden'
            ) AS total
            FROM pc_visible_para_space p WHERE (CASE WHEN p.kind='Project' AND p.state='closed' THEN 'Archive' ELSE p.kind END)=?
            AND NOT EXISTS (SELECT 1 FROM pc_para_edge e JOIN para_space parent ON parent.id=e.parent_id
              WHERE e.child_id=p.id AND e.relation IN ('project_child','resource_parent')
              AND (CASE WHEN parent.kind='Project' AND parent.state='closed' THEN 'Archive' ELSE parent.kind END)=
                  (CASE WHEN p.kind='Project' AND p.state='closed' THEN 'Archive' ELSE p.kind END))
            ORDER BY p.name,p.id LIMIT ? OFFSET ?
        """, (kind, limit, offset)).fetchall()

    def graph_spaces(self, kind):
        return self.db.execute("SELECT id,name FROM pc_visible_para_space WHERE (CASE WHEN kind='Project' AND state='closed' THEN 'Archive' ELSE kind END)=? ORDER BY name,id",
                               (kind,)).fetchall()

    def kind(self, space_id):
        row = self.db.execute("SELECT CASE WHEN kind='Project' AND state='closed' THEN 'Archive' ELSE kind END FROM para_space WHERE id=?", (space_id,)).fetchone()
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
