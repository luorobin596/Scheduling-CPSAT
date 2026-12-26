-- Initial PostgreSQL schema mapping SQLite v1..v4 + deliveries.seq + single active run per workspace.
-- Snapshot/configuration JSON columns strictly use TEXT (never JSONB) to preserve bit-for-bit Canonical SHA-256.

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('LOCAL', 'ACCOUNT')),
    created_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS staff_registry (
    staff_id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    employee_number INTEGER NOT NULL CHECK (employee_number > 0),
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (workspace_id, staff_id),
    UNIQUE (workspace_id, employee_number)
);

CREATE TABLE IF NOT EXISTS configuration_versions (
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    month TEXT NOT NULL,
    schema_version INTEGER NOT NULL,
    policy_version TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK (content_json::json IS NOT NULL),
    content_hash TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    UNIQUE (workspace_id, id),
    UNIQUE (workspace_id, month, id)
);
CREATE INDEX IF NOT EXISTS configuration_history
    ON configuration_versions (workspace_id, month, created_at, id);

CREATE TABLE IF NOT EXISTS configuration_heads (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    month TEXT NOT NULL,
    configuration_id TEXT NOT NULL,
    PRIMARY KEY (workspace_id, month),
    FOREIGN KEY (workspace_id, month, configuration_id)
        REFERENCES configuration_versions (workspace_id, month, id) ON DELETE RESTRICT
);

CREATE TABLE IF NOT EXISTS idempotency_requests (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    operation TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    response_status INTEGER NOT NULL,
    response_json TEXT NOT NULL CHECK (response_json::json IS NOT NULL),
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (workspace_id, operation, request_key)
);

CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    configuration_id TEXT,
    month TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode = 'COMFORT'),
    input_json TEXT NOT NULL CHECK (input_json::json IS NOT NULL),
    input_hash TEXT NOT NULL,
    seed INTEGER NOT NULL,
    budget_ms INTEGER NOT NULL CHECK (budget_ms > 0),
    job_state TEXT NOT NULL CHECK (job_state IN ('QUEUED', 'RUNNING', 'COMPLETED', 'FAILED', 'INTERRUPTED')),
    outcome TEXT CHECK (
        outcome IS NULL
        OR outcome IN ('SOLVED', 'NO_SOLUTION_FOUND', 'INFEASIBLE', 'INVALID_INPUT', 'MODEL_ERROR', 'INTERNAL_ERROR')
    ),
    progress_json TEXT NOT NULL CHECK (progress_json::json IS NOT NULL),
    created_at TIMESTAMPTZ NOT NULL,
    started_at TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    error_json TEXT CHECK (error_json IS NULL OR error_json::json IS NOT NULL),
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, month, configuration_id)
        REFERENCES configuration_versions (workspace_id, month, id) ON DELETE RESTRICT,
    CHECK (job_state != 'COMPLETED' OR (outcome IS NOT NULL AND finished_at IS NOT NULL)),
    CHECK (outcome IS NULL OR outcome != 'SOLVED' OR job_state = 'COMPLETED'),
    CHECK (job_state NOT IN ('QUEUED', 'RUNNING') OR (outcome IS NULL AND finished_at IS NULL))
);
CREATE INDEX IF NOT EXISTS runs_history
    ON runs (workspace_id, month, created_at, id);
CREATE INDEX IF NOT EXISTS runs_state
    ON runs (job_state, created_at);
CREATE UNIQUE INDEX IF NOT EXISTS runs_one_active_per_workspace
    ON runs (workspace_id)
    WHERE job_state IN ('QUEUED', 'RUNNING');

CREATE TABLE IF NOT EXISTS run_results (
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    run_id TEXT NOT NULL UNIQUE,
    normal_json TEXT NOT NULL CHECK (normal_json::json IS NOT NULL),
    final_json TEXT CHECK (final_json IS NULL OR final_json::json IS NOT NULL),
    validation_json TEXT NOT NULL CHECK (validation_json::json IS NOT NULL),
    normal_hash TEXT NOT NULL,
    final_hash TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    finalized_at TIMESTAMPTZ,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, run_id)
        REFERENCES runs (workspace_id, id) ON DELETE RESTRICT,
    CHECK (
        (final_json IS NULL AND final_hash IS NULL AND finalized_at IS NULL)
        OR (final_json IS NOT NULL AND final_hash IS NOT NULL AND finalized_at IS NOT NULL)
    )
);

