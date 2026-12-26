BEGIN IMMEDIATE;
CREATE UNIQUE INDEX IF NOT EXISTS runs_one_active_per_workspace
    ON runs(workspace_id)
    WHERE job_state IN ('QUEUED', 'RUNNING');
INSERT OR IGNORE INTO schema_migrations VALUES (6, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
