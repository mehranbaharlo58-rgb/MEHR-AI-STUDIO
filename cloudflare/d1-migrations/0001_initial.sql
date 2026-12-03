-- D1 staging gateway schema v1. Apply only to the isolated staging database.
CREATE TABLE IF NOT EXISTS tenants (
  tenant_id TEXT PRIMARY KEY,
  label TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('active', 'suspended')),
  daily_request_quota INTEGER NOT NULL DEFAULT 100 CHECK (daily_request_quota > 0),
  daily_char_quota INTEGER NOT NULL DEFAULT 100000 CHECK (daily_char_quota > 0),
  requests_per_minute INTEGER NOT NULL DEFAULT 12 CHECK (requests_per_minute > 0),
  created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS jobs (
  job_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  tool TEXT NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('prepared','submitting','unknown','submitted','failed')),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE (tenant_id, idempotency_key)
);

CREATE TABLE IF NOT EXISTS spend_reservations (
  reservation_id TEXT PRIMARY KEY,
  job_id TEXT NOT NULL UNIQUE,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  amount_usd_micros INTEGER NOT NULL CHECK (amount_usd_micros > 0),
  state TEXT NOT NULL CHECK (state IN ('reserved','unknown','settled','released')),
  actual_usd_micros INTEGER CHECK (actual_usd_micros IS NULL OR actual_usd_micros >= 0),
  evidence_ref TEXT,
  settled_by TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE INDEX IF NOT EXISTS idx_jobs_tenant_created ON jobs(tenant_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_reconcile ON jobs(status, updated_at);
CREATE INDEX IF NOT EXISTS idx_spend_tenant_created ON spend_reservations(tenant_id, created_at);
CREATE INDEX IF NOT EXISTS idx_spend_global_created ON spend_reservations(created_at);
