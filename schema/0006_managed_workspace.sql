-- SPDX-License-Identifier: GPL-3.0-only
-- Reviewed placement of captured files into a physical PARA workspace.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_managed_space_path (
    para_space_id TEXT PRIMARY KEY REFERENCES para_space(id),
    relative_path TEXT NOT NULL UNIQUE
);

CREATE TABLE pc_managed_transfer (
    id TEXT PRIMARY KEY,
    source_path TEXT NOT NULL,
    target_path TEXT NOT NULL UNIQUE,
    source_root_id TEXT NOT NULL REFERENCES source_root(id),
    target_root_id TEXT NOT NULL REFERENCES source_root(id),
    file_item_id TEXT NOT NULL REFERENCES file_item(id),
    target_file_item_id TEXT,
    record_id TEXT NOT NULL REFERENCES record(id),
    para_space_id TEXT NOT NULL REFERENCES para_space(id),
    mode TEXT NOT NULL CHECK (mode IN ('move', 'copy')),
    expected_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('ready', 'copying', 'completed', 'held', 'failed', 'reverted')),
    error TEXT,
    created_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE INDEX ix_pc_managed_transfer_state ON pc_managed_transfer(state);

CREATE TABLE pc_managed_copy_origin (
    target_file_item_id TEXT PRIMARY KEY REFERENCES file_item(id),
    source_file_item_id TEXT NOT NULL REFERENCES file_item(id),
    source_record_id TEXT NOT NULL REFERENCES record(id),
    para_space_id TEXT NOT NULL REFERENCES para_space(id),
    created_at TEXT NOT NULL
);

PRAGMA user_version = 6;
COMMIT;
