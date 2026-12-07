-- D1 staging schema v2: domain-specific durable workflow records.
-- Additive only. Apply after 0001_initial.sql to the isolated staging DB.
-- This migration does not copy or delete existing data.

CREATE TABLE IF NOT EXISTS image_credit_accounts (
  tenant_id TEXT PRIMARY KEY REFERENCES tenants(tenant_id),
  available INTEGER NOT NULL CHECK (available >= 0),
  reserved INTEGER NOT NULL CHECK (reserved >= 0),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS image_credit_ledger (
  ledger_id TEXT PRIMARY KEY,
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  event_key TEXT NOT NULL,
  job_id TEXT,
  event_type TEXT NOT NULL CHECK (event_type IN ('grant','reserve','settle','release')),
  amount INTEGER NOT NULL CHECK (amount > 0),
  actor_id TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  UNIQUE (tenant_id, event_key)
);
CREATE INDEX IF NOT EXISTS idx_image_credit_ledger_job
  ON image_credit_ledger(tenant_id, job_id, created_at);

CREATE TABLE IF NOT EXISTS image_jobs (
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  job_id TEXT NOT NULL,
  idempotency_key TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  catalog_model_id TEXT NOT NULL,
  provider_model_id TEXT NOT NULL,
  provider_id TEXT NOT NULL,
  prompt TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('queued','running','succeeded','failed','reconcile_required')),
  credits_reserved INTEGER NOT NULL CHECK (credits_reserved >= 0),
  error_code TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  PRIMARY KEY (tenant_id, job_id),
  UNIQUE (tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_image_jobs_recent
  ON image_jobs(tenant_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS image_assets (
  tenant_id TEXT NOT NULL,
  asset_id TEXT NOT NULL,
  job_id TEXT NOT NULL,
  storage_key TEXT NOT NULL,
  mime_type TEXT NOT NULL,
  byte_size INTEGER NOT NULL CHECK (byte_size > 0),
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  PRIMARY KEY (tenant_id, asset_id),
  FOREIGN KEY (tenant_id, job_id) REFERENCES image_jobs(tenant_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_image_assets_recent
  ON image_assets(tenant_id, created_at DESC);

CREATE TABLE IF NOT EXISTS hoosha_media_jobs (
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  idempotency_key TEXT NOT NULL,
  approval_id TEXT NOT NULL UNIQUE,
  user_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  request_sha256 TEXT NOT NULL,
  expected_credits INTEGER NOT NULL CHECK (expected_credits > 0),
  quote_id TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('prepared','submitting','unknown','submitted','failed')),
  provider_generation_id TEXT,
  credits_charged INTEGER CHECK (credits_charged IS NULL OR credits_charged >= 0),
  result_json TEXT,
  failure_code TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  PRIMARY KEY (tenant_id, idempotency_key)
);
CREATE INDEX IF NOT EXISTS idx_hoosha_jobs_recovery
  ON hoosha_media_jobs(status, updated_at);

-- Domain-scoped spend records avoid coupling the older generic v1 gateway
-- reservation format to Image Studio and Hoosha's distinct job identities.
CREATE TABLE IF NOT EXISTS workflow_spend_reservations (
  domain TEXT NOT NULL CHECK (domain IN ('image','hoosha')),
  tenant_id TEXT NOT NULL REFERENCES tenants(tenant_id),
  job_id TEXT NOT NULL,
  quote_id TEXT NOT NULL,
  provider_id TEXT NOT NULL,
  model_id TEXT NOT NULL,
  pricing_version TEXT NOT NULL,
  pricing_source TEXT NOT NULL,
  reserved_usd_micros INTEGER NOT NULL CHECK (reserved_usd_micros > 0),
  actual_usd_micros INTEGER CHECK (actual_usd_micros IS NULL OR actual_usd_micros >= 0),
  state TEXT NOT NULL CHECK (state IN ('reserved','unknown','settled','released')),
  utc_day TEXT NOT NULL,
  utc_month TEXT NOT NULL,
  evidence_reference TEXT,
  actor_id TEXT,
  created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  updated_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
  PRIMARY KEY (domain, tenant_id, job_id)
);
CREATE INDEX IF NOT EXISTS idx_workflow_spend_tenant_period
  ON workflow_spend_reservations(tenant_id, utc_day, utc_month, state);
CREATE INDEX IF NOT EXISTS idx_workflow_spend_global_period
  ON workflow_spend_reservations(utc_day, utc_month, state);
CREATE INDEX IF NOT EXISTS idx_workflow_spend_reconcile
  ON workflow_spend_reservations(state, created_at);



CREATE TRIGGER IF NOT EXISTS trg_image_credit_grant_applies_account
AFTER INSERT ON image_credit_ledger
WHEN NEW.event_type='grant'
BEGIN
  INSERT INTO image_credit_accounts(tenant_id,available,reserved)
  VALUES(NEW.tenant_id,NEW.amount,0)
  ON CONFLICT(tenant_id) DO UPDATE SET
    available=available+NEW.amount,
    updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now');
END;

-- Credit accounting is coupled to the terminal job transition inside SQLite.
-- A trigger aborts the entire D1 batch if the corresponding credit reservation
-- is missing or inconsistent; callers cannot mark success/failure partially.
CREATE TRIGGER IF NOT EXISTS trg_image_job_success_settles_credits
AFTER UPDATE OF status ON image_jobs
WHEN NEW.status='succeeded' AND OLD.status<>'succeeded'
BEGIN
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM image_credit_accounts
    WHERE tenant_id=NEW.tenant_id AND reserved>=NEW.credits_reserved
  ) THEN RAISE(ABORT, 'image_credit_reservation_missing') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM image_credit_ledger
    WHERE tenant_id=NEW.tenant_id AND event_key='reserve:'||NEW.job_id
  ) THEN RAISE(ABORT, 'image_credit_reserve_ledger_missing') END;
  UPDATE image_credit_accounts
  SET reserved=reserved-NEW.credits_reserved,
      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
  WHERE tenant_id=NEW.tenant_id;
  INSERT INTO image_credit_ledger(ledger_id,tenant_id,event_key,job_id,event_type,amount)
  VALUES(lower(hex(randomblob(16))),NEW.tenant_id,'settle:'||NEW.job_id,NEW.job_id,'settle',NEW.credits_reserved);
END;

CREATE TRIGGER IF NOT EXISTS trg_image_job_preprovider_failure_releases_credits
AFTER UPDATE OF status ON image_jobs
WHEN NEW.status='failed' AND OLD.status<>'failed'
BEGIN
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM image_credit_accounts
    WHERE tenant_id=NEW.tenant_id AND reserved>=NEW.credits_reserved
  ) THEN RAISE(ABORT, 'image_credit_reservation_missing') END;
  SELECT CASE WHEN NOT EXISTS (
    SELECT 1 FROM image_credit_ledger
    WHERE tenant_id=NEW.tenant_id AND event_key='reserve:'||NEW.job_id
  ) THEN RAISE(ABORT, 'image_credit_reserve_ledger_missing') END;
  UPDATE image_credit_accounts
  SET available=available+NEW.credits_reserved,
      reserved=reserved-NEW.credits_reserved,
      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
  WHERE tenant_id=NEW.tenant_id;
  INSERT INTO image_credit_ledger(ledger_id,tenant_id,event_key,job_id,event_type,amount)
  VALUES(lower(hex(randomblob(16))),NEW.tenant_id,'release:'||NEW.job_id,NEW.job_id,'release',NEW.credits_reserved);
END;
