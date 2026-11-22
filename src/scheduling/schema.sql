BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS schema_migrations(
    version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS workspaces(
    id TEXT PRIMARY KEY NOT NULL, kind TEXT NOT NULL CHECK(kind='LOCAL'), created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS staff_registry(
    staff_id TEXT PRIMARY KEY NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    employee_number INTEGER NOT NULL CHECK(employee_number>0), created_at TEXT NOT NULL,
    UNIQUE(workspace_id, staff_id), UNIQUE(workspace_id, employee_number)
);
CREATE TABLE IF NOT EXISTS configuration_versions(
    id TEXT PRIMARY KEY NOT NULL, workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    month TEXT NOT NULL, schema_version INTEGER NOT NULL, policy_version TEXT NOT NULL,
    content_json TEXT NOT NULL CHECK(json_valid(content_json)), content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL, UNIQUE(workspace_id, id), UNIQUE(workspace_id, month, id)
);
CREATE INDEX IF NOT EXISTS configuration_history ON configuration_versions(workspace_id,month,created_at,id);
CREATE TABLE IF NOT EXISTS configuration_heads(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT, month TEXT NOT NULL, configuration_id TEXT NOT NULL,
    PRIMARY KEY(workspace_id,month), FOREIGN KEY(workspace_id,month,configuration_id)
        REFERENCES configuration_versions(workspace_id,month,id) ON DELETE RESTRICT
);
CREATE TABLE IF NOT EXISTS idempotency_requests(
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT, operation TEXT NOT NULL,
    request_key TEXT NOT NULL, request_hash TEXT NOT NULL, response_status INTEGER NOT NULL,
    response_json TEXT NOT NULL CHECK(json_valid(response_json)), created_at TEXT NOT NULL,
    PRIMARY KEY(workspace_id,operation,request_key)
);
INSERT OR IGNORE INTO schema_migrations VALUES (1,strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
