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
5. Create a random server-to-server token of at least 32 characters. Store it only as the staging Worker secret `GATEWAY_TOKEN`; never paste it into ChatGPT, GitHub source, a browser, or a public issue.
6. Configure staging-only numeric budget variables. Start with deliberately small limits. Never set unlimited values.
7. Deploy only the dedicated Worker using the staging Wrangler environment after explicit owner approval.
8. Verify authenticated `GET /internal/health` returns `{"ok":true,"service":"mehr-d1-staging-gateway","schema":1}`; verify unauthenticated requests return 401.
9. Provision the first tenant using a reviewed owner-only procedure. The gateway intentionally has no public tenant-creation endpoint.
10. Run integration tests for reservation rollback, duplicate idempotency, tenant isolation, concurrent ceilings, and unknown-cost retention before connecting either application.

## Required technical gates before integration
- Verify Wrangler config with the repository's pinned Wrangler version.
- Run the SQL migration on an isolated disposable D1 database and inspect the resulting schema.
- Prove D1 batch rollback on a duplicate job insert.
- Prove the same tenant/idempotency key returns the original job only when request hashes match.
- Prove a different tenant cannot access another tenant's job.
- Add typed job transition, reconciliation, and evidence-backed settlement operations.
- Add request signing or an equivalent tenant-identity mechanism between the Python service and this Worker; the shared bearer secret alone is not a complete tenant identity system.
- Confirm actual provider USD usage independently; this gateway's quote is an owner-supplied upper bound, not a live price feed.

## Stop conditions
Stop and do not deploy if the selected database UUID differs, any secret would be exposed to a client, Wrangler resolves a production binding, migration rollback is unproven, or any paid operation is enabled.
