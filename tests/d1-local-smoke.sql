-- Local-only D1 smoke test for v2 credit-accounting triggers.
-- Run only against Wrangler's ephemeral --local database in CI.
INSERT INTO tenants (tenant_id, label, status) VALUES ('ci-d1-smoke', 'CI D1 smoke tenant', 'active');

INSERT INTO image_credit_ledger
  (ledger_id, tenant_id, event_key, event_type, amount, actor_id)
VALUES
  ('ci-grant-1', 'ci-d1-smoke', 'grant:ci-smoke', 'grant', 10, 'ci');

INSERT INTO image_jobs
  (tenant_id, job_id, idempotency_key, request_hash, catalog_model_id,
   provider_model_id, provider_id, prompt, status, credits_reserved)
VALUES
  ('ci-d1-smoke', 'ci-job-success', 'ci-idem-success', 'ci-hash-success',
   'ci-model', 'ci-provider-model', 'ci-provider', 'smoke success', 'queued', 4);

UPDATE image_credit_accounts
SET available = available - 4, reserved = reserved + 4
WHERE tenant_id = 'ci-d1-smoke' AND available >= 4;

INSERT INTO image_credit_ledger
  (ledger_id, tenant_id, event_key, job_id, event_type, amount)
VALUES
  ('ci-reserve-success', 'ci-d1-smoke', 'reserve:ci-job-success',
   'ci-job-success', 'reserve', 4);

UPDATE image_jobs
SET status = 'succeeded'
WHERE tenant_id = 'ci-d1-smoke' AND job_id = 'ci-job-success';

INSERT INTO image_jobs
  (tenant_id, job_id, idempotency_key, request_hash, catalog_model_id,
   provider_model_id, provider_id, prompt, status, credits_reserved)
VALUES
  ('ci-d1-smoke', 'ci-job-failure', 'ci-idem-failure', 'ci-hash-failure',
   'ci-model', 'ci-provider-model', 'ci-provider', 'smoke failure', 'queued', 3);

UPDATE image_credit_accounts
SET available = available - 3, reserved = reserved + 3
WHERE tenant_id = 'ci-d1-smoke' AND available >= 3;

INSERT INTO image_credit_ledger
  (ledger_id, tenant_id, event_key, job_id, event_type, amount)
VALUES
  ('ci-reserve-failure', 'ci-d1-smoke', 'reserve:ci-job-failure',
   'ci-job-failure', 'reserve', 3);

UPDATE image_jobs
SET status = 'failed'
WHERE tenant_id = 'ci-d1-smoke' AND job_id = 'ci-job-failure';
