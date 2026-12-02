# Hoosha MCP runtime core

Status: isolated execution boundary; not yet a live Hoosha connection.

## What this branch implements

- A separate `hoosha_mcp.py` module, avoiding collision with the existing `connectors.py` module.
- An allowlist for the four read-only and four paid Hoosha tools.
- Runtime discovery and basic input-schema checks.
- Paid-operation approval bound to tenant, user, exact arguments, and reviewed credit cost.
- Durable job-store interface with an atomic reservation requirement.
- A non-retryable `unknown` state when the provider call ends without a response.
- Provider generation ID and charged credits retained in the job record.

## Deliberately not implemented yet

- OAuth authorization-code flow, callback handling, and token persistence.
- A concrete database-backed `DurableJobStore`.
- Provider-specific schema mapping or response parsing beyond structured generation IDs.
- Live provider handshake, deployment, or paid generation.

These are blocked on confirming Hoosha's current OAuth metadata, exact remote MCP tool schemas, and supported transport from a separately authorized MEHR staging origin. The connected Hoosha tools available inside ChatGPT are not credentials for the deployed MEHR application.

## Integration sequence

1. Confirm the provider's official MCP endpoint and OAuth protected-resource metadata.
2. Connect one dedicated staging tenant using the provider's supported OAuth flow; store tokens server-side, encrypted and tenant-scoped.
3. Discover remote tools and compare exact schemas against the allowlist. Do not silently adapt schema drift.
4. Implement a database-backed job store with a unique constraint on `(tenant_id, idempotency_key)`.
5. Add a price-review API that obtains the current model/price from Hoosha and produces a short-lived approval receipt bound to the exact request hash.
6. Call only allowlisted tools. Persist the provider generation ID immediately; on ambiguous submission, reconcile with generation history and never resubmit automatically.
7. Test read-only discovery/balance/history first. Run a paid staging test only after an explicit user review and approval of the exact charge.

## Required staging acceptance evidence

- OAuth issuer, audience, redirect URI, state, PKCE and token refresh validated.
- Tenant A cannot read or use Tenant B's tokens or jobs.
- All eight expected tool names and input schemas discovered and reviewed.
- Read-only model list and credit balance succeed.
- Approval is rejected if the user, tenant, tool, request payload, credit amount, or expiry changes.
- A duplicate idempotency key cannot create a second provider call.
- A timeout after submission creates an `unknown` job and requires history reconciliation.
- Provider generation ID, actual charged credits, terminal status, outputs and failure reason are persisted.
- No credentials appear in browser assets, Git, CI logs or application logs.

## Scope protection

This branch does not modify the Live Relay, Image Studio, dashboard, Cloudflare Worker, deployment workflows, or production secrets.
