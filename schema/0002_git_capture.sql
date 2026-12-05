-- SPDX-License-Identifier: GPL-3.0-only
-- OI Status local Library schema, version 2.
-- Links private Git commits to observed file events. Apply after 0001.
-- Raw user files and the private Git repository remain outside this database.

PRAGMA foreign_keys = ON;
BEGIN TRANSACTION;

CREATE TABLE git_capture (
    id TEXT PRIMARY KEY,
    device_id TEXT NOT NULL REFERENCES device(id),
    trigger_kind TEXT NOT NULL CHECK (trigger_kind IN ('initial', 'startup', 'manual')),
    previous_commit_oid TEXT,
    commit_oid TEXT UNIQUE,
    state TEXT NOT NULL CHECK (state IN ('pending', 'committed', 'failed')),
    started_at TEXT NOT NULL,
    finished_at TEXT,
    error_code TEXT,
    CHECK (state <> 'committed' OR (commit_oid IS NOT NULL AND finished_at IS NOT NULL))
);

CREATE TABLE git_capture_event (
    git_capture_id TEXT NOT NULL REFERENCES git_capture(id),
    activity_event_id TEXT NOT NULL UNIQUE REFERENCES activity_event(id),
    repo_path TEXT NOT NULL,
    PRIMARY KEY (git_capture_id, activity_event_id)
);

CREATE INDEX ix_git_capture_device_time ON git_capture(device_id, started_at);

PRAGMA user_version = 2;
COMMIT;
