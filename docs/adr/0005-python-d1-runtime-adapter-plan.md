# ADR 0005 — Python runtime integration with the D1 gateway

- Status: Proposed implementation plan; no application runtime has been switched.
- Date: 2026-12-03
- Depends on: ADR 0004 and the typed D1 v2 gateway on the staging branch.

## Decision

Do not replace the current SQLite stores by mechanically swapping database connections. The Image Studio and Hoosha persistence contracts are transaction-oriented and have different trust boundaries. Implement explicit gateway-backed persistence adapters behind opt-in runtime configuration, preserve SQLite as the default, and do not dual-write. An environment must have exactly one authoritative store for each workflow.

The existing `D1GatewayClient` is a typed HTTP client, not a drop-in implementation of either current store. The gateway must remain HTTPS-only, server-to-server, HMAC-signed with a fresh nonce per request, and inaccessible from browser/mobile clients.

## Verified compatibility gaps

### Image Studio

The current `ImageGenerationManager` owns SQLite transactions directly. Its job creation transaction coordinates:
- tenant idempotency lookup and request equivalence;
- USD spend reservation;
- available-to-reserved credit movement;
- unique credit-ledger reserve event;
- image job insertion.

The provider execution path later persists the `running` transition, uploads image bytes to the configured asset store, and then writes asset metadata, settles reserved credits, and transitions the job to `succeeded`.

The D1 v2 API provides typed reserve/status/read/asset-record operations. The staging gateway now also exposes tenant-scoped asset listing, individual asset metadata lookup, and credit-balance reads (`/internal/v2/image/assets/list`, `/internal/v2/image/assets/get`, `/internal/v2/image/credits/balance`), with bounded inputs and client/Worker regression coverage. Hoosha recovery listing is available through `/internal/v2/hoosha/jobs/reconcile` for prepared/submitting/unknown jobs. These read primitives are validated locally; the Python Image manager remains synchronous and still assumes local SQLite for multiple transaction boundaries and state transitions. Therefore a safe adapter requires a deliberate persistence boundary and a review of every method that reads or mutates these records. A partial adapter that leaves even one authoritative read on SQLite would create split-brain state.

D1 v2 records asset metadata only. Image bytes must still be written to the configured object store before the D1 asset-record operation. If the metadata transaction fails after upload, the object is an orphan candidate and must be reconciled/cleaned without calling the image provider again.

The current Image Studio pipeline uses statuses such as `queued`, `running`, `succeeded`, `failed`, and `reconcile_required`. The D1 API must be mapped explicitly to these states; success must only be finalized through asset recording, never through the ordinary status endpoint.

### Hoosha

The current `SQLiteDurableJobStore` transaction coordinates the tenant idempotency key, one-time approval ID consumption, durable job insertion, and local USD spend reservation. Its approval receipt is signed and verified by the application before the provider call.

The D1 v2 Hoosha reserve endpoint enforces unique approval-ID consumption and stores the job/spend reservation, but it does not mint or cryptographically verify the signed approval receipt. The Python application must continue to verify the receipt signature, tenant/user/tool/request binding, quote, and expiry before calling the D1 reserve endpoint. The signing secret must remain server-side.

Hoosha job state must be durably advanced to `submitting` before invoking the remote provider. Ambiguous transport/provider outcomes must become `unknown`; no automatic resubmission is permitted. Provider result metadata and charged internal credits must be persisted through the typed status operation.

The existing Hoosha API is asynchronous while the current D1 HTTP client is synchronous. Do not block the event loop. The D1 staging branch contains a `D1HooshaJobStore` adapter using `asyncio.to_thread` to offload typed client calls. It does not retry and does not fall back to SQLite. Result persistence accepts only bounded JSON mappings (or SDK `structuredContent`) and omits opaque SDK objects rather than risking a post-provider persistence failure. Record decoding is strict about identity strings, integer credit values, and known job states. The adapter rejects generic `failed` updates because that state must not be interpreted as proof of a confirmed pre-provider failure; explicit evidence-backed failure handling remains separate work. The adapter is tested against a fake typed client. A composition factory now constructs one adapter instance and injects that same instance as both `job_store` and `spend_budget`, with paid operations disabled by default. This is a tested composition seam, not yet application runtime selection or live D1 wiring; the Hoosha runtime module remains in a separate PR. Because the synchronous HTTP client runs inside `asyncio.to_thread`, cancelling the awaiting coroutine does not stop a request already running in its worker thread: a reserve may still commit as `prepared` after the caller receives cancellation. The prepared/submitting/unknown recovery listing must be used to reconcile this outcome; callers must not retry with a new idempotency key. This cancellation behavior is covered by a regression test. Real remote D1 outcomes remain unverified.

## Required implementation sequence

1. Define persistence protocols around complete domain operations, not individual SQL statements. Keep provider execution, approval verification, and object storage outside the persistence adapter. The required tenant-scoped read routes were added and validated in Worker/client CI on 2026-12-03; this does not constitute a runtime adapter.
2. Implement an Image Studio D1 adapter that covers every authoritative operation used by the manager: reserve, state transition, job read, asset record/read/list, and credit balance/ledger read. If the gateway lacks a required typed operation, add that route first; do not fall back to SQLite.
3. Implement and integrate the Hoosha D1 adapter covering reserve, update, and tenant-scoped read/reconciliation. Initial adapter foundation exists on the D1 staging branch; next integration must pass the same adapter instance as both `job_store` and the connector's spend-control capability marker so D1 alone owns the atomic USD reservation. Preserve application-side approval receipt verification before reserve. Do not enable the connector until D1 staging is owner-activated and cancellation/timeout reconciliation tests pass.
4. Add explicit runtime selection such as `MEHR_IMAGE_PERSISTENCE=sqlite|d1` and `HOOSHA_PERSISTENCE=sqlite|d1`. Default to `sqlite`. If D1 is selected but URL, tokens, or tenant identity are missing, fail closed at startup. Never silently fall back to SQLite.
5. Keep paid generation disabled until real staging D1 acceptance, storage integration, provider cost evidence, and OAuth/session tests pass.
6. Do not enable automatic migration of existing SQLite rows. A separate export/import and reconciliation plan with backup and count/hash verification is required before any data migration.
7. Do not dual-write. Rollback means explicitly switching the environment back to its previous authoritative SQLite store only when no D1-authoritative jobs are in flight and data ownership is unambiguous.

## Acceptance criteria before enabling either adapter

- Unit contract tests run the same domain scenarios against SQLite and the D1 adapter.
- Identical idempotency replay returns the same job; changed request hash conflicts.
- Concurrent duplicate requests cannot consume credits or approval IDs twice.
- Tenant isolation is proven for reserve, read, status, assets, and reconciliation.
- Spend and credit reservations are atomic with job creation; forced failures leave no partial reservation.
- Provider timeout leaves an unknown/reconciliation state and never triggers an automatic provider retry.
- Image success requires durable object upload followed by atomic asset metadata and credit settlement; failure between these steps is recoverable without a second provider call.
- Hoosha signed approval validation remains mandatory and is tested for tampering, expiry, tenant/user/tool/request mismatch, and replay.
- No D1 failure causes an implicit SQLite fallback.
- Real isolated Cloudflare D1 staging tests pass, including migrations, rollback, concurrency, and recovery.
- No paid provider request is needed to validate reserve, status, and reconciliation behavior.

## Explicit non-goals

- No production database switch, remote migration, Worker deployment, D1 binding, secrets change, data copy, or merge.
- No paid image/video/music generation.
- No claim that current local Worker tests prove live Cloudflare D1 behavior.
