# MEHR Live: primary server-owned WebSocket relay

## Decision

Keep the existing WebRTC + sideband path as the current integration until a complete relay passes provider-backed and real-device tests. Do not describe PR34 as having a hard input-cost ceiling: its browser-to-provider audio path is direct, and the sideband is control/observation rather than the primary media path.

The target transport is a server-owned primary Realtime WebSocket. The browser connects to the Worker/Durable Object using a short-lived, single-use ticket. The Durable Object owns the upstream OpenAI connection and API credential. Microphone audio, user text, and sampled camera JPEGs pass through the Durable Object before reaching the provider. Provider audio/text events pass back through the same relay.

## Protocol boundary

This repository's existing live call path uses the Realtime Calls/WebRTC API and model configuration in `cloudflare/live-api.mjs`. The relay must use the matching Realtime WebSocket protocol; do not mix it with the newer GPT-Live `/v1/live/sessions` protocol or its `session.start` / `session.input_audio.append` event names.

For the existing Realtime protocol, the relevant client events include `input_audio_buffer.append`, `input_audio_buffer.commit`, `input_audio_buffer.clear`, `conversation.item.create`, `response.create`, and `response.cancel`. Audio appends carry base64 audio. Provider audio arrives as `response.output_audio.delta`; completed-response usage arrives in `response.done`. The browser capture target should be mono PCM16 at 24 kHz to align with the configured Realtime input format. The exact upstream WebSocket handshake, model availability, headers, and Cloudflare Durable Object compatibility must be verified in an integration test before switching the UI.

## Server-owned controls

The relay policy module `cloudflare/live-relay-policy.mjs` defines pure validation/accounting rules. The `LivePrimaryRelay` Durable Object invokes these rules before forwarding client events and before forwarding provider events to the browser.

Current initial ceilings:
- 10-minute maximum session lease.
- 96 KiB maximum client JSON event.
- 48 KiB maximum decoded audio chunk.
- 27 MiB cumulative audio input.
- 512 KiB maximum JPEG frame, 300 frames maximum, and 16 MiB cumulative image input.
- 16 completed responses, 512 output tokens per response, and 8,192 output tokens per session.
- 32 MiB cumulative output audio.

These are engineering safety limits, not a quoted USD ceiling. Input-byte caps bound media volume; provider billing can still vary with model, audio tokenization, image processing, and cached/context tokens. Exact currency enforcement requires provider-side usage/billing data or a conservative account-level spend limit in addition to relay byte caps.

## Security requirements for the transport implementation

1. Authenticate the OIDC access token on the HTTPS ticket-creation endpoint; bind the ticket to subject, tenant, session, and expiry. The initial runtime implements this through `/api/live/relay/tickets`.
2. Store only a hash of the ticket; consume it atomically once. Never put the OIDC token or provider API key in a WebSocket URL. The initial runtime stores a SHA-256 hash and carries the ticket in the WebSocket subprotocol.
3. Accept browser WebSocket upgrades only from the configured origin and require the expected subprotocol.
4. Open the provider WebSocket from the Durable Object using the server-held key. Send the fixed session configuration server-side; reject browser `session.update`, model changes, tool changes, and instruction overrides.
5. Apply `validateLiveRelayClientMessage` before forwarding. In particular, accept only user-role conversation items and bounded JPEG data URIs; reject remote image URLs.
6. Apply `accountLiveRelayServerEvent` before forwarding. Deduplicate provider event IDs, account `response.done` usage, and terminate on any hard limit.
7. Enforce TTL with a Durable Object alarm. On expiry, close both sockets, persist final usage, and release the tenant slot. The initial primary-WebSocket path closes its upstream socket directly; the WebRTC sideband path separately retries provider hangup.
8. Treat provider disconnect, client disconnect, malformed events, limit exhaustion, and DO restart as explicit lifecycle transitions. A DO restart must not silently create a second provider session.
9. Keep camera off until explicit user consent; sample still frames rather than forwarding continuous video.
10. Never switch production traffic to the relay until browser audio capture/playback, interruption handling, camera-frame delivery, cleanup, and usage accounting pass real-device tests.

## Validation status

- Protocol semantics were checked against the current OpenAI Realtime WebSocket and event documentation.
- The policy module and deterministic unit tests are added in this branch.
- No upstream provider WebSocket has been opened; no API key or OIDC provider is configured in Cloudflare staging.
- No mobile microphone/camera test has been performed.
- No deployment, secret change, or production traffic switch has been made.

## Next implementation slice

Implement a dedicated Durable Object relay with atomic one-use tickets and one upstream provider socket. Add mocked tests for handshake rejection, ticket replay, origin/tenant binding, audio/image byte accounting, output accounting, provider/client disconnect, TTL teardown, and DO restart behavior. Then wire the Live Engineer UI to AudioWorklet PCM16 capture and queued output playback. Keep PR34's WebRTC path as fallback until the new path passes real-device verification.

## Runtime implementation status (2026-12-02)

The first runtime slice now exists in `cloudflare/live-api.mjs` as `LivePrimaryRelay`:
- `POST /api/live/relay/tickets` requires OIDC and explicit microphone/camera consent, reserves the tenant's single Live slot, and returns a short-lived ticket.
- Browser WebSocket uses the `mehr-relay.<ticket>` subprotocol; the ticket is stored as a SHA-256 hash and consumed atomically once.
- The Durable Object checks the configured origin, opens the upstream OpenAI Realtime WebSocket with the server-held key, sends fixed server-owned session configuration, and serializes client/provider events through the policy.
- Existing WebRTC routes remain unchanged. The new relay is not wired into the browser UI and is not user-ready.

CI on implementation head `527aa0f764219aa93d8ab1186f03c4cf03203b76` passed the Cloudflare Worker test suite and Wrangler dry-run. The provider handshake is mocked; no real API key or OIDC staging configuration is present. No mobile microphone/camera test, deployment, secret change, or production traffic switch has occurred.
