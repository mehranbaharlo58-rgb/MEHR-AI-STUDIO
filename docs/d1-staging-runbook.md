# D1 staging gateway — owner runbook

**راهنمای فارسی مراحل مالک:** [OWNER-STAGING-CHECKLIST-FA.md](./OWNER-STAGING-CHECKLIST-FA.md) — مراحل D1، Secretها، سقف هزینه، Worker آزمایشی، R2 و شواهد پذیرش.

## Purpose
This is a staging-only gateway foundation. It is not connected to Image Studio or Hoosha production traffic.

## Current safety boundary
- Target database: `mehr-ai-studio-staging-isolated` (`7ce6bc19-ee43-4fb6-980c-c87b9dcb3342`). A read-only SQL inspection on 2026-12-03 found the existing application tables `tenants` and `customer_credentials` (plus Cloudflare's `_cf_KV` internal table); both application tables currently contain zero rows. The account-list API's `num_tables: 0` field is stale/inconsistent with direct SQL inspection. The existing `tenants` table has a required `label` column and quota columns. Migration `0001_initial.sql` uses `CREATE TABLE IF NOT EXISTS`, so it will not replace or reshape this existing table. Do not drop/recreate it. The target database jurisdiction is not populated in the account API response; do not assume an EU jurisdiction.
- No migration has been applied by this repository change.
- No D1 binding has been added to the existing production Worker.
- No token, tenant, provider call, or customer data has been provisioned.
- Keep paid generation disabled.

## Owner-only actions after code review and CI pass
1. Open Cloudflare Dashboard → Workers & Pages → D1 → `mehr-ai-studio-staging-isolated`.
2. Confirm the database name and UUID match the isolated staging database; do not select `mehr-ai-studio-customers-dev` or any production database.
3. Review `cloudflare/d1-migrations/0001_initial.sql`, `0002_domain_workflows.sql`, and `0003_tenant_request_nonces.sql` before applying them.
4. Apply migrations v1, v2, then v3, in order, only to the isolated staging database. Verify v1 tables plus `image_credit_accounts`, `image_credit_ledger`, `image_jobs`, `image_assets`, `hoosha_media_jobs`, and `workflow_spend_reservations` exist.
5. Create three independent random secrets of at least 32 characters. Store the application-to-Worker bearer token as `GATEWAY_TOKEN`, the tenant-request HMAC key as `TENANT_SIGNING_SECRET`, and the owner settlement token as `OWNER_TOKEN` on the staging Worker. Keep all three server-only; never paste them into ChatGPT, GitHub source, a browser, or a public issue.
6. Configure staging-only numeric budget variables. The v1 gateway uses `MAX_REQUEST_USD_MICROS`, `TENANT_DAILY_USD_MICROS`, `TENANT_MONTHLY_USD_MICROS`, `GLOBAL_DAILY_USD_MICROS`, and `GLOBAL_MONTHLY_USD_MICROS`. The v2 routes use `V2_MAX_REQUEST_USD_MICROS`, `V2_TENANT_DAILY_USD_MICROS`, `V2_TENANT_MONTHLY_USD_MICROS`, `V2_GLOBAL_DAILY_USD_MICROS`, and `V2_GLOBAL_MONTHLY_USD_MICROS`. Defaults are deliberately low; set explicit staging values and never use unlimited values.
7. Deploy only the dedicated Worker using the staging Wrangler environment after explicit owner approval.
8. Verify authenticated `GET /internal/health` returns `schema:2` and `v2_ready:true` only after all seven v2/replay tables and all three triggers exist (the owner credit-grant trigger plus the success-settlement and pre-provider-failure-release triggers); before v2 migration it reports `schema:1` and `v2_ready:false`. Verify unauthenticated requests return 401.
9. Provision the first tenant using a reviewed owner-only procedure. The gateway intentionally has no public tenant-creation endpoint. The currently existing `tenants` table requires `tenant_id`, `label`, and `status`; quota columns have defaults. Any reviewed seed statement must supply a non-empty label and active status, and must be applied only after confirming the exact target database.
10. Use the typed v2 endpoints only after schema v2 is present: `/internal/v2/image/jobs/reserve`, `/internal/v2/image/jobs/status`, `/internal/v2/image/assets/record`, `/internal/v2/hoosha/jobs/reserve`, `/internal/v2/hoosha/jobs/status`, and `/internal/v2/reconciliation/spend`. Tenant routes require the application bearer token, tenant header, and HMAC signature.
11. Upload every output's bytes to the tenant's configured object store before calling `/internal/v2/image/assets/record`. Submit the complete output set (1–8 assets) in one request; the route validates the full set, records all metadata in one D1 batch, and finalizes the job as `succeeded` only when the exact set is present. An identical replay is idempotent; a conflicting replay returns 409. Do not mark image jobs succeeded through the status route.
12. Use `/internal/v2/spend/settle` only with the separate owner token, domain, tenant, job ID, actual USD micros, evidence reference, and actor ID. Identical replay is idempotent; conflicting replay is rejected.
13. Provision an active tenant. Only after an explicit owner-approved credit allocation, call `/internal/v2/owner/image/credits/grant` with `OWNER_TOKEN`, a unique event key, the approved integer credit amount, and actor ID. The grant ledger trigger creates or increments the tenant account exactly once; replays with the same event are idempotent, conflicting replays are rejected. Do not grant credits during technical setup without owner approval.
14. Use `/internal/v2/image/jobs/get` and `/internal/v2/hoosha/jobs/get` to reconcile ambiguous outcomes; never resubmit a paid job solely because the client timed out.
15. Run integration tests for reserve rollback, duplicate idempotency, tenant isolation, concurrent ceilings, asset metadata recovery, and unknown-cost retention before connecting either application.

## D1 batch atomicity guard pattern
D1 batches are transactional, but a guarded `INSERT ... SELECT ... WHERE ...` or `UPDATE ... WHERE ...` that affects zero rows is not itself a SQL error and does not roll back earlier statements. The v2 Image reserve path therefore uses the database's `image_jobs.status` CHECK constraint as a deliberate failure sentinel (`blocked`) when spend/credit preconditions are not met; the credit-account update relies on the nonnegative balance CHECK, and the reserve-ledger insert is unconditional so uniqueness violations abort the batch. Image asset finalization uses the same invalid-status sentinel if the job, asset, or spend reservation is not in the required state. Do not replace these with post-batch row-count checks alone. D1 result metadata for trigger-backed statements can report more than one changed row because trigger side effects are included; callers must treat a positive change count as success rather than requiring exactly one. CI exercises owner credit grant and Image success finalization through the real local Worker/D1 runtime.
CI verifies this against Wrangler's local D1 engine by applying both migrations, checking all seven v2/replay tables and three triggers, then exercising grant, success-settlement, and pre-provider-failure-release trigger paths. The HTTP integration suite starts the actual Worker locally against the same ephemeral D1 database and tests authenticated health, owner grant replay, Image reservation/idempotency/tenant isolation/asset completion/recovery, Hoosha approval consumption and unknown-outcome recovery, duplicate-approval rollback, and concurrent tenant budget ceilings. The local smoke and HTTP integration databases are ephemeral and do not touch the remote staging database.

The Hoosha reserve batch uses the same invalid-status CHECK-constraint sentinel pattern as Image Studio: if the spend reservation did not insert or an approval ID was already consumed, the attempted job row receives the invalid status value blocked, which violates the hoosha_media_jobs.status CHECK constraint and aborts the entire D1 batch. A post-batch row-count check alone is not considered rollback protection.

## Required technical gates before integration
- The CI workflow pins Wrangler CLI to exact version `4.170.0` and validates the staging config with `deploy --dry-run`; it also applies all three migrations to an ephemeral local D1 database. Owner-run commands must use `npx --yes wrangler@4.170.0` (never unpinned `npx wrangler`) until a reviewed dependency lockfile replaces this explicit pin.
- CI first runs Wrangler `4.170.0` `deploy --dry-run` against `wrangler.d1-staging.jsonc`, then applies migrations `0001_initial.sql`, `0002_domain_workflows.sql`, and `0003_tenant_request_nonces.sql` to a disposable local D1 database with `--local --persist-to .wrangler/d1-ci`. This is not a remote migration. For the real staging database, use the same pinned version and inspect the schema after all three migrations. Do not apply either migration to `mehr-ai-studio-customers-dev` or any production database.
- CI now proves local Worker HTTP execution against Wrangler's local D1 engine, including a duplicate Hoosha approval rollback with no orphan spend reservation, idempotent Image/Hoosha replay, cross-tenant Image job-read denial, asset completion/recovery, unknown Hoosha outcome recovery, and six-way concurrent reservations under a five-request tenant daily ceiling.
- The local HTTP integration is not a remote Cloudflare D1 staging acceptance test. Remote staging still requires owner-approved migration, binding/secrets, deployed Worker health verification, and a separately executed isolated-database concurrency/rollback/recovery acceptance.
- Tenant-scoped requests must include `X-Mehr-Tenant`, `X-Mehr-Timestamp` (Unix seconds), `X-Mehr-Nonce` (32–64 lowercase hex characters), and `X-Mehr-Signature` (lowercase hex HMAC-SHA256). The canonical string is `METHOD\\nPATH\\nTENANT_ID\\nTIMESTAMP\\nNONCE\\nSHA256_HEX(raw_body)`; the timestamp tolerance is ±300 seconds. The signing key must exist only in the trusted backend and must be distinct from both bearer tokens.
- The HMAC establishes that the trusted backend authorized the tenant value; it does not isolate tenants from a compromised backend that holds the shared signing key. The Worker atomically inserts `(tenant_id, nonce)` into `tenant_request_nonces`; a duplicate nonce returns HTTP 409. Expired nonce rows are pruned on authenticated requests. Clients must generate a new nonce for every HTTP attempt, including idempotent job retries. A retry must reuse the job idempotency key but MUST NOT reuse the HMAC nonce.
- Implement the exact same canonical HMAC signer in the trusted Python backend; never sign in browser/mobile code.
- Confirm actual provider USD usage independently; this gateway's quote is an owner-supplied upper bound, not a live price feed.

## Stop conditions
Stop and do not deploy if the selected database UUID differs, any secret would be exposed to a client, Wrangler resolves a production binding, migration rollback is unproven, or any paid operation is enabled.


## Python backend signing reference
Use the package helper `mehr_ai_studio.d1_signing.build_tenant_signature_headers` from the trusted Python backend. Pass the exact bytes that will be sent as the HTTP request body; do not re-serialize JSON after signing. Example:

```python
import json
import os
import requests
from mehr_ai_studio.d1_signing import build_tenant_signature_headers

body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
headers = {
    "Authorization": f"Bearer {os.environ['GATEWAY_TOKEN']}",
    "Content-Type": "application/json",
    **build_tenant_signature_headers(
        "POST", "/internal/v1/jobs/reserve", tenant_id, body,
        os.environ["TENANT_SIGNING_SECRET"],
    ),
}
response = requests.post(gateway_url, data=body, headers=headers, timeout=15)
response.raise_for_status()
```
The helper signs the raw-body SHA-256 digest and uses the same newline-delimited canonical format as the Worker. Keep both secrets in backend environment/secret storage only. The Python client now contains typed v2 methods, but Image Studio and Hoosha runtime callers are not yet wired to them; that integration remains a separate release gate.


## Owner training: R2 activation (manual account action)
R2 is not active in this Cloudflare account. The API previously returned HTTP 403 / code 10042 with the instruction to enable R2 through the Dashboard. No bucket or R2 credentials have been created.

1. Sign in to the correct Cloudflare account in the browser.
2. Open **R2 Object Storage** from the Cloudflare dashboard navigation.
3. Use the dashboard's **Enable / Get started / Activate R2** action (the exact label can vary).
4. Review any account or billing confirmation shown by Cloudflare. Do not accept a paid commitment or add a payment method unless you, as owner, explicitly decide to do so.
5. After activation, create a dedicated staging bucket named `mehr-ai-studio-staging-assets` in the same account. Do not point the app at a production/customer bucket.
6. Create a scoped R2 API token for that bucket with only the object read/write permissions required by the staging adapter. Store the Access Key ID and Secret Access Key directly in the staging backend's secret manager; never paste either value into ChatGPT, GitHub, source code, or a browser-side setting.
7. Record the bucket name, account ID, endpoint, and the secret names configured. Do not share secret values.
8. Stop before any production bucket, production credentials, paid provider generation, or production deployment.

Verification after activation: the Cloudflare R2 dashboard must show the account as enabled and the staging bucket in the bucket list. Then the engineering side can run a staging-only put/get/delete smoke test using a non-sensitive test object and verify tenant-prefixed object keys. Until that test passes, R2 remains blocked and Image Studio must not claim durable shared object storage.
