# ADR-0002: Customer authentication and usage controls for the Cloudflare Worker

- Status: Proposed — not implemented
- Date: 2026-11-29
- Scope: `cloudflare/worker.mjs` customer-facing API

## Context and verified current state

The Worker currently authorizes requests by comparing one shared `MEHR_API_TOKEN` secret with a Bearer token. The browser asks the operator to paste that token and stores it in `sessionStorage`. This is a controlled owner-testing mechanism, not customer identity or multi-tenant authorization. Any person given the shared token receives the same authority.

The current Worker has no customer account, tenant identity, per-user quota, durable rate limiter, or usage ledger. The existing Python/MCP OIDC implementation is a separate application boundary and does not protect this Worker.

Cloudflare account inspection confirmed that Cloudflare Access is not enabled for this account. Do not assume it is available as an immediate identity provider.

## Decision

### Controlled owner test

1. Keep the existing owner-token flow restricted to the owner and non-sensitive synthetic prompts.
2. Never place the owner token in public HTML, GitHub source, query strings, analytics events, or customer documentation.
3. Do not onboard unrelated customers with the shared token.
4. Keep file upload, confidential project data, and customer data disabled until the privacy and identity gates pass.

### Customer authentication before paid multi-user access

1. Select an external OIDC identity provider only after confirming availability, lawful account use, supported regions, issuer/audience behavior, pricing, and account recovery.
2. The browser obtains a short-lived access token through the provider's supported authorization-code flow with PKCE. The browser never receives the Worker owner secret.
3. The Worker validates JWT signature against the provider's HTTPS JWKS and validates exact issuer, audience, expiry, not-before, subject, and required scopes. Cache JWKS safely with bounded expiry and fail closed on invalid or unverifiable tokens.
4. Resolve the authenticated subject to an internal tenant and role on the server side. Do not accept a tenant identifier supplied in a request body or URL as proof of access.
5. Every generation request must pass authorization before provider invocation. Return generic auth errors and never echo token or provider diagnostics.

### Quotas and usage

1. Use a Durable Object keyed by an internal tenant/user key for atomic, durable rate-limit counters and short-window concurrency control. Do not use in-memory Worker variables for distributed limits.
2. Maintain a durable usage ledger with request ID, tenant ID, model, outcome, token/usage units when supplied by the provider, timestamps, and retry attribution. Do not store prompt text, response text, credentials, or raw request headers in the ledger.
3. Define prepaid credits, daily/monthly caps, maximum prompt size, retry policy, and a hard stop when quota is exhausted before enabling paid use.
4. Reconcile billable usage against provider usage and Cloudflare costs. Do not use sampled observability logs as the billing source of truth.

## Privacy and observability requirements

- Minimize or disable persistent invocation logs for production customer traffic unless a documented operational need and retention/access policy justify them.
- Redact query strings and avoid logging request bodies, authorization values, prompt text, generated output, personal identifiers, or precise location data.
- Verify retention, deletion behavior, account roles, and export destinations from the actual account before accepting customer data.
- Keep diagnostic telemetry separate from the durable usage ledger.
- Document data controller/processor roles, lawful basis, cross-border transfer, deletion and incident response for each target market.

## Required tests

- Missing, malformed, expired, not-yet-valid, wrong-issuer, wrong-audience, wrong-signature, and insufficient-scope tokens are rejected.
- A valid token maps to exactly one server-resolved tenant.
- A caller cannot change tenant by altering JSON, headers, URL parameters, or conversation history.
- Tenant A cannot read, mutate, or consume Tenant B's records or quota.
- Concurrent requests cannot exceed configured quota due to race conditions.
- Quota exhaustion blocks provider invocation.
- Provider errors and retries are attributed without double-billing.
- Secrets, raw prompts, generated content, and sensitive headers never appear in application logs.
- Test on a staging Worker with synthetic data before production configuration changes.

## Release gates

- [ ] Select and approve an OIDC provider and account model.
- [ ] Implement Worker-side JWT verification and server-side subject-to-tenant mapping.
- [ ] Implement Durable Object rate limiting and concurrency controls.
- [ ] Implement a durable usage ledger and quota enforcement.
- [ ] Add automated security, tenant-isolation, concurrency, and billing tests.
- [ ] Verify Cloudflare log access, retention, redaction, and production configuration.
- [ ] Complete live provider and browser/device tests.
- [ ] Complete lawful payment/settlement and market-specific privacy review.

## Consequences

The Worker remains owner-only and is not approved for public paid multi-user access. The proposed architecture is a design boundary, not a claim that authentication, rate limiting, billing, or tenant isolation has been implemented.
