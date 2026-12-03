# ADR 0004 — D1 v2 domain transaction contract

Status: implemented on the D1 staging branch; staging-only. The Worker routes and Python client are implemented and covered by automated tests, but no Cloudflare D1 migration, binding, or deployment has been run.

## Context verified in the application branches

Image Studio's SQLite transaction in `ImageGenerationManager.create_job` reserves USD spend, moves tenant credits from available to reserved, writes the credit ledger event, and inserts the image job in one transaction. Its idempotency key is tenant-scoped and a replay with a different model or prompt is rejected. Successful provider output is stored outside the database, then asset metadata and credit settlement are persisted. Provider ambiguity must retain both reservations for reconciliation.

Hoosha's `SQLiteDurableJobStore.reserve` transaction reserves USD spend and inserts `hoosha_media_jobs`; `approval_id` is unique and therefore consumed once. Before provider invocation the job is advanced to `submitting`; ambiguous results become `unknown`, never automatically resubmitted. Provider generation metadata is persisted separately. Both applications currently use SQLite and are single-instance stores.

## Decision

Use additive migration `0002_domain_workflows.sql` after v1. Keep Image Studio and Hoosha as separate typed domains inside the same isolated D1 database. Do not dual-write SQLite and D1. For each environment, exactly one database is authoritative for a workflow.

The migration adds:
- Image Studio: `image_credit_accounts`, `image_credit_ledger`, `image_jobs`, and `image_assets`.
- Hoosha: `hoosha_media_jobs`; its unique `approval_id` is the durable one-time approval-consumption constraint.
- Shared monetary accounting: `workflow_spend_reservations`, keyed by domain + tenant + job, with integer USD micros, pricing provenance, reservation state, and settlement evidence.

The existing v1 `tenants`, `jobs`, and `spend_reservations` remain unchanged. The new tables intentionally do not overload v1 generic jobs or v1 spend records. Asset bytes remain in the configured object store; D1 stores only tenant-scoped metadata and storage keys.

## Required atomic operations

### Image Studio reserve

One D1 `batch()` must:
1. Check tenant is active.
2. Check for an existing `(tenant_id,idempotency_key)`; if found, compare canonical request hash and return the existing job only when identical.
3. Enforce request, tenant-day, tenant-month, global-day, and global-month USD ceilings using all `reserved` and `unknown` reservations plus verified `settled.actual_usd_micros`; released rows do not count.
4. Insert `workflow_spend_reservations(domain='image',...)`.
5. Atomically decrement `image_credit_accounts.available`, increment `reserved`, and insert the unique credit-ledger reserve event.
6. Insert `image_jobs`.

Any failed statement must roll back the entire batch. The implementation must use conditional SQL writes and inspect every statement's changes; it must not rely on a read-then-write check outside the batch.

### Hoosha reserve

One D1 `batch()` must:
1. Check tenant is active.
2. Check idempotency key and reject a replay with a different request hash.
3. Enforce the same USD ceilings.
4. Insert `workflow_spend_reservations(domain='hoosha',...)`.
5. Insert `hoosha_media_jobs` including the signed approval's `approval_id`; the UNIQUE constraint enforces one-time consumption.
6. Roll back spend reservation if approval consumption or job insertion fails.

The Worker does not validate or mint approval receipts. The trusted application verifies the signed receipt and request binding before calling the typed Worker route. The Worker enforces uniqueness and tenant scope.

### Provider state, assets, and settlement

- Persist `submitting` before any provider call.
- On timeout or ambiguous provider outcome, persist `unknown`; do not retry or release spend/credits automatically.
- Only a confirmed pre-provider failure can release reservations, with an explicit failure proof/reason. An Image Studio job status trigger atomically restores reserved credits and writes the release ledger event; the same D1 batch releases its USD spend reservation.
- On successful Image Studio output, upload all output bytes to R2/object storage first; then `/internal/v2/image/assets/record` accepts the complete set of 1–8 assets and inserts all metadata before transitioning the job to `succeeded` in one D1 batch. It rejects duplicate IDs, unsafe/cross-tenant object keys, partial or conflicting asset sets, and mismatched replays. An identical full-set replay is idempotent. Database triggers settle reserved credits and write the credit-ledger event inside that same transaction. The spend reservation becomes `unknown` pending actual-cost settlement. If any trigger or metadata write fails, D1 batch rollback preserves the job for reconciliation; clean up orphan objects only through a safe, retryable owner process.
- Mark spend `unknown` after provider success until verified actual USD usage is available.
- Settlement requires actual USD micros, evidence reference, and actor identity. Identical replay is idempotent; conflicting replay is rejected.
- Provide tenant-scoped read/reconciliation endpoints before either app is connected.

