-- SPDX-License-Identifier: GPL-3.0-only
-- Per-file version tree; the Library's Git repository itself stays append-only.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_file_version_node(record_id TEXT PRIMARY KEY REFERENCES record(id), file_item_id TEXT NOT NULL REFERENCES file_item(id), parent_record_id TEXT REFERENCES pc_file_version_node(record_id), created_at TEXT NOT NULL);
CREATE INDEX ix_pc_file_version_tree ON pc_file_version_node(file_item_id,created_at);
CREATE TABLE pc_file_version_cursor(file_item_id TEXT PRIMARY KEY REFERENCES file_item(id), record_id TEXT NOT NULL REFERENCES pc_file_version_node(record_id));
CREATE TABLE pc_file_checkout_pending(file_item_id TEXT PRIMARY KEY REFERENCES file_item(id),path TEXT NOT NULL,from_record TEXT NOT NULL REFERENCES pc_file_version_node(record_id),to_record TEXT NOT NULL REFERENCES pc_file_version_node(record_id),old_sha TEXT NOT NULL,new_sha TEXT NOT NULL);
PRAGMA user_version=18;
COMMIT;
