-- SPDX-License-Identifier: GPL-3.0-only
-- Resumable first collection. Folder chunks are private local checkpoints.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_initial_collection (
    root_id TEXT PRIMARY KEY REFERENCES source_root(id),
    state TEXT NOT NULL CHECK (state IN ('planned', 'completed')),
    planned_files INTEGER NOT NULL,
    planned_bytes INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE pc_initial_chunk (
    id TEXT PRIMARY KEY,
    root_id TEXT NOT NULL REFERENCES pc_initial_collection(root_id),
    relative_dir TEXT NOT NULL,
    file_names_json TEXT NOT NULL,
    planned_files INTEGER NOT NULL,
    planned_bytes INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'completed')),
    completed_at TEXT
);

CREATE INDEX ix_pc_initial_chunk_root_state
    ON pc_initial_chunk(root_id, state);

PRAGMA user_version = 5;
COMMIT;
