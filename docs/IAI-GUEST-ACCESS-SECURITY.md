# IAI Guest Access — Security Design and Release Gate

Status: Worker protocol implemented behind fail-closed configuration gates. Browser onboarding and production activation remain pending.

## Objective

Remove the requirement for visitors to possess the owner's `MEHR_API_TOKEN` while keeping that secret exclusively on the Worker. A browser must never receive the owner token or a reusable provider credential.

## Request flow

1. The IAI page loads a Turnstile widget configured for the exact production hostname and action `iai_guest_session`.
2. The browser sends the one-time Turnstile response to `POST /api/session`.
3. The Worker calls Cloudflare Siteverify. Reject unless `success === true`, `action === "iai_guest_session"`, and `hostname` exactly matches the configured allowlist. Reject missing configuration; fail closed on network/API errors. Tokens are limited to 2,048 characters and are single-use, expiring after 300 seconds.
4. After successful verification, the Worker applies an IP-based rate limit and issues a short-lived signed session credential (maximum 15 minutes). Signing material remains in a Worker secret. The credential is held only in JavaScript memory and is cleared on vault lock, page reload, or expiry.
5. `POST /api/generate` accepts either the existing owner bearer token or a valid guest session. Guest sessions are signature-checked, expiry-checked, audience-checked, and bound to the intended API origin. The owner token remains a separate privileged path.
6. A separate generation limiter is applied before calling Workers AI. Enforce conservative request frequency, prompt size, message count, and completion-token ceilings. Return HTTP 429 with a retry hint when limited.

## Required Worker configuration

Public variable:
- `TURNSTILE_SITEKEY` — public widget sitekey.
- `TURNSTILE_HOSTNAMES` — exact comma-separated browser page hostnames returned by Turnstile (currently `mehranbaharlo58-rgb.github.io`), not the Worker API hostname.
- `ALLOWED_ORIGIN` — exact browser origin (already configured).

Worker secrets (never commit or expose):
- `TURNSTILE_SECRET` — Siteverify secret.
- `IAI_SESSION_SIGNING_SECRET` — random high-entropy signing key (minimum 32 bytes).
- Existing `MEHR_API_TOKEN` remains private and supported for owner/admin use.

Rate-limit bindings:
- `SESSION_LIMITER` — per source IP, conservative session issuance ceiling.
- `GENERATION_LIMITER` — per source IP/session subject, conservative generation ceiling.

Cloudflare Workers Rate Limiting bindings are approximate and local to each Cloudflare location; they are useful abuse controls but are not a strict global quota. If a strict account-wide budget is required, add a globally coordinated quota store before opening public access. Do not describe approximate rate limiting as a hard spend cap.

## Browser changes

- Implemented: first-run chat uses a Turnstile-powered guest flow; public configuration is fetched from `/api/config` and no owner token is requested.
- If public configuration is absent, show a clear unavailable state; do not silently fall back to embedding or requesting the owner's secret.
- Implemented: guest session token is held only in the chat client's module closure; it is cleared on vault lock and page reload, and is never written to localStorage or IndexedDB.
- Renew by obtaining a fresh Turnstile token only after expiry; never retry a consumed Turnstile token.
- Preserve the existing owner-token route only in an explicitly labeled owner/developer configuration surface.
- Clear guest token and conversation transport state on vault lock.

## Mandatory automated tests

Worker unit tests with mocked Siteverify and rate-limit bindings:
- Reject missing Turnstile token, oversized token, malformed JSON, invalid Siteverify response, wrong action, wrong hostname, expired/replayed token, and Siteverify outage.
- Verify that no session is issued before Siteverify success.
- Verify signature tampering, expiry, wrong audience, malformed credential, and missing signing secret are rejected.
- Verify guest generation works only with a valid session and owner token still works.
- Verify both issuance and generation rate limits reject before any Workers AI invocation.
- Verify no secrets or raw Turnstile tokens appear in responses/logged error payloads.

Browser tests:
- Guest onboarding obtains a session and reaches chat without a manually entered owner token.
- Session is memory-only and disappears on reload and vault lock.
- Expired session prompts for a fresh challenge.
- Owner-token path remains isolated from normal visitor onboarding.
- Mobile viewport flow and error states remain usable.

## Release gates

Do not enable guest access until all of the following are true:
1. A production Turnstile widget is created and restricted to the exact GitHub Pages hostname.
2. Its secret and the session signing secret are installed as Worker secrets.
3. Public sitekey/hostname variables and both rate-limit bindings are configured.
4. Worker and browser tests pass, including negative/security tests.
5. A staging-only end-to-end test confirms Siteverify, session issuance, expiry, rate limiting, and a real model response.
6. A spending/usage ceiling is reviewed and accepted before opening the endpoint publicly.

## Rollout sequence

A. Worker session protocol implemented; complete automated and staging verification.
B. Browser guest onboarding implemented; owner-token access remains in the explicit Connections settings.
C. Run CI and staging verification.
D. Review usage controls and approve production activation.
E. Deploy only after explicit approval.

## Non-goals

- No anonymous unrestricted model endpoint.
- No client-side owner secret.
- No CORS-as-authentication assumption.
- No permanent browser credential.
- No claims that Turnstile alone prevents cost abuse.
- No production rollout as part of this design document.
