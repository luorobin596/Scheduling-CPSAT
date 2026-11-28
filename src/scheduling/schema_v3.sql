BEGIN IMMEDIATE;
CREATE TABLE IF NOT EXISTS reports(
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    result_id TEXT NOT NULL,
    template_version TEXT NOT NULL CHECK(length(trim(template_version))>0 AND template_version=trim(template_version)),
    data_state TEXT NOT NULL CHECK(data_state IN ('PENDING','BUILDING','READY','FAILED')),
    html_state TEXT NOT NULL CHECK(html_state IN ('PENDING','BUILDING','READY','FAILED')),
    pdf_state TEXT NOT NULL CHECK(pdf_state IN ('PENDING','BUILDING','READY','FAILED')),
    error_json TEXT CHECK(error_json IS NULL OR (json_valid(error_json) AND json_type(error_json)='object')),
    created_at TEXT NOT NULL,
    data_json TEXT NOT NULL CHECK(json_valid(data_json)),
    html TEXT,
    pdf_bytes BLOB CHECK(pdf_bytes IS NULL OR typeof(pdf_bytes)='blob'),
    UNIQUE(workspace_id, id),
    UNIQUE(result_id, template_version),
    FOREIGN KEY(workspace_id, result_id)
        REFERENCES run_results(workspace_id, id) ON DELETE RESTRICT,
    CHECK((html_state='READY' AND html IS NOT NULL AND length(html)>0) OR (html_state!='READY' AND html IS NULL)),
    CHECK((pdf_state='READY' AND pdf_bytes IS NOT NULL AND length(pdf_bytes)>0) OR (pdf_state!='READY' AND pdf_bytes IS NULL)),
    CHECK(error_json IS NULL OR data_state='FAILED' OR html_state='FAILED' OR pdf_state='FAILED')
);
CREATE INDEX IF NOT EXISTS reports_history ON reports(workspace_id, result_id, created_at);

CREATE TABLE IF NOT EXISTS deliveries(
    id TEXT PRIMARY KEY NOT NULL,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT,
    report_id TEXT NOT NULL,
    recipient TEXT NOT NULL CHECK(length(trim(recipient))>0 AND recipient=trim(recipient)),
    state TEXT NOT NULL CHECK(state IN ('QUEUED','SENDING','SENT','FAILED','UNKNOWN')),
    error_json TEXT CHECK(error_json IS NULL OR json_valid(error_json)),
    created_at TEXT NOT NULL,
    sent_at TEXT,
    UNIQUE(workspace_id, id),
    FOREIGN KEY(workspace_id, report_id)
        REFERENCES reports(workspace_id, id) ON DELETE RESTRICT,
    CHECK(state != 'SENT' OR (sent_at IS NOT NULL AND error_json IS NULL)),
    CHECK(state NOT IN ('QUEUED','SENDING') OR (sent_at IS NULL AND error_json IS NULL)),
    CHECK(state NOT IN ('FAILED','UNKNOWN') OR sent_at IS NULL)
);
CREATE INDEX IF NOT EXISTS deliveries_history ON deliveries(workspace_id, report_id, created_at);

INSERT OR IGNORE INTO schema_migrations VALUES (3, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
