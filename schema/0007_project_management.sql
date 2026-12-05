-- SPDX-License-Identifier: GPL-3.0-only
-- Project workspace actions, optional tasks, and project-scoped journals.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_project_task (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES para_space(id),
    title TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'done')),
    created_at TEXT NOT NULL,
    completed_at TEXT
);
CREATE INDEX ix_pc_project_task_project_state ON pc_project_task(project_id, state, created_at);

CREATE TABLE pc_project_journal (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES para_space(id),
    day TEXT NOT NULL,
    title TEXT NOT NULL,
    body TEXT NOT NULL,
    record_ids_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX ix_pc_project_journal_project_day ON pc_project_journal(project_id, day DESC);

CREATE TABLE pc_project_import (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES para_space(id),
    source_path TEXT NOT NULL,
    target_path TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('copy', 'move')),
    sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('copied', 'moved')),
    created_at TEXT NOT NULL
);

PRAGMA user_version = 7;
COMMIT;
