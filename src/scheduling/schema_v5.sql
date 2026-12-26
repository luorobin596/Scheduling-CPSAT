BEGIN IMMEDIATE;
ALTER TABLE deliveries ADD COLUMN seq INTEGER;
UPDATE deliveries SET seq = rowid WHERE seq IS NULL;
DROP INDEX IF EXISTS deliveries_history;
CREATE INDEX IF NOT EXISTS deliveries_history_seq ON deliveries(workspace_id, report_id, created_at, seq);
INSERT OR IGNORE INTO schema_migrations VALUES (5, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
