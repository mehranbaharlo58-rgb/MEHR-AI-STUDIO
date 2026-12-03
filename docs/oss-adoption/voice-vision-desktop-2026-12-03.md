# Open-source Reuse Wave 1 — Realtime Voice, Vision, and Desktop

**Review date:** 2026-12-03  
**Base:** `main` at `9c66282cf6967a298d0fef710f90ca7bbb40a200`  
**Status:** Source inspection complete for the candidates below. No third-party source has been copied into production code in this wave.

## Why this review exists

The repository already contains [Competitive Architecture Review — 2026-11-22](../competitive-analysis-2026-11-22.md), which evaluated ten workflow, agent, memory, and MCP projects. This document extends that review into the current product gap: a live user session that can receive phone camera/screen media, run a realtime AI pipeline, and return audio/text.

The current MEHR Live room UI explicitly states that its camera and microphone are local previews and are not sent to a model. The repository already has a server-side LiveKit token issuer with short-lived room-scoped tokens and explicit grants. Therefore, the next reuse target is the media/agent pipeline, not another token issuer or another model registry.

## Repository evidence inspected

- `src/mehr_ai_studio/realtime/livekit_tokens.py`: existing short-lived token issuer; TTL is bounded to 60–600 seconds and room grants are explicit.
- `tests/test_livekit_tokens.py`: token claims, TTL, identifiers, grant types, and server-environment credential loading are covered.
- `ui/live-room.html`: camera/microphone are currently local preview only; the UI itself warns that media is not transmitted to the model.
- `src/mehr_ai_studio/ai_stack.py`, `connectors.py`, and `contracts.py`: existing provider-neutral registry, trusted-endpoint connector rules, and typed contracts should remain the system-of-record boundaries.

## Candidate register

| Candidate | Verified license | Relevant capability inspected | Decision |
|---|---|---|---|
| [Pipecat](https://github.com/pipecat-ai/pipecat) | BSD-2-Clause | Python realtime pipeline; LiveKit transport; inbound camera and screen-share tracks; audio pipeline and frame processors. The project requires Python 3.11+, matching MEHR's minimum. | **Primary pilot candidate.** Use as an optional isolated runtime, retaining MEHR's token issuer and provider/tenant policy. |
| [LiveKit Agents](https://github.com/livekit/agents) | Apache-2.0 | Python/Node realtime agent SDK and provider integrations on LiveKit. | **Alternative to benchmark**, not to combine with Pipecat initially; avoid two orchestration frameworks owning the same session. |
| [OpenLive](https://github.com/katipally/openlive) | Apache-2.0 | Local voice/vision desktop app; computer-use helper and accessibility-first interaction tools. | **Desktop companion research candidate.** Treat as a separate client/sidecar, not a backend library to copy wholesale. Review OS permissions, input locking, third-party notices, and data boundaries before any reuse. |
| [Cloudflare MCP](https://github.com/cloudflare/mcp) | Apache-2.0 | Official MCP server for Cloudflare API resources including Workers, D1, and R2. | **Operations-only candidate.** Do not duplicate the existing D1 gateway or grant broad production permissions to an agent. |
| [Tally](https://github.com/tealios/tally) | GPL-2.0 | Phone-to-desktop camera relay using PWA, Electron, and WebRTC. | **Do not copy into MEHR** unless a separate GPL compatibility decision is approved. Use only as a high-level architecture reference for now. |
| [Agora realtime vision recipe](https://github.com/AgoraIO-Conversational-AI/recipe-agent-realtime-vision) | Not verified in this review | Camera + microphone RTC publication to a realtime vision agent. | **Quarantined.** No source reuse until its repository license and third-party asset terms are verified. |

License checks in this review inspected the upstream LICENSE files for Pipecat, LiveKit Agents, OpenLive, Cloudflare MCP, and Tally. This is not a full legal review of every transitive dependency, model, asset, or optional provider SDK.

## Technical decision

### Pilot: Pipecat over the existing LiveKit foundation

Why:
1. Pipecat has an explicit LiveKit transport implementation and a runnable LiveKit transport example.
2. Its LiveKit transport handles audio and video tracks and distinguishes camera from screen-share sources.
3. MEHR already has LiveKit room-token issuance and tests. Replacing that boundary with Pipecat's sample token helper would duplicate security-sensitive logic.
4. Pipecat's package has a substantial dependency set. It must not become a mandatory dependency of the base MEHR package.

Implementation constraints:
- Add Pipecat only as an optional extra or isolated service dependency after a minimal dependency-resolution test.
- Keep MEHR responsible for tenant identity, authorization, session creation, room naming, token grants, quotas, and audit events.
- Pipecat receives only the short-lived token and room/session context required for that session.
- Do not pass provider credentials to browser/mobile clients.
- Do not enable paid provider calls in CI. Use fake/mock STT, LLM, and TTS services for integration tests.
- Camera and screen capture must be opt-in, visibly indicated, and stoppable by the user.
- Desktop-control actions must require per-session user authorization and read-back verification; no unattended clicks, submissions, purchases, or destructive operations.
- Preserve the current LiveKit token issuer unless a measured test proves a required grant cannot be expressed safely.

## Acceptance gates for the pilot

1. Dependency isolation: base installation and existing test suite pass without Pipecat installed.
2. Optional runtime: the Pipecat LiveKit transport imports and starts in a test harness with mocked providers.
3. Media path: a test participant's audio and video/screen-share tracks reach the server pipeline; no claim of real device support until tested on actual Android and desktop devices.
4. Session security: tenant-scoped session identity and least-privilege room grants are enforced; expired or cross-tenant tokens are rejected.
5. Lifecycle: disconnect, cancellation, provider failure, and retry do not leak sessions or duplicate provider work.
6. Cost controls: provider calls remain disabled by default; usage and limits are enforced before any paid call.
7. Evidence: exact-head CI, dependency/license inventory, security review, and a documented manual device test are required before marking the feature operational.

## Reuse policy for subsequent waves

Every candidate must pass:
- Active maintenance and release/activity check.
- Explicit license and notice review, including subdirectories and bundled assets.
- Dependency and security scan.
- Architecture fit against existing MEHR contracts.
- A minimal isolated spike with measurable acceptance criteria.
- A decision of `adopt`, `adapt`, `study-only`, or `reject`.

Do not bulk-copy repositories. Prefer a maintained package or isolated service boundary; copy source only when the package boundary is unsuitable and the exact files, notices, and tests are understood.

## Next implementation slice

Build a non-production Pipecat/LiveKit spike that uses MEHR's existing token issuer and mocked AI services. Keep it separate from the current Hoosha/D1 branches. Do not change production Worker bindings, secrets, remote databases, deployment state, or paid-provider settings as part of this pilot.
