-- SPDX-License-Identifier: GPL-3.0-only
-- Selective Resource wiki, evidence and revision history. Existing PARA IDs remain canonical.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_resource_identity (
    resource_id TEXT PRIMARY KEY REFERENCES para_space(id),
    topic_key TEXT NOT NULL UNIQUE
);
CREATE TABLE pc_resource_wiki (
    resource_id TEXT PRIMARY KEY REFERENCES para_space(id),
    revision INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE TABLE pc_resource_entry (
    id TEXT PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES pc_resource_wiki(resource_id),
    entry_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('reference','asset','learning')),
    body TEXT NOT NULL,
    author TEXT NOT NULL CHECK(author IN ('user','ai_agent','ai_suggestion')),
    revision INTEGER NOT NULL DEFAULT 1,
    updated_at TEXT NOT NULL,
    UNIQUE(resource_id,entry_key)
);
CREATE TABLE pc_resource_evidence (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL REFERENCES pc_resource_entry(id),
    revision INTEGER NOT NULL,
    source_key TEXT NOT NULL,
    record_id TEXT REFERENCES record(id),
    work_unit_id TEXT REFERENCES pc_work_unit(id),
    context_id TEXT REFERENCES pc_work_context(id),
    project_id TEXT REFERENCES para_space(id),
    added_at TEXT NOT NULL,
    CHECK(record_id IS NOT NULL OR work_unit_id IS NOT NULL),
    UNIQUE(entry_id,revision,source_key)
);
CREATE INDEX ix_pc_resource_evidence_record ON pc_resource_evidence(record_id);
CREATE INDEX ix_pc_resource_evidence_work ON pc_resource_evidence(work_unit_id);
CREATE TABLE pc_resource_worklog (
    id INTEGER PRIMARY KEY,
    resource_id TEXT NOT NULL REFERENCES pc_resource_wiki(resource_id),
    entry_id TEXT NOT NULL REFERENCES pc_resource_entry(id),
    action TEXT NOT NULL CHECK(action IN ('added','updated','source_added')),
    old_body TEXT,
    new_body TEXT NOT NULL,
    revision INTEGER NOT NULL,
    occurred_at TEXT NOT NULL
);
CREATE INDEX ix_pc_resource_worklog_time ON pc_resource_worklog(resource_id,id);
CREATE TABLE pc_resource_projection (
    resource_id TEXT NOT NULL REFERENCES pc_resource_wiki(resource_id),
    kind TEXT NOT NULL CHECK(kind IN ('wiki','worklog')),
    path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    PRIMARY KEY(resource_id,kind)
);
CREATE TABLE pc_resource_asset (
    resource_id TEXT NOT NULL REFERENCES pc_resource_wiki(resource_id),
    record_id TEXT NOT NULL REFERENCES record(id),
    path TEXT NOT NULL UNIQUE,
    sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY(resource_id,record_id)
);
CREATE TABLE pc_resource_use (
    project_id TEXT NOT NULL REFERENCES para_space(id),
    resource_id TEXT NOT NULL REFERENCES pc_resource_wiki(resource_id),
    record_id TEXT NOT NULL REFERENCES record(id),
    path TEXT NOT NULL UNIQUE,
    created_at TEXT NOT NULL,
    PRIMARY KEY(project_id,resource_id,record_id)
);
PRAGMA user_version=12;
COMMIT;