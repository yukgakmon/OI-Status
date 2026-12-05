-- SPDX-License-Identifier: GPL-3.0-only
-- Preserve a baseline and subsequent changes to PARA links for timeline playback.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

-- On a fresh Library this table would otherwise be created after migrations.
CREATE TABLE IF NOT EXISTS pc_pending (
    record_id TEXT PRIMARY KEY, state TEXT NOT NULL DEFAULT 'pending', error TEXT
);

CREATE TABLE pc_para_history_baseline (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    occurred_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    first_sort_complete INTEGER NOT NULL DEFAULT 0 CHECK (first_sort_complete IN (0,1))
);

ALTER TABLE para_link ADD COLUMN history_initial_at TEXT;

-- Keep IDs in the history even if the corresponding live row is deleted later.
CREATE TABLE pc_para_link_event (
    id INTEGER PRIMARY KEY,
    link_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    para_space_id TEXT NOT NULL,
    occurred_at TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('baseline','added','state_changed','removed')),
    state TEXT NOT NULL CHECK (state IN ('proposed','confirmed','rejected'))
);

INSERT INTO pc_para_history_baseline(id,first_sort_complete)
SELECT 1, NOT EXISTS (
    SELECT 1 FROM pc_pending p
    JOIN record r ON r.id = p.record_id AND r.state <> 'hidden'
    JOIN record_evidence re ON re.record_id = p.record_id
    JOIN activity_event e ON e.id = re.activity_event_id
    WHERE p.state IN ('baseline','failed','policy_skipped') AND e.kind = 'manual'
)
WHERE EXISTS (SELECT 1 FROM para_link);

INSERT INTO pc_para_link_event(link_id,record_id,para_space_id,occurred_at,kind,state)
SELECT l.id,l.record_id,l.para_space_id,b.occurred_at,'baseline',l.state
FROM para_link l CROSS JOIN pc_para_history_baseline b;

CREATE INDEX ix_pc_para_link_event_time ON pc_para_link_event(occurred_at,id);
CREATE INDEX ix_pc_para_link_event_link ON pc_para_link_event(link_id,id);

-- All writers, including manually edited and AI-created links, use the same log.
CREATE TRIGGER pc_para_link_event_insert AFTER INSERT ON para_link
BEGIN
    INSERT INTO pc_para_link_event(link_id,record_id,para_space_id,occurred_at,kind,state)
    VALUES (NEW.id,NEW.record_id,NEW.para_space_id,
            COALESCE(NEW.history_initial_at,strftime('%Y-%m-%dT%H:%M:%fZ','now')),
            CASE WHEN NEW.history_initial_at IS NULL THEN 'added' ELSE 'baseline' END,NEW.state);
END;

CREATE TRIGGER pc_para_link_event_state AFTER UPDATE OF state ON para_link
WHEN OLD.state IS NOT NEW.state
BEGIN
    INSERT INTO pc_para_link_event(link_id,record_id,para_space_id,occurred_at,kind,state)
    VALUES (NEW.id,NEW.record_id,NEW.para_space_id,
            strftime('%Y-%m-%dT%H:%M:%fZ','now'),'state_changed',NEW.state);
END;

CREATE TRIGGER pc_para_link_event_delete AFTER DELETE ON para_link
BEGIN
    INSERT INTO pc_para_link_event(link_id,record_id,para_space_id,occurred_at,kind,state)
    VALUES (OLD.id,OLD.record_id,OLD.para_space_id,
            strftime('%Y-%m-%dT%H:%M:%fZ','now'),'removed',OLD.state);
END;

PRAGMA user_version = 9;
COMMIT;
