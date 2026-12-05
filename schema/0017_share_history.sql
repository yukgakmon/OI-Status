-- SPDX-License-Identifier: GPL-3.0-only
-- A single live share folder, with immutable content-addressed history in the Library.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
ALTER TABLE pc_share_revision ADD COLUMN storage_kind TEXT NOT NULL DEFAULT 'legacy_folder' CHECK(storage_kind IN ('legacy_folder','blob'));
ALTER TABLE pc_share_revision ADD COLUMN revision_type TEXT NOT NULL DEFAULT 'publish' CHECK(revision_type IN ('publish','manual'));
CREATE TABLE pc_share_pending(room_id TEXT PRIMARY KEY REFERENCES pc_share_room(id), number INTEGER NOT NULL, stage TEXT NOT NULL, backup TEXT NOT NULL, manifest TEXT NOT NULL, backup_manifest TEXT NOT NULL, had_current INTEGER NOT NULL CHECK(had_current IN (0,1)));
PRAGMA user_version=17;
COMMIT;
