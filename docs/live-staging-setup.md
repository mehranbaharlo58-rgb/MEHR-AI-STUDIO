# Live Engineer staging configuration

This checklist is for the **staging Worker only**. Do not copy test credentials into production and do not commit secrets to Git.

## 1. Identity-provider application

Create a public OIDC application that supports Authorization Code + PKCE (S256), with no browser client secret.

Register this exact callback URL:

`https://mehranbaharlo58-rgb.github.io/MEHR-AI-STUDIO/live-engineer.html`

The authorization server must:
- Allow the callback origin `https://mehranbaharlo58-rgb.github.io` for token-endpoint CORS.
- Return a JWT access token signed with RS256.
- Publish the matching public key in a JWKS endpoint.
- Include `iss`, `sub`, `aud`, `exp`, and `iat` claims.
- Include `scope` (or `scp`) containing `studio:access`.
- Include `azp` or `client_id` matching the registered public client ID.
- Include a stable tenant claim (default name: `tenant_id`) whose value matches `[A-Za-z0-9][A-Za-z0-9_-]{0,127}`.

The application currently validates RS256 access tokens and does not accept opaque access tokens. If the chosen provider only issues opaque access tokens, do not weaken validation; use a JWT access-token configuration or implement a server-side token exchange before enabling Live.

## 2. Staging Worker variables

Set these as non-secret Worker variables on `mehr-ai-studio-staging`:

| Variable | Required value |
|---|---|
| `OIDC_ISSUER_URL` | Exact issuer URL from the provider's discovery document |
| `OIDC_JWKS_URL` | Provider's HTTPS JWKS URL |
| `OIDC_AUDIENCE` | The API audience configured for the access token |
| `OIDC_CLIENT_ID` | Public SPA client ID |
| `OIDC_AUTHORIZATION_URL` | HTTPS authorization endpoint |
| `OIDC_TOKEN_URL` | HTTPS token endpoint with browser CORS enabled |
| `OIDC_REDIRECT_URI` | Exact callback URL above |
| `OIDC_PUBLIC_SCOPES` | `openid profile studio:access` |
| `OIDC_REQUIRED_SCOPES` | `studio:access` |
| `OIDC_TENANT_CLAIM` | `tenant_id` (or the provider's stable custom claim) |
| `ALLOWED_ORIGIN` | `https://mehranbaharlo58-rgb.github.io` |

The `OIDC_AUDIENCE` is not automatically the same as the client ID. Configure the provider's API/resource audience explicitly and make the token's `aud` match it.

## 3. Staging Worker secrets

Add only through the Cloudflare secret manager:

- `OPENAI_API_KEY`: API key for the project that owns the Realtime calls.

Keep the existing `MEHR_API_TOKEN` separate; it is not an OIDC token and must not be used for Live authentication. Never paste either key into GitHub issues, source files, browser storage, or chat.

## 4. Durable Object deployment prerequisites

The Worker must be deployed with the `LIVE_SESSIONS` and `LIVE_CONTROL` SQLite-backed Durable Object bindings and their migration from `wrangler.jsonc`. CI's Wrangler dry-run validates the bundle and declared bindings only; it does not create the namespaces or deploy them.

## 5. Staging verification sequence

1. Confirm the OIDC configuration endpoint returns only the public authorization settings:
   `GET /api/live/oidc/config`.
2. Complete browser login and confirm the callback returns to `live-engineer.html`.
3. Confirm an invalid signature, wrong issuer, wrong audience, expired token, missing scope, or missing tenant claim is rejected with HTTP 401.
4. Confirm a valid access token can create one Live session for its tenant.
5. Confirm a second simultaneous session for the same tenant is rejected.
6. Confirm the server terminates the provider call at the session lease and at the response cap.
7. Confirm a failed provider hangup retains the tenant reservation and retries; do not mark the session finalized until provider hangup is accepted.
8. Test the actual phone microphone, camera sampling, browser audio playback, and a laptop AutoCAD screen in staging.

## 6. Important architecture limit

The current browser-to-provider WebRTC media path is direct. The Worker controls session creation, session expiry, response count, and output-token ceilings, but it does not inspect every audio packet or camera frame. These controls reduce and bound session exposure; they are **not an exact USD billing cap**. Do not advertise a guaranteed dollar ceiling until media is server-relayed or provider-side billing enforcement is implemented and tested.

No production deployment is authorized by this checklist.
