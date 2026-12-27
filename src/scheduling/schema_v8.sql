BEGIN IMMEDIATE;
CREATE TABLE guest_request_claims (
    request_digest TEXT PRIMARY KEY,
    expires_at TEXT NOT NULL
);
CREATE INDEX guest_request_expiry_idx ON guest_request_claims(expires_at);
INSERT INTO schema_migrations VALUES (8, strftime('%Y-%m-%dT%H:%M:%fZ','now'));
COMMIT;
