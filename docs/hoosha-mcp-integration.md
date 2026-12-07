# Hoosha MCP integration design

Status: research-backed implementation brief; no provider credentials, OAuth consent, or live MCP session have been configured.

## Decision

Integrate Hoosha as a dedicated remote MCP provider, not as an OpenAI-compatible chat-completions endpoint. The connected Hoosha integration exposes eight operations: four read-only operations (`list_models`, `get_credits`, `list_generations`, `get_generation`) and four paid generation operations (`generate_image`, `generate_video`, `generate_music`, `generate_speech`).

A public connector directory lists the remote MCP endpoint as `https://api.hoosha.ai/mcp` and describes OAuth with dynamic client registration. Treat that endpoint and auth metadata as a discovery lead; verify the live OAuth discovery, MCP transport version, tool schemas, and provider terms during staging before enabling the integration. The connected ChatGPT tool schemas are the current source of truth for the eight operations and their required inputs.

## Existing MEHR integration boundary

- `src/mehr_ai_studio/ai_stack.py` defines provider-independent `AIModel`, `AIRegistry`, and `AIExecutionManager`.
- `src/mehr_ai_studio/connectors.py` currently implements an OpenAI-compatible chat adapter and trusted endpoint/key binding.
- The existing chat adapter is not suitable for image/video/music/speech generation jobs or MCP tool calls.
- `mcp>=1.27.2,<2.0.0` is already a project dependency; reuse the supported MCP client transport rather than adding an unrelated protocol implementation.
- Do not put Hoosha OAuth tokens or provider credentials in the model catalogue, browser bundle, Git, logs, or user-visible error messages.

## Proposed module boundary

Add a separate module, for example `src/mehr_ai_studio/connectors/hoosha_mcp.py`, with these responsibilities:

1. Establish an authenticated remote MCP client session using the provider's documented OAuth flow.
2. Discover tools and validate their names/input schemas against the expected allowlist.
3. Expose read-only operations for model discovery, credit balance, generation history, and generation status.
4. Expose generation operations only through an approval-gated execution method.
5. Normalize provider responses into MEHR job records without discarding the provider generation ID, model ID, status, charged credits, outputs, or failure reason.
6. Close MCP sessions and release resources on timeout, cancellation, disconnect, or application shutdown.

Do not force media-generation tools through `OpenAICompatibleAdapter` or `AIExecutionManager`'s text-only `Adapter` signature. Add a typed media-job interface or a separate capability-specific executor; keep the existing text dispatch contract stable.

## Tool contract

| Capability | MCP operation | MEHR behavior |
|---|---|---|
| Model discovery | `list_models(media_type)` | Read-only; refresh model options and exact credit prices |
| Balance | `get_credits()` | Read-only; display available credits before review |
| History | `list_generations(limit, media_type, page)` | Read-only; recover uncertain submissions and show history |
| Job status | `get_generation(generation_id)` | Read-only; poll only a known generation ID |
| Image | `generate_image(...)` | Paid; approval required |
| Video | `generate_video(...)` | Paid; approval required |
| Music | `generate_music(...)` | Paid; approval required |
| Speech | `generate_speech(...)` | Paid; approval required |

The provider's model catalogue is authoritative for model IDs, supported inputs, aspect ratios, durations, quality tiers, voices, languages, and prices. Do not hardcode a copied catalogue as permanent truth.

## Approval, cost, and idempotency rules

- Before any paid generation, fetch current model options and price, calculate the exact request cost, show the selected model/settings/input references/credit charge, and require a distinct user confirmation.
- A balance check is informational and is not spending authorization.
- Persist an internal job record before submission with tenant, requesting user, media type, selected model, reviewed settings, expected charge, approval timestamp, and an idempotency state.
- Once the provider returns a generation ID, persist it immediately and never repeat the generation call as a retry. Poll `get_generation` instead.
- If a submission times out or returns no response, first inspect generation history; never blindly resubmit a potentially accepted paid request.
- Record actual `credits_charged`, provider status, outputs, and failure reason. Do not assume a failed job refund until balance/history confirms it.
- Enforce per-tenant concurrency and configurable spend limits in MEHR, independently of provider-side credits.
- Never silently downgrade model, quality, duration, resolution, or other billable settings.

## OAuth and tenant isolation

- Each MEHR tenant must connect its own Hoosha account through the provider's OAuth consent flow; a ChatGPT connector session is not reusable by an external MEHR deployment.
- Store OAuth tokens only in the server-side secret store, encrypted at rest, scoped to the tenant and user, and refresh/revoke them according to provider behavior.
- Do not request or store the user's Hoosha password.
- Verify issuer, audience, redirect URI, state, PKCE, token expiry, and tenant binding. Do not accept a browser-supplied provider token as trusted identity.
- If provider OAuth is not suitable for unattended server-to-server use, keep Hoosha disabled for that tenant rather than inventing a static-key workaround.

## Test plan

Unit tests with a mocked MCP transport:
- OAuth success, denial, expiry, refresh, invalid state, and tenant isolation.
- Tool discovery allowlist and schema drift detection.
- Unknown media type, unsupported model/settings, malformed provider response.
- Approval absent, approval stale, changed settings after approval, insufficient credits.
- Exactly-once submission state transitions and ambiguous timeout recovery via history.
- Generation polling, terminal success/failure, output URL validation, and cleanup.
- Concurrent submissions and tenant spend/concurrency ceilings.
- Redaction of tokens, prompts where sensitive, and provider error bodies in logs.

Staging acceptance:
1. Complete a separate OAuth connection from the deployed MEHR origin.
2. Discover all expected tools and model catalogues.
3. Read the user's credit balance without spending credits.
4. Run one explicitly approved low-cost generation for each enabled media type, only after the user has reviewed the exact charge.
5. Verify job persistence, status polling, output retrieval, usage ledger, and tenant isolation.
6. Confirm no secrets are present in browser assets, Git history, CI logs, or application logs.

## Current blockers and non-claims

- No live Hoosha OAuth session has been established from MEHR.
- No live MCP handshake or provider-backed request has been performed by this repository.
- No Hoosha OAuth client credentials or tenant authorization have been configured in Cloudflare.
- The endpoint and OAuth discovery details need confirmation against the provider's own current documentation/metadata during staging.
- This document does not claim that Hoosha is already integrated or that any generation has been run from MEHR.

## Definition of done

Hoosha is enabled only when the staging acceptance sequence passes, paid operations require explicit approval, jobs are recoverable without duplicate charges, and all four media types are represented as typed capabilities in the MEHR UI and API.
