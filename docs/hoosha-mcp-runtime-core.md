# Hoosha MCP runtime core

Status: isolated execution boundary; not yet a live Hoosha connection.

## What this branch implements

- A separate `hoosha_mcp.py` module, avoiding collision with the existing `connectors.py` module.
- An allowlist for the four read-only and four paid Hoosha tools.
- Runtime discovery with recursive strict JSON-schema validation for types, nested objects/arrays, required fields, enums, bounds and `additionalProperties`; unsupported schema keywords fail closed.
- HMAC-signed server-issued approval receipts bound to tenant, user, tool, canonical request hash, internal credits, and a USD quote's provider/model, pricing version/source, maximum USD micros and expiry. The signing secret is server-only.
- `SQLiteDurableJobStore` with atomic `BEGIN IMMEDIATE` reservations, unique `(tenant_id,idempotency_key)` and unique `approval_id` constraints. For paid jobs, the durable job and USD budget reservation are inserted in the same transaction.
- Explicit `submitting` and `unknown` states; interrupted jobs can be listed for reconciliation and are never automatically resubmitted.
- Provider generation ID and charged credits retained in the job record.
- `hoosha_spend.py` adds server-owned USD quote validation, an owner-maintained price-table adapter, and integer-micros request/tenant daily/monthly/global daily/monthly ceilings.
- Provider timeouts and successful responses without authoritative USD usage retain the reservation as `unknown`; the budget remains counted conservatively.

## Deliberately not implemented yet

- OAuth authorization-code flow, callback handling, and token persistence.
- A live Hoosha billing feed or provider-issued invoice/usage reconciliation adapter. The current environment price table is owner-maintained and must be checked against Hoosha's current published/contract price before use; it is not a live feed and must not be described as authoritative provider billing.
- Automated provider invoice ingestion and provider-history matching. The local store now exposes `list_spend_reconciliation()` and `settle_spend(...)`; settlement requires a verified invoice/usage evidence reference and operator identity, and conflicting replays are rejected. This is a local owner operation, not a public HTTP endpoint.
- `TrustedCostQuote.credits` remains an internal application-credit amount, not USD. Only `TrustedUsdQuote` and `SQLiteHooshaSpendBudget` enforce monetary ceilings.
- Multi-replica/shared-database storage. The SQLite implementation is for a single instance on a persistent mounted volume; shared transactional storage needs a separate adapter and integration tests.
- Automatic provider-history reconciliation. The store exposes `prepared`/`submitting`/`unknown` candidates, but matching them against Hoosha generation history still requires the live provider adapter.
- OAuth authorization-code flow, callback handling, encrypted token persistence, live provider handshake, deployment, or paid generation.

These are blocked on confirming Hoosha's current OAuth metadata, exact remote MCP tool schemas, and supported transport from a separately authorized MEHR staging origin. The connected Hoosha tools available inside ChatGPT are not credentials for the deployed MEHR application.

## Integration sequence

1. Confirm the provider's official MCP endpoint and OAuth protected-resource metadata.
2. Connect one dedicated staging tenant using the provider's supported OAuth flow; store tokens server-side, encrypted and tenant-scoped.
3. Discover remote tools and compare exact schemas against the allowlist. Do not silently adapt schema drift.
4. Configure `SQLiteDurableJobStore` on a persistent single-instance volume; for multiple replicas, implement and test a shared transactional store with the same unique constraints.
5. Configure the owner-maintained `HOOSHA_USD_PRICE_TABLE` JSON object (keys such as `generate_image:hoosha-v1`, values are positive integer USD micros) plus `HOOSHA_PRICE_PROVIDER_ID`, `HOOSHA_PRICE_VERSION`, and `HOOSHA_PRICE_SOURCE` on the server. Verify each model/tool upper bound against the provider's current contract/invoice before use. This is not a live provider price API. Only the server may pass a quote to `ApprovalAuthority.issue`; never expose quote issuance or signing secrets to clients.
6. Configure `HOOSHA_MAX_REQUEST_USD_MICROS`, `HOOSHA_TENANT_DAILY_USD_MICROS`, `HOOSHA_TENANT_MONTHLY_USD_MICROS`, `HOOSHA_GLOBAL_DAILY_USD_MICROS`, and `HOOSHA_GLOBAL_MONTHLY_USD_MICROS` in the server secret/config store.
7. Call only allowlisted tools. Persist the provider generation ID immediately; reconcile `prepared`/`submitting`/`unknown` jobs against generation history and never resubmit automatically.
8. Test read-only discovery/balance/history first. Keep paid generation disabled until pricing values are owner-verified, invoice settlement/reconciliation exists, OAuth and shared persistence are tested, and staging evidence is complete.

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


For the current implementation, set `HOOSHA_APPROVAL_SIGNING_SECRET` only in the server secret store (at least 32 bytes). Keep `SQLiteDurableJobStore` on a persistent volume. These settings alone do not enable paid generation: the configured quote table is not a live provider price feed, and no Hoosha OAuth session or provider billing-history connector is connected yet.
