# Competitor Integration Plan — 2026-12-03

## Scope and evidence

This plan is based on direct inspection of the current `main` source tree and selected upstream repository license files. It is an architecture and integration decision record, not a claim that external code has been integrated or that live services have been tested.

Current repository baseline:
- `src/mehr_ai_studio/ai_stack.py`: Pydantic model catalogue, task matching, provider-neutral metadata, and bounded parallel dispatch.
- `src/mehr_ai_studio/connectors.py`: async OpenAI-compatible adapter and environment-bound endpoint/key selection.
- `src/mehr_ai_studio/provider.py`: synchronous OpenAI-compatible generation adapter with bounded retry policy.
- `src/mehr_ai_studio/realtime/contracts.py`: voice/vision/avatar capability contracts, consent defaults, and fail-closed capability negotiation.
- `src/mehr_ai_studio/realtime/livekit_tokens.py`: short-lived room-scoped LiveKit JWT issuance with explicit grants.
- `src/mehr_ai_studio/workflow_engine.py`: typed synchronous stages and lifecycle transitions.
- `cloudflare/worker.mjs`: authenticated, origin-restricted text generation endpoint using Workers AI.

## Architecture findings

### Existing strengths to preserve
1. The AI catalogue already separates capability metadata from operational status. Keep `catalog_only`, `configured`, and `tested` distinct; a catalogue entry must never be represented as operational without an integration test.
2. Connector credentials are injected from trusted environment configuration, not from model-supplied endpoint metadata. Preserve this SSRF/credential-boundary design.
3. Realtime consent defaults to off and the capability negotiation fails closed. Preserve explicit microphone/camera/avatar consent and bounded frame sampling.
4. LiveKit tokens are short-lived and room-scoped. Keep API secrets server-side and retain least-privilege publish grants.
5. Workflow lifecycle states already include waiting approval, failure, cancellation, and retry from failure. Build persistence/checkpointing around this instead of replacing it with a large orchestration framework immediately.

### Gaps confirmed by source inspection
1. A LiveKit token issuer is not a LiveKit Agents runtime. The inspected repository contains token issuance and provider-neutral contracts, but this review did not find an integrated session worker that receives microphone tracks, samples camera frames, calls a realtime model, handles interruption, and streams speech back.
2. `connectors.py` and `provider.py` implement overlapping OpenAI-compatible request paths. Consolidate only after adding parity tests for retries, timeouts, response validation, endpoint trust, and secret handling.
3. The current Worker endpoint is a bounded text-generation endpoint. It does not itself implement realtime media sessions, a model marketplace, persistent workflow execution, or credit settlement.
4. Workflow stages are synchronous and in-process. Durable stage checkpoints, resumability after process restart, and a persisted execution queue require separate implementation.
5. Catalogue metadata can describe modalities and verification status, but a status transition to `tested` must be backed by reproducible adapter smoke/integration tests and timestamped evidence.

## External project decisions

| Project | License inspected | Decision | Target |
|---|---|---|---|
| LiveKit Agents | Apache-2.0 | First candidate for a dedicated realtime runtime spike; integrate through an adapter boundary | Voice + camera session runtime |
| Pipecat | BSD-2-Clause | Alternative runtime and reference implementation; do not run both stacks in production initially | Compare transport, interruption, frame pipeline |
| LiteLLM | MIT for core; enterprise subtree has separate license | Candidate for provider breadth after compatibility and dependency audit | Provider adapter consolidation |
| ComfyUI | GPL-3.0 | Treat as separate optional service/process; no source incorporation until distribution and copyleft obligations are reviewed | Media workflow execution |
| Dify | Modified Apache-2.0 with additional multi-tenant and branding conditions | Architecture study only for now; no direct code reuse in hosted multi-tenant product without written clearance | Workflow UX, provider registry, observability |
| Open WebUI | Custom license with branding conditions | UX study only; do not remove/replace branding or copy source into a white-label product without permission | Chat UX patterns |

Upstream repositories:
- https://github.com/livekit/agents
- https://github.com/pipecat-ai/pipecat
- https://github.com/BerriAI/litellm
- https://github.com/Comfy-Org/ComfyUI
- https://github.com/langgenius/dify
- https://github.com/open-webui/open-webui

## Implementation sequence

### P0 — realtime runtime proof (no production switch)
Create a small isolated adapter spike using LiveKit Agents:
- server-side room/token creation remains behind the existing MEHR service boundary;
- bind authenticated MEHR user/tenant identity to a unique room and participant identity;
- microphone and camera remain off until explicit session consent is recorded;
- voice-only mode and voice+vision mode are negotiated against actual provider capabilities;
- camera frame sampling obeys the existing per-session limit;
- verify speech-to-text/input, model response, text-to-speech/output, interruption, disconnect, and cleanup;
- do not expose provider keys to browser/mobile clients;
- do not claim continuous video unless the selected model/runtime supports it and tests prove it.

Acceptance: automated adapter contract tests plus a documented live smoke test in a configured environment. Until then, the adapter status remains `configured` or `catalog_only`, never `tested`.

### P1 — provider abstraction decision
Build a parity test matrix for current `provider.py` and `connectors.py`. Evaluate LiteLLM behind a feature flag or separate adapter. Do not replace current adapters until the candidate passes:
- endpoint allowlisting and no credential forwarding to untrusted hosts;
- timeout and retry behavior;
- response schema normalization;
- provider/model identity attribution;
- error classification and redaction;
- unit tests with mocked transports and at least one authorized live provider smoke test.

### P2 — durable workflow execution
Extend the current stage registry with persisted run IDs, stage input/output hashes, attempt counts, timestamps, cancellation, approval checkpoints, and restart-safe resume. Start with SQLite/D1-backed interfaces and deterministic tests. Adopt LangGraph only if conditional branching and checkpoint complexity exceed the internal runner.

### P3 — media generation
Keep media generation as a provider-neutral job interface. Compare ComfyUI as an optional external worker rather than embedding its full runtime into the Cloudflare Worker. Require job status, callback/polling, output provenance, storage policy, and credit reservation/settlement tests.

### P4 — credit and tenant safety
Before enabling customer billing:
- reserve credits atomically before provider spend;
- settle only on verified successful completion;
- release reservations on safe pre-provider failure;
- use idempotency keys for callbacks/retries;
- enforce per-tenant limits and audit ledger invariants;
- never treat a UI counter as the accounting source of truth.

## Merge and release gates

- This document is a research artifact only; it does not change runtime behavior.
- All implementation work must start from current `main` on a short-lived branch and use an independent PR.
- No wholesale vendor fork or large framework migration.
- Keep a software bill of materials / dependency-license inventory for every newly introduced dependency.
- Any external source copied into the repository must retain required copyright/license notices and be recorded with upstream URL, version/commit, local modifications, and tests.
- No secrets, paid API keys, personal data, or production tenant data in tests or commits.
- Do not merge or deploy until CI passes on the exact PR head and relevant staging smoke tests pass.

## Current conclusion

The highest-value first integration is a bounded LiveKit Agents runtime proof, because MEHR already has the token issuer and realtime contracts but lacks a proven end-to-end session runtime in the inspected source. The second decision is provider adapter consolidation. Avoid adopting multiple overlapping frameworks at once.
