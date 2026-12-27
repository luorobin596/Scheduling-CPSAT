BEGIN IMMEDIATE;
ALTER TABLE runs ADD COLUMN heartbeat_at TEXT;
CREATE INDEX runs_workspace_created_idx ON runs(workspace_id, created_at);
CREATE INDEX runs_created_at_idx ON runs(created_at);
CREATE TABLE daily_usage_counters (
    day_taipei TEXT PRIMARY KEY,
    guest_runs INTEGER NOT NULL DEFAULT 0 CHECK (guest_runs >= 0),
    updated_at TEXT NOT NULL
);
CREATE TABLE solver_dispatch_state (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    last_dispatched_at TEXT,
    inflight_dispatches INTEGER NOT NULL DEFAULT 0 CHECK (inflight_dispatches >= 0)
);
INSERT INTO solver_dispatch_state(singleton_id) VALUES (1);
INSERT INTO schema_migrations VALUES (7, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