## Typed Worker API implemented on the staging branch

- `POST /internal/v2/image/jobs/reserve`
- `POST /internal/v2/image/jobs/status`
- `POST /internal/v2/image/jobs/get` (tenant-scoped recovery read, including asset metadata)
- `POST /internal/v2/image/assets/record`
- `POST /internal/v2/hoosha/jobs/reserve`
- `POST /internal/v2/hoosha/jobs/status` (persists provider result and actual credits charged)
- `POST /internal/v2/hoosha/jobs/get` (tenant-scoped recovery read)
- `POST /internal/v2/reconciliation/spend` (tenant-scoped signed query; returns at most 100 records)
- `POST /internal/v2/spend/settle` (owner-only bearer token; actual cost, evidence, actor, and idempotent replay)
- `POST /internal/v2/owner/image/credits/grant` (owner-only; idempotent ledger event; database trigger updates available credits)

Image Studio success is finalized only by `/internal/v2/image/assets/record`, which records tenant-prefixed object metadata and moves the job to `succeeded` in one D1 batch. The ordinary image status route cannot mark a job succeeded without asset metadata. The Python `D1GatewayClient` now exposes typed methods for Image Studio reserve/status/assets/read, Hoosha reserve/status/read (including provider result and charged-credit metadata), and tenant spend reconciliation. The authenticated health endpoint reports v2 readiness only when all six v2 tables and all three accounting triggers are present.

No generic SQL endpoint, arbitrary table name, caller-controlled SQL, or client-side secret is permitted. Every tenant-scoped route requires the existing HMAC contract and a server-only gateway token. Owner settlement remains separately authenticated.

## Automated validation completed on the branch

- Worker route tests cover typed reserve batches, idempotency replay, approval uniqueness contract, tenant-scoped reconciliation, owner-only settlement, evidence conflict, confirmed pre-provider releases, unknown-cost retention, and tenant-prefixed image asset metadata.
- Python client tests cover signed v2 requests, typed payloads, validation, and no retry behavior.
- SQLite migration tests cover additive v1→v2 schema creation, legacy-row preservation, tenant-scoped foreign keys, unique approval IDs, spend-domain isolation, and rollback behavior.
- These are local SQLite and mocked D1 API tests, not live Cloudflare D1 acceptance tests.

## Acceptance tests required before integration

1. Apply v1 then v2 to a disposable SQLite database using the same SQL migrations; verify all tables, indexes, constraints, and no v1 data loss.
2. Verify failed Image reserve rolls back spend, credits, ledger, and job as a unit.
3. Verify failed Hoosha insert rolls back spend and does not consume an approval ID.
4. Verify same idempotency + same request is stable; changed request hash conflicts.
5. Verify cross-tenant reads/writes and cross-domain job IDs cannot leak or mutate records.
6. Run concurrent reservations against tenant and global ceilings; no overspend.
7. Verify unknown reservations remain counted; confirmed releases stop counting; settlement uses actual cost.
8. Verify unique approval ID cannot be consumed twice, including concurrent attempts.
9. Verify provider success + asset metadata failure remains recoverable without a second provider call.
10. Verify reconciliation listing is bounded and tenant-scoped.

## Rollout and rollback

This is an additive schema change. Do not apply it to any Cloudflare database until the owner confirms the isolated staging database identity and explicitly approves the migration. Do not bind or deploy the Worker as part of this change. Before app integration, back up staging and run the acceptance suite against real D1. If acceptance fails, leave the applications on their current SQLite authority; do not dual-write. The migration does not drop or rewrite v1 tables.
