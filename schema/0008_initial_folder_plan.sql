-- SPDX-License-Identifier: GPL-3.0-only
-- Persist each discovered folder before continuing the first collection scan.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_initial_folder (
    root_id TEXT NOT NULL REFERENCES pc_initial_collection(root_id),
    relative_dir TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('pending', 'planned', 'failed')),
    error TEXT,
    scanned_at TEXT,
    PRIMARY KEY (root_id, relative_dir)
);

CREATE INDEX ix_pc_initial_folder_root_state
    ON pc_initial_folder(root_id, state);

PRAGMA user_version = 8;
COMMIT;
