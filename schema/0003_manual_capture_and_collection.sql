-- SPDX-License-Identifier: GPL-3.0-only
-- OI Status local Library schema, version 3.
-- Tracks optional collection roots and deferred PARA processing of captures.
-- Apply after 0001 and 0002.

PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

ALTER TABLE source_root ADD COLUMN is_collection_root INTEGER NOT NULL DEFAULT 0
    CHECK (is_collection_root IN (0, 1));

ALTER TABLE git_capture ADD COLUMN ai_summary TEXT;
ALTER TABLE git_capture ADD COLUMN ai_summary_state TEXT NOT NULL DEFAULT 'pending'
    CHECK (ai_summary_state IN ('pending', 'ready', 'failed'));
ALTER TABLE git_capture ADD COLUMN para_state TEXT NOT NULL DEFAULT 'pending'
    CHECK (para_state IN ('pending', 'processing', 'completed', 'failed', 'not_applicable'));
ALTER TABLE git_capture ADD COLUMN para_processed_at TEXT;

CREATE INDEX ix_git_capture_pending_para
    ON git_capture(para_state, started_at);

PRAGMA user_version = 3;
COMMIT;
