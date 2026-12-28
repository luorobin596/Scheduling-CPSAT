ALTER TABLE runs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS runs_workspace_created_idx ON runs(workspace_id, created_at);
CREATE INDEX IF NOT EXISTS runs_created_at_idx ON runs(created_at);
CREATE TABLE IF NOT EXISTS daily_usage_counters (
    day_taipei TEXT PRIMARY KEY,
    guest_runs INTEGER NOT NULL DEFAULT 0 CHECK (guest_runs >= 0),
    updated_at TIMESTAMPTZ NOT NULL
);
CREATE TABLE IF NOT EXISTS solver_dispatch_state (
    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
    last_dispatched_at TIMESTAMPTZ,
    inflight_dispatches INTEGER NOT NULL DEFAULT 0 CHECK (inflight_dispatches >= 0)
);
INSERT INTO solver_dispatch_state(singleton_id) VALUES (1) ON CONFLICT DO NOTHING;
