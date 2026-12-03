# D1 staging gateway — owner runbook

## Purpose
This is a staging-only gateway foundation. It is not connected to Image Studio or Hoosha production traffic.

## Current safety boundary
- Target database: `mehr-ai-studio-staging-isolated` (EU development database).
- No migration has been applied by this repository change.
- No D1 binding has been added to the existing production Worker.
- No token, tenant, provider call, or customer data has been provisioned.
- Keep paid generation disabled.

## Owner-only actions after code review and CI pass
1. Open Cloudflare Dashboard → Workers & Pages → D1 → `mehr-ai-studio-staging-isolated`.
2. Confirm the database name and UUID match the isolated staging database; do not select `mehr-ai-studio-customers-dev` or any production database.
3. Review the migration `cloudflare/d1-migrations/0001_initial.sql` before applying it.
4. Apply the migration only to the isolated staging database. Verify tables `tenants`, `jobs`, and `spend_reservations` exist.
5. Create three independent random secrets of at least 32 characters. Store the application-to-Worker bearer token as `GATEWAY_TOKEN`, the tenant-request HMAC key as `TENANT_SIGNING_SECRET`, and the owner settlement token as `OWNER_TOKEN` on the staging Worker. Keep all three server-only; never paste them into ChatGPT, GitHub source, a browser, or a public issue.
6. Configure staging-only numeric budget variables. Start with deliberately small limits. Never set unlimited values.
7. Deploy only the dedicated Worker using the staging Wrangler environment after explicit owner approval.
8. Verify authenticated `GET /internal/health` returns `{"ok":true,"service":"mehr-d1-staging-gateway","schema":1}`; verify unauthenticated requests return 401.
9. Provision the first tenant using a reviewed owner-only procedure. The gateway intentionally has no public tenant-creation endpoint.
10. Use `POST /internal/v1/jobs/status` with the application token and tenant header for the guarded transitions: prepared→submitting→unknown/submitted/failed. A failed result requires `failure_confirmed=true`; only then may its reservation be released. Unknown outcomes remain charged.
11. Use `POST /internal/v1/spend/settle` only with the separate owner token, actual USD micros, evidence reference, and actor ID. Identical replay is idempotent; conflicting replay is rejected.
12. Run integration tests for reservation rollback, duplicate idempotency, tenant isolation, concurrent ceilings, and unknown-cost retention before connecting either application.

## Required technical gates before integration
- Verify Wrangler config with the repository's pinned Wrangler version.
- Run the SQL migration on an isolated disposable D1 database and inspect the resulting schema.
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
The helper signs the raw-body SHA-256 digest and uses the same newline-delimited canonical format as the Worker. Keep both secrets in backend environment/secret storage only. This helper is not yet wired into Image Studio or Hoosha; that integration remains a separate release gate.
