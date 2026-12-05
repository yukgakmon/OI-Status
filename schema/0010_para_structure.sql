-- SPDX-License-Identifier: GPL-3.0-only
-- Logical PARA hierarchy and Project lifecycle. Keep legacy space IDs and kind values.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_para_edge (
    parent_id TEXT NOT NULL REFERENCES para_space(id) ON DELETE CASCADE,
    child_id TEXT NOT NULL REFERENCES para_space(id) ON DELETE CASCADE,
    relation TEXT NOT NULL CHECK(relation IN ('project_child','resource_parent','resource_reference')),
    reason TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    PRIMARY KEY(parent_id, child_id, relation),
    CHECK(parent_id <> child_id)
);
CREATE UNIQUE INDEX ix_pc_para_edge_project_parent ON pc_para_edge(child_id) WHERE relation='project_child';
CREATE INDEX ix_pc_para_edge_child ON pc_para_edge(child_id, relation);

CREATE TRIGGER pc_para_edge_validate BEFORE INSERT ON pc_para_edge
BEGIN
    SELECT RAISE(ABORT,'invalid PARA relationship') WHERE NOT EXISTS (
        SELECT 1 FROM para_space p, para_space c WHERE p.id=NEW.parent_id AND c.id=NEW.child_id AND (
            (NEW.relation='project_child' AND p.kind='Project' AND c.kind='Project') OR
            (NEW.relation='resource_parent' AND p.kind='Recource' AND c.kind='Recource') OR
            (NEW.relation='resource_reference' AND p.kind IN ('Project','Area','Archive') AND c.kind='Recource')
        ));
    SELECT RAISE(ABORT,'cyclic PARA hierarchy') WHERE NEW.relation IN ('project_child','resource_parent') AND EXISTS (
        WITH RECURSIVE descend(id) AS (
            SELECT NEW.child_id UNION
            SELECT e.child_id FROM pc_para_edge e JOIN descend d ON e.parent_id=d.id WHERE e.relation=NEW.relation
        ) SELECT 1 FROM descend WHERE id=NEW.parent_id
    );
END;
CREATE TRIGGER pc_para_edge_no_rewrite BEFORE UPDATE OF parent_id,child_id,relation ON pc_para_edge
BEGIN SELECT RAISE(ABORT,'replace PARA edge instead of rewriting identity'); END;

CREATE TABLE pc_project_lifecycle (
    project_id TEXT PRIMARY KEY REFERENCES para_space(id) ON DELETE CASCADE,
    status TEXT NOT NULL CHECK(status IN ('active','paused','completed','abandoned','unknown')),
    changed_at TEXT,
    last_user_activity_at TEXT
);
-- Older captured file dates and statuses are not invented. Closed legacy projects retain an unknown outcome.
INSERT INTO pc_project_lifecycle(project_id,status)
SELECT id,CASE WHEN state='active' AND created_by='user' THEN 'active' ELSE 'unknown' END
FROM para_space WHERE kind='Project';

CREATE TABLE pc_para_structure_event (
    id INTEGER PRIMARY KEY,
    space_id TEXT NOT NULL,
    related_space_id TEXT,
    action TEXT NOT NULL CHECK(action IN ('edge_added','edge_removed','status_changed')),
    detail TEXT NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX ix_pc_para_structure_event_space ON pc_para_structure_event(space_id, id);
CREATE TRIGGER pc_para_edge_added AFTER INSERT ON pc_para_edge BEGIN
    INSERT INTO pc_para_structure_event(space_id,related_space_id,action,detail,occurred_at)
    VALUES(NEW.parent_id,NEW.child_id,'edge_added',NEW.relation,NEW.created_at);
END;
CREATE TRIGGER pc_para_edge_removed AFTER DELETE ON pc_para_edge BEGIN
    INSERT INTO pc_para_structure_event(space_id,related_space_id,action,detail,occurred_at)
    VALUES(OLD.parent_id,OLD.child_id,'edge_removed',OLD.relation,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
END;
CREATE TRIGGER pc_project_lifecycle_insert AFTER INSERT ON para_space WHEN NEW.kind='Project' BEGIN
    INSERT INTO pc_project_lifecycle(project_id,status,changed_at)
    VALUES(NEW.id,CASE WHEN NEW.state='active' AND NEW.created_by='user' THEN 'active' ELSE 'unknown' END,
    strftime('%Y-%m-%dT%H:%M:%fZ','now'));
END;
CREATE TRIGGER pc_project_lifecycle_change AFTER UPDATE OF status ON pc_project_lifecycle
WHEN OLD.status <> NEW.status BEGIN
    UPDATE para_space SET state=CASE WHEN NEW.status IN ('completed','abandoned') THEN 'closed' ELSE 'active' END,
    revision=revision+1 WHERE id=NEW.project_id;
    INSERT INTO pc_para_structure_event(space_id,action,detail,occurred_at)
    VALUES(NEW.project_id,'status_changed',OLD.status || ' -> ' || NEW.status,COALESCE(NEW.changed_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')));
END;

PRAGMA user_version=10;
COMMIT;