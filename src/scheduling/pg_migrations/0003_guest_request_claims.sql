CREATE TABLE guest_request_claims (
    request_digest TEXT PRIMARY KEY,
    expires_at TIMESTAMPTZ NOT NULL
);
CREATE INDEX guest_request_expiry_idx ON guest_request_claims(expires_at);
