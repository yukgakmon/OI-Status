-- SPDX-License-Identifier: GPL-3.0-only
-- Logical work products and stable, versioned share rooms.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_work_product_choice(project_id TEXT NOT NULL REFERENCES para_space(id), product_key TEXT NOT NULL, path TEXT NOT NULL, selected_at TEXT NOT NULL, PRIMARY KEY(project_id,product_key));
CREATE TABLE pc_work_product_relation(project_id TEXT NOT NULL REFERENCES para_space(id), source_key TEXT NOT NULL, target_key TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(project_id,source_key));
CREATE TABLE pc_share_room(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES para_space(id), title TEXT NOT NULL, relative_folder TEXT NOT NULL, payload TEXT NOT NULL, updated_at TEXT NOT NULL, UNIQUE(project_id,relative_folder));
CREATE TABLE pc_share_revision(room_id TEXT NOT NULL REFERENCES pc_share_room(id), number INTEGER NOT NULL, relative_folder TEXT NOT NULL, manifest TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(room_id,number));
CREATE TABLE pc_agent_request(id TEXT PRIMARY KEY,project_id TEXT NOT NULL REFERENCES para_space(id), result TEXT NOT NULL, created_at TEXT NOT NULL);
PRAGMA user_version=16;
COMMIT;
