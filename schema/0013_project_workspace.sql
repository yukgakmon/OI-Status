-- SPDX-License-Identifier: GPL-3.0-only
-- Project workspace: confirmed intent, template and explicit sourced outcomes.
PRAGMA foreign_keys=ON;
BEGIN TRANSACTION;
CREATE TABLE pc_project_profile (
 project_id TEXT PRIMARY KEY REFERENCES para_space(id),
 intent TEXT NOT NULL,
 template TEXT NOT NULL,
 confirmed_at TEXT NOT NULL,
 folder_plan_json TEXT NOT NULL DEFAULT '[]'
);
CREATE TABLE pc_project_measurement (
 id TEXT PRIMARY KEY,
 project_id TEXT NOT NULL REFERENCES para_space(id),
 label TEXT NOT NULL,
 value TEXT NOT NULL,
 unit TEXT NOT NULL DEFAULT '',
 measured_on TEXT NOT NULL,
 evidence_path TEXT,
 evidence_sha TEXT,
 work_unit_id TEXT NOT NULL REFERENCES pc_work_unit(id),
 created_at TEXT NOT NULL
);
CREATE INDEX ix_pc_project_measurement_project ON pc_project_measurement(project_id, measured_on);
CREATE TABLE pc_project_context_artifact (
 id TEXT PRIMARY KEY,
 unit_id TEXT NOT NULL REFERENCES pc_work_unit(id),
 path TEXT NOT NULL,
 sha256 TEXT NOT NULL,
 created_at TEXT NOT NULL,
 UNIQUE(unit_id,path,sha256)
);
PRAGMA user_version=13;
COMMIT;
