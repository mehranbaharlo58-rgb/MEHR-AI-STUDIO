-- Durable one-time tenant request nonces for signed D1 gateway calls.
-- Expired rows are pruned on each authenticated tenant request.
CREATE TABLE IF NOT EXISTS tenant_request_nonces (
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  nonce TEXT NOT NULL CHECK (length(nonce) BETWEEN 32 AND 64),
  expires_at INTEGER NOT NULL,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  PRIMARY KEY (tenant_id, nonce)
);
CREATE INDEX IF NOT EXISTS idx_tenant_request_nonces_expiry
  ON tenant_request_nonces(expires_at);
