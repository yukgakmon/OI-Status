-- SPDX-License-Identifier: GPL-3.0-only
-- Durable local capture jobs. Staged bytes stay in the private Library folder.
PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE pc_capture_batch (
    id TEXT PRIMARY KEY,
    trigger_kind TEXT NOT NULL CHECK (trigger_kind IN ('initial', 'startup', 'manual')),
    state TEXT NOT NULL CHECK (state IN ('collecting', 'committed', 'completed')),
    commit_oid TEXT,
    baseline_roots_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE pc_capture_job (
    id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL REFERENCES pc_capture_batch(id),
    payload_json TEXT NOT NULL,
    stage_path TEXT NOT NULL,
    sha256 TEXT NOT NULL CHECK (length(sha256) = 64)
);

CREATE INDEX ix_pc_capture_job_batch ON pc_capture_job(batch_id);
CREATE INDEX ix_pc_capture_batch_state ON pc_capture_batch(state);

PRAGMA user_version = 4;
COMMIT;
