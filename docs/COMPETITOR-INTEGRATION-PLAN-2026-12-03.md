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


## Upstream implementation patterns inspected

The following upstream example files were inspected directly to move beyond repository-level comparisons:

- LiveKit Agents: `examples/expressive_agent/agent.py`, `examples/frontdesk/agent.py`, and `examples/avatar/agent.py`.
- Pipecat: `examples/getting-started/06-voice-agent.py` and `examples/realtime/realtime-azure-voice-live.py`.
- LiteLLM: `litellm/router.py`.
- ComfyUI: `server.py`.

### LiveKit Agents pattern

The LiveKit examples compose an `AgentServer`, `AgentSession`, and typed `Agent` with explicit STT, LLM, and TTS services. The expressive-agent example configures turn detection, adaptive interruption, and preemptive generation. The front-desk example demonstrates async function tools, tool errors, stateful user data, and evaluation judges. The avatar example shows a separate avatar session lifecycle and RPC-controlled actions.

MEHR should map this to a provider-neutral session contract and an isolated LiveKit adapter. Keep tenant authorization, consent, session limits, and tool permission checks in MEHR's own boundary. Do not copy example business logic or hard-code the example's external providers.

### Pipecat pattern

The Pipecat voice example uses a linear processor pipeline:
transport input → STT → user context aggregator → LLM → TTS → transport output → assistant context aggregator.
It supports multiple transports, including LiveKit, and runs the pipeline under a worker lifecycle with connection/disconnection handlers. Its realtime example also demonstrates function-call callbacks and a realtime voice service.

This is a strong alternative architecture if MEHR needs transport portability or a transparent processor graph. Do not add Pipecat alongside LiveKit Agents in the first production path; implement the same MEHR session contract against one runtime, then compare measured latency, interruption quality, camera support, operational complexity, and provider cost.

### LiteLLM Router pattern

The inspected Router interface exposes deployment pools, retries, fallbacks, cooldowns, health checks, routing strategies, concurrency limits, and budget-related configuration. This is materially broader than the current MEHR connector adapter. However, the router file alone does not establish that every feature is available under the core MIT license; enterprise paths and dependencies require a scoped license review. Start with a minimal adapter proof, not the full proxy product.

### ComfyUI job pattern

The inspected server source includes job status lookup, queue inspection, cancellation, and workflow metadata handling. This supports an external-worker design: MEHR submits a validated workflow, persists an external job ID, polls or receives completion events, verifies output files, then settles credits. ComfyUI must not be trusted as the accounting authority; MEHR owns reservations and ledger transitions.

## Runtime spike decision

The first implementation spike should answer five measurable questions before any production integration:
1. Can an authenticated MEHR session create and close a LiveKit AgentSession without exposing provider credentials?
2. Can the selected voice provider support Persian speech recognition and synthesis at acceptable quality and latency?
3. Can the chosen model accept camera frames or sampled images in the exact mode requested by the user?
4. Are interruption, reconnect, cancellation, and tool-call authorization reliable?
5. What is the measured per-minute cost and what fallback behavior occurs when a provider is unavailable?

No answer should be marked passed until there is test output or a dated, reproducible live smoke-test record.


## Iranian market scan — public evidence, 2026-12-03

This is a source-backed shortlist, not an exhaustive census of every Iranian AI product. Counts and feature claims below are vendor-published or vendor-comparison claims and have not been independently load-tested.

