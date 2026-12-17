PRAGMA foreign_keys = OFF;
BEGIN IMMEDIATE;

CREATE TABLE workspaces_v4(
    id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('LOCAL', 'ACCOUNT')),
    created_at TEXT NOT NULL
);
INSERT INTO workspaces_v4(id, kind, created_at)
SELECT id, kind, created_at FROM workspaces;
DROP TABLE workspaces;
ALTER TABLE workspaces_v4 RENAME TO workspaces;

CREATE TABLE runs_v4(
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    configuration_id TEXT,
    month TEXT NOT NULL,
    mode TEXT NOT NULL CHECK(mode='COMFORT'),
    input_json TEXT NOT NULL CHECK(json_valid(input_json)),
    input_hash TEXT NOT NULL,
    seed INTEGER NOT NULL,
    budget_ms INTEGER NOT NULL CHECK(budget_ms>0),
    job_state TEXT NOT NULL CHECK(job_state IN ('QUEUED','RUNNING','COMPLETED','FAILED','INTERRUPTED')),
    outcome TEXT CHECK(outcome IS NULL OR outcome IN ('SOLVED','NO_SOLUTION_FOUND','INFEASIBLE','INVALID_INPUT','MODEL_ERROR','INTERNAL_ERROR')),
    progress_json TEXT NOT NULL CHECK(json_valid(progress_json)),
    created_at TEXT NOT NULL,
    started_at TEXT,
    finished_at TEXT,
    error_json TEXT CHECK(error_json IS NULL OR json_valid(error_json)),
    UNIQUE(workspace_id, id),
    FOREIGN KEY(workspace_id, month, configuration_id)
        REFERENCES configuration_versions(workspace_id, month, id) ON DELETE RESTRICT,
    CHECK(job_state != 'COMPLETED' OR (outcome IS NOT NULL AND finished_at IS NOT NULL)),
    CHECK(outcome != 'SOLVED' OR job_state = 'COMPLETED'),
    CHECK(job_state NOT IN ('QUEUED','RUNNING') OR (outcome IS NULL AND finished_at IS NULL))
);
INSERT INTO runs_v4(
    id, workspace_id, configuration_id, month, mode,
    input_json, input_hash, seed, budget_ms,
    job_state, outcome, progress_json,
    created_at, started_at, finished_at, error_json
)
SELECT
    id, workspace_id, configuration_id, month, mode,
    input_json, input_hash, seed, budget_ms,
    job_state, outcome, progress_json,
    created_at, started_at, finished_at, error_json
FROM runs;
DROP TABLE runs;
ALTER TABLE runs_v4 RENAME TO runs;
CREATE INDEX IF NOT EXISTS runs_history ON runs(workspace_id, month, created_at, id);
CREATE INDEX IF NOT EXISTS runs_state ON runs(job_state, created_at);

CREATE TABLE IF NOT EXISTS users(
    id TEXT PRIMARY KEY NOT NULL,
    google_sub TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    name TEXT,
    picture_url TEXT,
    workspace_id TEXT NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions(
    id TEXT PRIMARY KEY NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS auth_sessions_user ON auth_sessions(user_id, expires_at);

CREATE TABLE IF NOT EXISTS clinic_settings(
    workspace_id TEXT PRIMARY KEY NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    schema_version INTEGER NOT NULL,
    policy_version TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK(json_valid(content_json)),
    content_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS monthly_leaves(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    month TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK(json_valid(content_json)),
    content_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id, month)
);

INSERT OR IGNORE INTO schema_migrations VALUES (4, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
PRAGMA foreign_keys = ON;
