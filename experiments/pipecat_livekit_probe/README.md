# MEHR Pipecat / LiveKit media-ingest probe

This is an isolated, receive-only experiment. It does not modify the MEHR core package or replace MEHR's LiveKit token issuer.

## Scope

- Connects to one explicitly approved LiveKit room using a short-lived token issued by MEHR.
- Enables inbound audio and video track reception through Pipecat's LiveKit transport.
- Counts frame types only; it does not persist, inspect, forward to a model, or log media payloads.
- Does not configure STT, LLM, TTS, desktop control, or paid providers.
- Does not publish audio or video back to the room.

## Run

Use Python 3.11+ in an isolated virtual environment. Install requirements.txt, then set the following server-side environment variables:

- MEHR_MEDIA_SESSION_APPROVED=true — explicit approval from the MEHR session-control layer is required.
- LIVEKIT_URL=wss://...
- LIVEKIT_TOKEN=... — short-lived, room-scoped token; never put it in a client bundle or logs.
- LIVEKIT_ROOM=...

Run python -m experiments.pipecat_livekit_probe.runner from the repository root.

The approval flag is a local spike guard, not a substitute for production authorization. The current repository does not yet wire a trusted MEHR session-control endpoint to this process. Do not deploy this probe or provide it with production credentials until that control-plane integration, tenant binding, token expiry, consent lifecycle, and device-level tests exist.

## Validation

The root test suite covers the fail-closed configuration logic without installing Pipecat or adding Pipecat to the core package dependencies. Live media interoperability remains unverified until a dedicated LiveKit test room and a consenting test client are available.

## Upstream reuse

Pipecat is distributed under BSD-2-Clause. This experiment uses the upstream pipecat-ai[livekit] package rather than copying its source. Preserve upstream license notices and review the resolved dependency tree before deployment.
