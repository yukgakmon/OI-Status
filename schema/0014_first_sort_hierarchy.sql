-- SPDX-License-Identifier: GPL-3.0-only
-- Durable first-sort proposals are separate from active PARA links until review.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_first_sort_run (
 id TEXT PRIMARY KEY,
 mode TEXT NOT NULL CHECK(mode IN ('initial','resort')),
 state TEXT NOT NULL CHECK(state IN ('inventory','classify','reconcile','review','published','discarded')),
 created_at TEXT NOT NULL,
 inventory_json TEXT NOT NULL,
 candidates_json TEXT NOT NULL DEFAULT '[]',
 plan_json TEXT,
 remainder_json TEXT NOT NULL DEFAULT '[]',
 error TEXT
);
CREATE UNIQUE INDEX ix_pc_first_sort_open ON pc_first_sort_run((1)) WHERE state IN ('inventory','classify','reconcile','review');
CREATE TABLE pc_first_sort_batch (
 run_id TEXT NOT NULL REFERENCES pc_first_sort_run(id),
 seq INTEGER NOT NULL,
 batch_json TEXT NOT NULL,
 result_json TEXT,
 PRIMARY KEY(run_id,seq)
);
CREATE TABLE pc_first_sort_metadata (
 run_id TEXT NOT NULL REFERENCES pc_first_sort_run(id),
 seq INTEGER NOT NULL,
 result_json TEXT NOT NULL,
 PRIMARY KEY(run_id,seq)
);
-- Old unconfirmed AI spaces that lost every link in explicit re-sort are not Archive.
-- Keep their IDs/history. They reappear if a real relationship is restored.
CREATE VIEW pc_visible_para_space AS
SELECT p.* FROM para_space p
WHERE NOT (p.state='proposed' AND p.created_by='ai' AND
    NOT EXISTS(SELECT 1 FROM para_link l WHERE l.para_space_id=p.id AND l.state IN ('proposed','confirmed')) AND
    NOT EXISTS(SELECT 1 FROM pc_para_edge e WHERE e.parent_id=p.id OR e.child_id=p.id) AND
    NOT EXISTS(SELECT 1 FROM pc_resource_entry e WHERE e.resource_id=p.id) AND
    NOT EXISTS(SELECT 1 FROM pc_project_profile f WHERE f.project_id=p.id));
PRAGMA user_version=14;
COMMIT;