| Platform | Publicly evidenced positioning | MEHR-relevant patterns to inspect | Evidence |
|---|---|---|---|
| 1xAI | Persian chat, image/video tools, API and developer model comparison | Multi-product catalogue, model discovery, API docs, pricing and service status | https://1xai.ir/providers |
| AvalAI | Multi-provider AI API listed in the 1xAI comparison | Provider aggregation, model catalogue and API onboarding | https://avalai.ir/ |
| NetArz / Gisoo | OpenAI-compatible API, Persian AI app, model catalogue; Gisoo is described as the same account/wallet family | Regional endpoint, streaming/WebSocket, model and price discovery, shared account/wallet | https://netarz.ir/ai-api and https://netarz.ir/gisoo |
| Hibana Cloud | API documentation for chat, image, video, audio, embeddings and speech endpoints | Breadth of modalities, idempotency, rate limits, inventory and error docs | https://hibanacloud.ir/docs/models |
| Liara AI | Listed by 1xAI's comparison as a multi-model API | Provider API catalogue and deployment/service packaging; needs direct validation | https://ai.liara.ir/ |
| Hooshi | Listed by 1xAI's comparison as an API model catalogue | Model list and pricing; needs direct validation | https://api.hooshi.ai/ |
| BoxAPI | OpenAI-compatible API documentation for text, image and video generation | Standard SDK compatibility, video job IDs/status, streaming, cost metadata | https://boxapi.ir/docs/ai |
| Banana AI API | Developer platform with one key, multimodal model catalogue and MCP server | Shared credit model, unified API, MCP tool exposure, image/video/audio endpoints | https://api.bananaai.ir/ |
| Sarovi API | Developer model catalogue spanning chat, image, video, speech, transcription and audio | Shared credit, multimodal model catalogue and SDK/docs | https://api.sarovi.ir/developers/models |
| PicoAI | Web studio plus OpenAI/Anthropic-compatible API and toman billing | Smart routing, transparent billing, failed-request billing behavior, integration guides | https://picoai.ir/ |
| GapGPT | Publicly identified as a Persian chat and image-generation platform; API depth needs separate verification | Consumer chat UX, model choice, image tools and subscription design | https://gapgpt.app/ |

### Verification boundaries

- The 1xAI comparison page itself names AvalAI, NetArz/Gisoo, Hibana, Liara, Hooshi, and BoxAPI as comparison providers. Treat its model counts as a dated snapshot from that vendor, not as independently verified market facts.
- Hibana's official docs explicitly expose chat, streaming, image/file/audio/video input, image/video generation, embeddings, speech-to-text, text-to-speech, decision models, error handling, rate limits, and idempotency documentation.
- Banana AI's official API landing page advertises 66 models, four output categories, a shared API key, toman/credit billing, and an MCP server. These are vendor claims and require account/API tests before we rely on them.
- NetArz's official docs advertise an OpenAI-compatible API and a regional Gisoo endpoint with streaming, WebSocket, and MCP routes. Regional availability and latency must be tested from the actual deployment environment.
- BoxAPI's official docs describe standard chat-completions compatibility, image generation, streaming, video job IDs, and a video status lifecycle. Test actual responses and billing before integration.
- PicoAI's public site describes an OpenAI/Anthropic-compatible API, model catalogue, smart routing, and failed-request billing behavior. The claims should be tested using a small controlled account.
- The previous broad Iranian shortlist contained names for which this review did not establish sufficient official product/API evidence (including DeepFA and SipcoAI). They are not treated as verified competitors in this shortlist until independently confirmed.

### Highest-priority Iranian benchmark targets

1. **Hibana** — broadest clearly documented modality/API surface in the inspected official docs.
2. **Banana AI API** — direct overlap with multi-model + media + MCP positioning.
3. **NetArz/Gisoo** — strong benchmark for regional routing, WebSocket/realtime and MCP endpoints.
4. **BoxAPI** — useful benchmark for OpenAI-compatible SDKs and asynchronous video jobs.
5. **PicoAI** — useful benchmark for productized studio UX, routing, and transparent billing.
6. **1xAI and AvalAI** — model aggregation and product packaging benchmark.
7. **Sarovi** — broad modality catalogue and shared-credit presentation benchmark.

The next benchmark should compare the same 12 tasks across these providers: Persian chat, long-context document Q&A, image understanding, image generation, video generation, TTS, STT, streaming, tool calling, MCP discovery, job status/cancel, and failed-request credit settlement. Record actual latency, quality, API schema, price, error behavior, and whether the feature works without a foreign payment instrument. No account creation, paid test, or external purchase is assumed by this document.


## API capability benchmark — official documentation review, 2026-12-03

This pass reviewed currently reachable official documentation/landing pages. It is still a documentation benchmark: no provider credentials were created, no paid requests were sent, and no latency or output-quality measurements were collected.

