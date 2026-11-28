BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS runs(
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    configuration_id TEXT NOT NULL,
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
CREATE INDEX IF NOT EXISTS runs_history ON runs(workspace_id, month, created_at, id);
CREATE INDEX IF NOT EXISTS runs_state ON runs(job_state, created_at);

CREATE TABLE IF NOT EXISTS run_results(
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    run_id TEXT NOT NULL UNIQUE,
    normal_json TEXT NOT NULL CHECK(json_valid(normal_json)),
    final_json TEXT CHECK(final_json IS NULL OR json_valid(final_json)),
    validation_json TEXT NOT NULL CHECK(json_valid(validation_json)),
    normal_hash TEXT NOT NULL,
    final_hash TEXT,
    created_at TEXT NOT NULL,
    finalized_at TEXT,
    UNIQUE(workspace_id, id),
    FOREIGN KEY(workspace_id, run_id)
        REFERENCES runs(workspace_id, id) ON DELETE RESTRICT,
    CHECK(
        (final_json IS NULL AND final_hash IS NULL AND finalized_at IS NULL)
        OR (final_json IS NOT NULL AND final_hash IS NOT NULL AND finalized_at IS NOT NULL)
    )
);
INSERT OR IGNORE INTO schema_migrations VALUES (2, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