CREATE TABLE IF NOT EXISTS reports (
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    result_id TEXT NOT NULL,
    template_version TEXT NOT NULL CHECK (
        length(btrim(template_version)) > 0 AND template_version = btrim(template_version)
    ),
    data_state TEXT NOT NULL CHECK (data_state IN ('PENDING', 'BUILDING', 'READY', 'FAILED')),
    html_state TEXT NOT NULL CHECK (html_state IN ('PENDING', 'BUILDING', 'READY', 'FAILED')),
    pdf_state TEXT NOT NULL CHECK (pdf_state IN ('PENDING', 'BUILDING', 'READY', 'FAILED')),
    error_json TEXT CHECK (
        error_json IS NULL
        OR (error_json::json IS NOT NULL AND json_typeof(error_json::json) = 'object')
    ),
    created_at TIMESTAMPTZ NOT NULL,
    data_json TEXT NOT NULL CHECK (data_json::json IS NOT NULL),
    html TEXT,
    pdf_bytes BYTEA,
    UNIQUE (workspace_id, id),
    UNIQUE (result_id, template_version),
    FOREIGN KEY (workspace_id, result_id)
        REFERENCES run_results (workspace_id, id) ON DELETE RESTRICT,
    CHECK (
        (html_state = 'READY' AND html IS NOT NULL AND length(html) > 0)
        OR (html_state != 'READY' AND html IS NULL)
    ),
    CHECK (
        (pdf_state = 'READY' AND pdf_bytes IS NOT NULL AND octet_length(pdf_bytes) > 0)
        OR (pdf_state != 'READY' AND pdf_bytes IS NULL)
    ),
    CHECK (
        error_json IS NULL OR data_state = 'FAILED' OR html_state = 'FAILED' OR pdf_state = 'FAILED'
    )
);
CREATE INDEX IF NOT EXISTS reports_history
    ON reports (workspace_id, result_id, created_at);

CREATE TABLE IF NOT EXISTS deliveries (
    id TEXT PRIMARY KEY NOT NULL,
    seq BIGINT GENERATED ALWAYS AS IDENTITY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    report_id TEXT NOT NULL,
    recipient TEXT NOT NULL CHECK (length(btrim(recipient)) > 0 AND recipient = btrim(recipient)),
    state TEXT NOT NULL CHECK (state IN ('QUEUED', 'SENDING', 'SENT', 'FAILED', 'UNKNOWN')),
    error_json TEXT CHECK (error_json IS NULL OR error_json::json IS NOT NULL),
    created_at TIMESTAMPTZ NOT NULL,
    sent_at TIMESTAMPTZ,
    UNIQUE (workspace_id, id),
    FOREIGN KEY (workspace_id, report_id)
        REFERENCES reports (workspace_id, id) ON DELETE RESTRICT,
    CHECK (state != 'SENT' OR (sent_at IS NOT NULL AND error_json IS NULL)),
    CHECK (state NOT IN ('QUEUED', 'SENDING') OR (sent_at IS NULL AND error_json IS NULL)),
    CHECK (state NOT IN ('FAILED', 'UNKNOWN') OR sent_at IS NULL)
);
CREATE INDEX IF NOT EXISTS deliveries_history
    ON deliveries (workspace_id, report_id, created_at, seq);

CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY NOT NULL,
    google_sub TEXT NOT NULL UNIQUE,
    email TEXT NOT NULL,
    name TEXT,
    picture_url TEXT,
    workspace_id TEXT NOT NULL UNIQUE REFERENCES workspaces(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS auth_sessions (
    id TEXT PRIMARY KEY NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    created_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    revoked_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS auth_sessions_user
    ON auth_sessions (user_id, expires_at);

CREATE TABLE IF NOT EXISTS clinic_settings (
    workspace_id TEXT PRIMARY KEY NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    schema_version INTEGER NOT NULL,
    policy_version TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK (content_json::json IS NOT NULL),
    content_hash TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE TABLE IF NOT EXISTS monthly_leaves (
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    month TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK (content_json::json IS NOT NULL),
    content_hash TEXT NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (workspace_id, month)
);
