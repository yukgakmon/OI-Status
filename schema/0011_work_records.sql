-- SPDX-License-Identifier: GPL-3.0-only
-- Meaningful work units, immutable context observations and bounded Supporter prompts.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_work_unit (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES para_space(id),
    source_key TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('capture','planning','manual','agent')),
    title TEXT NOT NULL,
    observed_at TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(project_id,source_key), UNIQUE(id,project_id)
);
CREATE INDEX ix_pc_work_unit_project_time ON pc_work_unit(project_id,observed_at DESC);
CREATE TABLE pc_work_unit_record (
    unit_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    record_id TEXT NOT NULL REFERENCES record(id),
    linked_at TEXT NOT NULL,
    PRIMARY KEY(unit_id,record_id), UNIQUE(project_id,record_id),
    FOREIGN KEY(unit_id,project_id) REFERENCES pc_work_unit(id,project_id) ON DELETE CASCADE
);
CREATE INDEX ix_pc_work_unit_record_record ON pc_work_unit_record(record_id);
CREATE TABLE pc_work_context (
    id TEXT PRIMARY KEY,
    unit_id TEXT NOT NULL REFERENCES pc_work_unit(id) ON DELETE CASCADE,
    kind TEXT NOT NULL CHECK(kind IN ('intent','decision','reason','feedback','result','learning','next_action','observation','task_state')),
    body TEXT NOT NULL,
    author TEXT NOT NULL CHECK(author IN ('user','ai_agent','ai_suggestion')),
    source_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    UNIQUE(unit_id,kind,author,source_id)
);
CREATE TABLE pc_work_unit_task (
    unit_id TEXT NOT NULL REFERENCES pc_work_unit(id) ON DELETE CASCADE,
    task_id TEXT NOT NULL REFERENCES pc_project_task(id),
    PRIMARY KEY(unit_id,task_id)
);
CREATE TABLE pc_work_question (
    question_id TEXT PRIMARY KEY REFERENCES context_question(id) ON DELETE CASCADE,
    unit_id TEXT REFERENCES pc_work_unit(id) ON DELETE CASCADE,
    project_id TEXT REFERENCES para_space(id),
    scope_key TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('active','answered','dismissed','superseded')),
    updated_at TEXT NOT NULL
);
CREATE INDEX ix_pc_work_question_visible ON pc_work_question(project_id,status,updated_at DESC);
CREATE INDEX ix_pc_work_question_scope ON pc_work_question(project_id,scope_key,status);
PRAGMA user_version=11;
COMMIT;