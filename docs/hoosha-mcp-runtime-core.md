# Hoosha MCP runtime core

Status: isolated execution boundary; not yet a live Hoosha connection.

## What this branch implements

- A separate `hoosha_mcp.py` module, avoiding collision with the existing `connectors.py` module.
- An allowlist for the four read-only and four paid Hoosha tools.
- Runtime discovery with recursive strict JSON-schema validation for types, nested objects/arrays, required fields, enums, bounds and `additionalProperties`; unsupported schema keywords fail closed.
- HMAC-signed server-issued approval receipts bound to tenant, user, tool, canonical request hash, quoted credits, quote ID and expiry. The signing secret is server-only.
- `SQLiteDurableJobStore` with atomic `BEGIN IMMEDIATE` reservations, unique `(tenant_id,idempotency_key)` and unique `approval_id` constraints.
- Explicit `submitting` and `unknown` states; interrupted jobs can be listed for reconciliation and are never automatically resubmitted.
- Provider generation ID and charged credits retained in the job record.

## Deliberately not implemented yet

- OAuth authorization-code flow, callback handling, and token persistence.
- A live Hoosha quote adapter that obtains and cryptographically/authoritatively verifies the provider's current cost before the server issues a receipt. `TrustedCostQuote` is an internal server-side contract, not a client API; paid calls must remain disabled until a trusted quote source is connected.
- USD spend controls are not implemented on this branch. `TrustedCostQuote.credits` is an internal application-credit amount, not USD; it does not enforce per-request, tenant daily/monthly, or global daily/monthly monetary limits. Do not treat credits as a financial ceiling.
- Multi-replica/shared-database storage. The SQLite implementation is for a single instance on a persistent mounted volume; shared transactional storage needs a separate adapter and integration tests.
- Automatic provider-history reconciliation. The store exposes `prepared`/`submitting`/`unknown` candidates, but matching them against Hoosha generation history still requires the live provider adapter.
- OAuth authorization-code flow, callback handling, encrypted token persistence, live provider handshake, deployment, or paid generation.

These are blocked on confirming Hoosha's current OAuth metadata, exact remote MCP tool schemas, and supported transport from a separately authorized MEHR staging origin. The connected Hoosha tools available inside ChatGPT are not credentials for the deployed MEHR application.

## Integration sequence

1. Confirm the provider's official MCP endpoint and OAuth protected-resource metadata.
2. Connect one dedicated staging tenant using the provider's supported OAuth flow; store tokens server-side, encrypted and tenant-scoped.
3. Discover remote tools and compare exact schemas against the allowlist. Do not silently adapt schema drift.
4. Configure `SQLiteDurableJobStore` on a persistent single-instance volume; for multiple replicas, implement and test a shared transactional store with the same unique constraints.
5. Implement a trusted quote adapter that reads the current price from Hoosha. Only the server may pass a verified quote to `ApprovalAuthority.issue`; never expose the signing secret or quote-issuance operation to the browser/client.
6. Call only allowlisted tools. Persist the provider generation ID immediately; reconcile `prepared`/`submitting`/`unknown` jobs against generation history and never resubmit automatically.
7. Test read-only discovery/balance/history first. Keep paid generation disabled until trusted quotes, durable receipt consumption, OAuth, and staging evidence are complete.

## Required staging acceptance evidence

- OAuth issuer, audience, redirect URI, state, PKCE and token refresh validated.
- Tenant A cannot read or use Tenant B's tokens or jobs.
- All eight expected tool names and input schemas discovered and reviewed.
- Read-only model list and credit balance succeed.
- Approval signatures are rejected if tampered, expired, replayed, or used by another tenant/user/tool/payload/quoted cost.
- Concurrent duplicate idempotency reservations and reuse of a one-time approval ID are rejected by the SQLite unique constraints.
- A crash before provider submission leaves `prepared` or `submitting` for reconciliation; a timeout after submission creates an `unknown` job. No automatic retry is allowed.
- Provider generation ID, actual charged credits, terminal status, outputs and failure reason are persisted.
- No credentials appear in browser assets, Git, CI logs or application logs.

## Scope protection

This branch does not modify the Live Relay, Image Studio, dashboard, Cloudflare Worker, deployment workflows, or production secrets.


For the current implementation, set `HOOSHA_APPROVAL_SIGNING_SECRET` only in the server secret store (at least 32 bytes). Keep `SQLiteDurableJobStore` on a persistent volume. These settings alone do not enable paid generation: no live trusted quote provider or Hoosha OAuth session is connected yet.
