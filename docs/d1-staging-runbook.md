# D1 staging gateway — owner runbook

## Purpose
This is a staging-only gateway foundation. It is not connected to Image Studio or Hoosha production traffic.

## Current safety boundary
- Target database: `mehr-ai-studio-staging-isolated` (`7ce6bc19-ee43-4fb6-980c-c87b9dcb3342`). Cloudflare currently reports `num_tables: 0`; its jurisdiction is not populated in the account API response, so do not assume an EU jurisdiction.
- No migration has been applied by this repository change.
- No D1 binding has been added to the existing production Worker.
- No token, tenant, provider call, or customer data has been provisioned.
- Keep paid generation disabled.

## Owner-only actions after code review and CI pass
1. Open Cloudflare Dashboard → Workers & Pages → D1 → `mehr-ai-studio-staging-isolated`.
2. Confirm the database name and UUID match the isolated staging database; do not select `mehr-ai-studio-customers-dev` or any production database.
3. Review both `cloudflare/d1-migrations/0001_initial.sql` and `0002_domain_workflows.sql` before applying them.
4. Apply v1 and then v2, in order, only to the isolated staging database. Verify v1 tables plus `image_credit_accounts`, `image_credit_ledger`, `image_jobs`, `image_assets`, `hoosha_media_jobs`, and `workflow_spend_reservations` exist.
5. Create three independent random secrets of at least 32 characters. Store the application-to-Worker bearer token as `GATEWAY_TOKEN`, the tenant-request HMAC key as `TENANT_SIGNING_SECRET`, and the owner settlement token as `OWNER_TOKEN` on the staging Worker. Keep all three server-only; never paste them into ChatGPT, GitHub source, a browser, or a public issue.
6. Configure staging-only numeric budget variables. The v1 gateway uses `MAX_REQUEST_USD_MICROS`, `TENANT_DAILY_USD_MICROS`, `TENANT_MONTHLY_USD_MICROS`, `GLOBAL_DAILY_USD_MICROS`, and `GLOBAL_MONTHLY_USD_MICROS`. The v2 routes use `V2_MAX_REQUEST_USD_MICROS`, `V2_TENANT_DAILY_USD_MICROS`, `V2_TENANT_MONTHLY_USD_MICROS`, `V2_GLOBAL_DAILY_USD_MICROS`, and `V2_GLOBAL_MONTHLY_USD_MICROS`. Defaults are deliberately low; set explicit staging values and never use unlimited values.
7. Deploy only the dedicated Worker using the staging Wrangler environment after explicit owner approval.
8. Verify authenticated `GET /internal/health` returns `schema:2` and `v2_ready:true` only after all six v2 tables and all three triggers exist (the owner credit-grant trigger plus the success-settlement and pre-provider-failure-release triggers); before v2 migration it reports `schema:1` and `v2_ready:false`. Verify unauthenticated requests return 401.
9. Provision the first tenant using a reviewed owner-only procedure. The gateway intentionally has no public tenant-creation endpoint.
10. Use the typed v2 endpoints only after schema v2 is present: `/internal/v2/image/jobs/reserve`, `/internal/v2/image/jobs/status`, `/internal/v2/image/assets/record`, `/internal/v2/hoosha/jobs/reserve`, `/internal/v2/hoosha/jobs/status`, and `/internal/v2/reconciliation/spend`. Tenant routes require the application bearer token, tenant header, and HMAC signature.
11. Image asset bytes must be uploaded to the tenant's configured object store before calling `/internal/v2/image/assets/record`. That route records metadata and finalizes the image job as `succeeded`; do not mark image jobs succeeded through the status route.
12. Use `/internal/v2/spend/settle` only with the separate owner token, domain, tenant, job ID, actual USD micros, evidence reference, and actor ID. Identical replay is idempotent; conflicting replay is rejected.
13. Provision an active tenant. Only after an explicit owner-approved credit allocation, call `/internal/v2/owner/image/credits/grant` with `OWNER_TOKEN`, a unique event key, the approved integer credit amount, and actor ID. The grant ledger trigger creates or increments the tenant account exactly once; replays with the same event are idempotent, conflicting replays are rejected. Do not grant credits during technical setup without owner approval.
14. Use `/internal/v2/image/jobs/get` and `/internal/v2/hoosha/jobs/get` to reconcile ambiguous outcomes; never resubmit a paid job solely because the client timed out.
15. Run integration tests for reserve rollback, duplicate idempotency, tenant isolation, concurrent ceilings, asset metadata recovery, and unknown-cost retention before connecting either application.

## D1 batch atomicity guard pattern
D1 batches are transactional, but a guarded `INSERT ... SELECT ... WHERE ...` or `UPDATE ... WHERE ...` that affects zero rows is not itself a SQL error and does not roll back earlier statements. The v2 Image reserve path therefore uses the database's `image_jobs.status` CHECK constraint as a deliberate failure sentinel (`blocked`) when spend/credit preconditions are not met; the credit-account update relies on the nonnegative balance CHECK, and the reserve-ledger insert is unconditional so uniqueness violations abort the batch. Image asset finalization uses the same invalid-status sentinel if the job, asset, or spend reservation is not in the required state. Do not replace these with post-batch row-count checks alone.
CI verifies this against Wrangler's local D1 engine by applying both migrations, checking all six v2 tables and three triggers, then exercising grant, success-settlement, and pre-provider-failure-release trigger paths. The local smoke database is ephemeral and does not touch the remote staging database.

## Required technical gates before integration
- The CI workflow pins Wrangler CLI to exact version `4.170.0` and validates the staging config with `deploy --dry-run`; it also applies both migrations to an ephemeral local D1 database. Owner-run commands must use `npx --yes wrangler@4.170.0` (never unpinned `npx wrangler`) until a reviewed dependency lockfile replaces this explicit pin.
- CI first runs Wrangler `4.170.0` `deploy --dry-run` against `wrangler.d1-staging.jsonc`, then applies migrations `0001_initial.sql` and `0002_domain_workflows.sql` to a disposable local D1 database with `--local --persist-to .wrangler/d1-ci`. This is not a remote migration. For the real staging database, use the same pinned version and inspect the schema after applying both migrations. Do not apply either migration to `mehr-ai-studio-customers-dev` or any production database.
- Prove D1 batch rollback on a duplicate job insert.
- Prove the same tenant/idempotency key returns the original job only when request hashes match.
- Prove a different tenant cannot access another tenant's job.
- Tenant-scoped reserve/status requests must include `X-Mehr-Tenant`, `X-Mehr-Timestamp` (Unix seconds), and `X-Mehr-Signature` (lowercase hex HMAC-SHA256). The canonical string is `METHOD\\nPATH\\nTENANT_ID\\nTIMESTAMP\\nSHA256_HEX(raw_body)`; the timestamp tolerance is ±300 seconds. The signing key must exist only in the trusted backend and must be distinct from both bearer tokens.
- The HMAC establishes that the trusted backend authorized the tenant value; it does not isolate tenants from a compromised backend that holds the shared signing key. Timestamp freshness is not one-time replay protection; reserve idempotency and guarded state transitions remain necessary.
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
