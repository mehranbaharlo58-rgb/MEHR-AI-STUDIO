PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS tenants (
  tenant_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
  daily_request_quota INTEGER NOT NULL DEFAULT 100 CHECK (daily_request_quota > 0),
  daily_char_quota INTEGER NOT NULL DEFAULT 100000 CHECK (daily_char_quota > 0),
  requests_per_minute INTEGER NOT NULL DEFAULT 12 CHECK (requests_per_minute > 0),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS customer_credentials (
  credential_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL CHECK (role = 'customer'),
  status TEXT NOT NULL CHECK (status IN ('active', 'revoked')),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_used_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_customer_credentials_tenant ON customer_credentials(tenant_id);
CREATE INDEX IF NOT EXISTS idx_customer_credentials_status ON customer_credentials(status);
