# ADR 0003: Shared persistent storage for Image Studio and Hoosha

- Status: Proposed — staging proof required before adoption
- Date: 2026-12-03
- Scope: Image Studio jobs/assets metadata, Hoosha MCP jobs/approvals/spend reservations, tenant-scoped application records

## Context

The current Python persistence implementations use local SQLite files. They are suitable for a single process on a persistent mounted volume, but they do not provide safe shared state across multiple application instances. A local filesystem may also be ephemeral in a hosted deployment. Image Studio and Hoosha need durable idempotency, one-time approval consumption, monetary reservation, and tenant isolation.

Cloudflare account inspection on 2026-12-03 found two D1 databases:
- `mehr-ai-studio-customers-dev` — UUID `8778ebf6-47eb-4d46-89d9-ce762fc77e64`, jurisdiction `eu`, zero tables.
- `mehr-ai-studio-staging-isolated` — UUID `7ce6bc19-ee43-4fb6-980c-c87b9dcb3342`, zero tables.

The current `mehr-ai-studio` Worker settings have no D1 binding. No schema, migration, or D1 write has been applied.

## Decision under evaluation

Use Cloudflare D1 as the first shared relational persistence candidate for the staging MVP, accessed through a narrowly scoped internal Worker gateway with a D1 binding. Do not give the Python application a broad Cloudflare account token, and do not expose a generic SQL endpoint.

The gateway should expose only typed operations needed by the application, such as:
- reserve a tenant-scoped job and its spend reservation;
- transition a job to submitting/unknown/submitted;
- list tenant-scoped reconciliation candidates;
- settle a reservation with verified invoice/usage evidence and operator identity;
- read a tenant-scoped job or asset metadata record.

The Python service authenticates to this internal gateway using a dedicated server-to-server secret. This secret is separate from the browser owner token and must never be embedded in browser assets or sent to clients. The Worker holds the D1 binding; the Python service never receives the D1 database credential or Cloudflare API token.

Use parameterized D1 prepared statements only. The Worker should use D1 `batch()` for dependent writes that must commit or roll back together. Do not send `BEGIN`, `COMMIT`, or `ROLLBACK` through D1; D1 manages transactions. Avoid read-then-write checks that can race. Enforce budget limits through atomic guarded writes and database constraints, and prove that a failed reservation rolls back the job insert.

## Why D1 is the current candidate

- It is relational SQL storage with SQLite semantics, reducing the conceptual gap from the existing Python SQLite stores.
- An EU-jurisdiction development database already exists in the account.
- D1 supports batched statements; the Worker binding's batch operation runs statements in one SQLite transaction.
- It avoids introducing a second database vendor and a separate paid hosting dependency for the MVP.

Official references:
- D1 query methods and transaction guidance: https://developers.cloudflare.com/d1/best-practices/query-d1/
- D1 batch and database API: https://developers.cloudflare.com/d1/worker-api/d1-database/
- D1 API query endpoint: https://developers.cloudflare.com/api/resources/d1/subresources/database/methods/query/
- D1 limits and throughput: https://developers.cloudflare.com/d1/platform/limits/
- D1 pricing: https://developers.cloudflare.com/d1/platform/pricing/

## Alternatives considered

1. **Keep local SQLite.** Lowest change cost, but only acceptable for one process with a persistent mounted volume. Not the target shared multi-instance design.
2. **Direct D1 REST API calls from Python.** Technically possible, but it puts a Cloudflare D1 Read/Write API token in the Python runtime and expands the secret-handling surface. Prefer a typed Worker gateway with a D1 binding.
3. **Durable Objects with SQLite.** Strong per-entity transactional coordination, but introduces object routing/sharding and a different data model. Revisit if per-tenant serialized workflows become the dominant requirement.
4. **Managed PostgreSQL.** Mature relational option, but introduces a new vendor, credentials, network and likely payment/account requirements. Revisit if D1 limits or query semantics fail the workload.

## Required staging proof before adoption

1. Add a dedicated staging Worker environment/gateway and bind only the EU development D1 database. Do not add a production binding as part of this ADR.
2. Create versioned migrations for tenant, job, approval, spend reservation, settlement evidence, and asset metadata tables. Use unique constraints for tenant/idempotency and one-time approval IDs.
3. Implement only typed gateway operations; reject arbitrary SQL, unknown operation names, oversized payloads, and unauthenticated calls.
4. Prove atomicity: reserve spend + insert job in one batch; force a budget or uniqueness failure and verify neither write remains.
5. Prove isolation: tenant A cannot read, settle, or mutate tenant B records, even with guessed job IDs.
6. Prove concurrency: simultaneous duplicate idempotency keys and simultaneous budget reservations cannot exceed configured ceilings.
7. Prove recovery: ambiguous provider outcomes remain counted as unknown; settlement requires verified invoice/usage evidence and an operator identity.
8. Test migration rollback/recovery, backup/restore, bounded pagination, and D1 limits under representative load.
9. Keep local SQLite as a supported development/test adapter until staging integration evidence is complete.

## Rollout and safety gates

- No D1 tables or migrations have been created by this ADR.
- No D1 binding, Worker gateway, service token, or production setting has been changed.
- No existing SQLite data is copied or deleted.
- Do not switch production traffic until the staging proof passes and the owner explicitly approves the migration and deployment.
- Keep provider-paid operations disabled until both the spend controls and shared persistence are verified end-to-end.

## Open decisions

- Confirm the exact hosting location and runtime for the Python MCP service.
- Confirm whether the Worker gateway will be a separate staging Worker or a staging environment of the existing Worker.
- Confirm D1 free/paid allowance and expected read/write usage before any scale commitment.
- Decide retention, deletion, backup, and data-export policies for customer jobs and provider billing evidence.