| Provider | Documented API surface | Operational details visible in docs | Decision for MEHR |
|---|---|---|---|
| Gisoo / NetArz | OpenAI-compatible chat, Responses, embeddings, images, speech, transcription, music, video, models and usage; Gisoo also documents Anthropic Messages and Realtime WebSocket | Streaming; an Iran-oriented regional base URL; prepaid USD-denominated credit topped up through an Iranian bank-card flow; account verification is required above a small initial spend cap; vendor says failed calls before output are not charged | Best first candidate for a controlled Persian voice/realtime compatibility spike, subject to eligibility, account, legal and network checks. Do not make it the only provider. |
| Banana AI API (new portal) | Unified API for chat, image, video and audio; remote MCP server | MCP documentation/model/pricing tools are advertised as usable without a key; account and generation tools require a bearer key; successful generation consumes credit; the vendor advertises 66 models and toman/credit billing | Strong benchmark for model discovery and MCP-assisted provider catalogue ingestion. Integrate only against the new `api.bananaai.ir` portal; do not build against the legacy `bananaai.ir` API host. |
| Hibana Cloud | Official docs cover multimodal input and generation; video uses a dedicated videos endpoint | Video jobs are asynchronous; poll by job ID; no webhook/callback is documented; at most four concurrent videos per user; generated file retention is under one hour; failed video generation is documented as automatically refunded | Useful reference for a normalized asynchronous media-job contract. MEHR must download/store verified outputs promptly and own its own credit ledger. |
| BoxAPI | Public docs previously identified chat, image and video endpoints | Detailed auth, callback, retention, refund and cancellation semantics have not yet been independently confirmed in this pass | Keep on shortlist; do not implement against assumptions until the exact endpoint and error contracts are inspected. |
| PicoAI | Public site describes OpenAI/Anthropic-compatible API and smart routing | Billing and failure behavior remain vendor claims; no live test performed | Benchmark UX and billing transparency; not a first runtime dependency. |

### Verified documentation details and source links

- Gisoo quickstart: `https://gisoo.pro/en/docs/quickstart` — OpenAI-compatible API, API-key setup, prepaid USD credit, Iranian bank-card top-up, and identity-verification spend limit.
- Gisoo API overview: `https://gisoo.pro/en` — documented endpoint families and vendor-published catalogue/provider breadth.
- Gisoo Realtime: `https://gisoo.pro/docs/realtime` — WebSocket-compatible realtime voice interface and regional endpoint guidance.
- NetArz AI docs: `https://netarz.ir/docs/ai` — OpenAI-compatible base URL, streaming and WebSocket claims.
- Banana MCP docs: `https://api.bananaai.ir/docs/mcp` — MCP endpoint, documentation/model/pricing tools, and key-gated account/generation tools.
- Banana API landing page: `https://api.bananaai.ir/` — vendor-published 66-model / four-output-category / toman-credit claims.
- Banana legacy migration notice: `https://bananaai.ir/docs/api` — directs developers to the new API portal and states that the legacy API is scheduled for shutdown.
- Hibana video docs: `https://hibanacloud.ir/docs/video-generation` — dedicated asynchronous video endpoint, polling, concurrency, file retention and refund behavior.

### Integration implications

1. **Normalize providers by capability, not by marketing model count.** Each adapter must publish supported operations, streaming mode, input/output modalities, async job support, cancellation, maximum concurrency, retention, and billing semantics.
2. **Add a provider capability evidence record.** Store `source_url`, `checked_at`, `evidence_type` (`vendor_docs`, `automated_test`, or `live_smoke_test`), and a verification status. Documentation-only claims must never set runtime status to `tested`.
3. **Use separate contracts for realtime sessions and media jobs.** WebSocket voice sessions have lifecycle and interruption semantics; video generation is an asynchronous job with polling, expiry, and output retrieval. Do not force both into a single generic chat connector.
4. **Protect MEHR's credit ledger.** A provider's own refund/charge behavior is not a substitute for MEHR's idempotent reservation, settlement and reconciliation records.
5. **Keep secrets and user media server-side.** Never send provider keys to the browser. Apply explicit consent, bounded camera sampling, retention controls, and tenant authorization before forwarding media.
6. **No production vendor selected yet.** Gisoo/NetArz is the leading realtime test candidate; Banana is the leading MCP/catalogue benchmark; Hibana is the leading documented async-video contract benchmark. Selection remains provisional until reproducible tests compare Persian quality, latency, cost, error rates, regional reachability, and terms.

### Evidence references

- Gisoo quickstart: https://gisoo.pro/en/docs/quickstart
- Gisoo realtime: https://gisoo.pro/docs/realtime
- Banana MCP: https://api.bananaai.ir/docs/mcp
- Banana API portal: https://api.bananaai.ir/
- Hibana video generation: https://hibanacloud.ir/docs/video-generation

