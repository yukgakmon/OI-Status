-- SPDX-License-Identifier: GPL-3.0-only
-- Select a meaningful record element before asking one optional contextual question.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
ALTER TABLE pc_work_question ADD COLUMN target_kind TEXT NOT NULL DEFAULT 'observation'
  CHECK(target_kind IN ('intent','decision','reason','feedback','result','learning','next_action','observation'));
ALTER TABLE pc_work_question ADD COLUMN benefit TEXT NOT NULL DEFAULT '';
ALTER TABLE pc_work_question ADD COLUMN resource_topic TEXT NOT NULL DEFAULT '';
CREATE TABLE pc_work_review (
    unit_id TEXT PRIMARY KEY REFERENCES pc_work_unit(id) ON DELETE CASCADE,
    selected_elements TEXT NOT NULL,
    title TEXT NOT NULL,
    known_summary TEXT NOT NULL,
    target_kind TEXT NOT NULL,
    rationale TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
PRAGMA user_version=15;
COMMIT;
