# ADR-0002: Multimodal Provider Registry, Generation Jobs, and Credit Ledger

- Status: Proposed
- Date: 2026-12-02
- Scope: MEHR AI STUDIO
- Evidence basis: Hoosha's connected MCP tool surface and public product description; this is an external-behavior analysis, not access to Hoosha's private source code or internal UI implementation.

## Context

Hoosha exposes a unified workflow over multiple image, video, music, and speech models. Its connected tool surface demonstrates a useful product pattern:

1. Discover available models and supported parameters before generation.
2. Present a review containing the selected model, output settings, reference inputs, and exact credit cost.
3. Require explicit user approval before a paid generation.
4. Return a generation/job identifier and immediate processing status.
5. Retrieve status and output URLs separately; retain successful outputs in a gallery.
6. Keep model-specific constraints and pricing in a live model catalog rather than assuming every model supports the same settings.

MEHR already has typed Pydantic contracts, a provider adapter, tenant-scoped SQLite persistence, OIDC/JWT primitives, workflow stages, immutable stage checkpoints, and bounded retries. The current provider adapter is text-only and OpenAI-compatible. The product is not yet a hosted browser studio, and live provider integrations remain unverified.

## Decision

Adopt the observed product workflow, not Hoosha's proprietary implementation.

### 1. Provider and capability registry

Introduce provider-neutral contracts:
- Provider: provider identity, adapter version, health/capability discovery.
- ModelCapability: modality, model ID, supported operations, input requirements, aspect ratios, durations, resolutions/qualities, audio support, limits, defaults, and pricing rules.
- GenerationRequest: tenant, user, modality, selected model, prompt, parameters, and references.
- GenerationReview: normalized request, resolved defaults, estimated/maximum charge, and approval expiry.
- GenerationJob: job ID, tenant, provider, model, status, timestamps, attempt, error code, and output asset IDs.
- GeneratedAsset: asset ID, tenant, job ID, media type, storage reference, MIME type, dimensions/duration, checksum, and metadata.

Do not hardcode a global model list in UI components. Populate the catalog through provider adapters or a cached catalog with a recorded retrieval time. Validate requested parameters against the selected model's capability schema before submission.

### 2. Approval and cost preflight

Use a two-step generation lifecycle:

draft -> reviewed -> approved -> queued -> processing -> succeeded | failed | cancelled

- Prompt drafting, model comparison, capability listing, and cost estimation must not incur provider charges.
- Before a paid call, show model, output settings, reference files, limitations, and exact estimated or maximum credits.
- Require explicit approval tied to a hash of the reviewed request. Any material change invalidates approval.
- Never treat available balance as permission to spend.
- Never automatically retry a paid generation unless provider idempotency semantics are known and the same idempotency key is reused.

### 3. Asynchronous job lifecycle

Persist a job before calling the provider. Store provider job IDs and normalized states. Poll or receive provider callbacks through a separate status path. Do not block a web request while a video or other long-running job renders.

Use idempotency keys scoped to tenant and request. Distinguish request accepted by MEHR, provider accepted the job, provider processing, and output delivered and validated.

A timeout after submission is an unknown outcome, not proof of failure. Reconcile by provider job ID or idempotency key before retrying.

### 4. Credit and usage ledger

Implement an append-only ledger rather than a mutable balance alone:
- reservation/hold before provider submission;
- settlement to actual provider cost after delivery;
- release of unused hold;
- explicit refund entry for confirmed provider failure/refund;
- customer charge and margin as separate values;
- provider cost, MEHR sale price, and currency stored independently.

All ledger entries must be tenant-scoped and linked to a job. Use integer minor units or integer credit units; avoid floating-point arithmetic. Record pricing source/version and the catalog timestamp used for the quote.

### 5. Asset library

Store metadata and durable storage references, not expiring provider URLs as the only copy. Validate MIME type, file size, checksum, tenant ownership, and retention policy. The gallery must query only the authenticated tenant's assets. Treat provider output URLs as temporary until safely copied to controlled storage.

### 6. Security and tenant isolation

Reuse the existing verified request identity boundary. Derive tenant IDs only from verified server-side authentication context, never from user-supplied request fields. Enforce tenant scope on jobs, assets, ledger entries, references, and history. Keep provider credentials server-side and separate from customer tokens. Add audit events for approvals, provider submissions, settlements, and administrative changes.

## MEHR implementation sequence

### P0 — Preserve and verify existing foundation
- Keep existing typed contracts, OIDC/JWT verifier, tenant-scoped store, and workflow checkpoints.
- Confirm the current PR head and CI before implementation.
- Keep local stdio separate from any future hosted HTTP deployment.

### P1 — Sellable text workflow and account controls
- Complete real-provider validation in a supported server environment.
- Finish real issuer/live-token and cross-tenant HTTP tests before public multi-user deployment.
- Add per-tenant usage accounting and limits for the existing text provider.

### P2 — First media vertical: image generation
- Add the capability registry and one image-provider adapter.
- Add review/approval, job state, asset validation, and gallery persistence.
- Test invalid parameters, duplicate submission, timeout reconciliation, provider failure, tenant isolation, and ledger settlement.

### P3 — Video, speech, and music
- Add each modality only through a provider adapter that declares its real constraints and pricing.
- Add async status reconciliation and durable output storage.
- Do not expose a model until its live integration and billing behavior pass tests.

### P4 — Browser studio
- Build a Persian-first, responsive workspace with a unified prompt composer, model selector, capability-aware controls, review/approval step, job history, and asset gallery.
- Keep UI independent from provider-specific request schemas.

## Consequences

Positive: providers can be added without rewriting product workflows; model constraints and prices are explicit; paid operations are auditable; tenant data, usage, and assets remain isolated; the same backend can support MCP, web UI, and mobile clients.

Costs and risks: a ledger, job reconciler, and durable asset storage add implementation work. Provider APIs differ, so preserve provider-specific metadata alongside normalized fields. Price estimates can change between review and provider acceptance; record quote version and reconcile the final amount. No production claim is valid until live provider, payment, storage, and isolation tests pass.

## Explicit non-goals

- Do not copy Hoosha's private code, visual assets, branding, prompts, or undocumented implementation.
- Do not claim access to Hoosha's web UI source or backend internals.
- Do not add all modalities at once.
- Do not launch public multi-tenant HTTP hosting before existing security gates are proven.