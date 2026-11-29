# Customer authentication and tenant usage controls

## Status
Implemented in development branch only. The Worker has not been deployed. The development D1 database is separate from the operational Worker.

## Authentication boundary
- Owner-only routes continue to use the server-side `MEHR_API_TOKEN` secret.
- Customer requests use a randomly generated `mehr_` API key. The key is returned once by owner-only `POST /api/admin/customers`.
- Only SHA-256(key) is stored in D1; the raw customer key is not stored.
- The Worker resolves `tenantId`, role and active status from D1. A tenant identifier supplied by a browser is never trusted.
- Customer UI and Live Room use `sessionStorage.mehr-customer-token`; the shared owner token field and key name have been removed.
- Readiness accepts either a valid owner token or active customer key. Live probe and customer provisioning remain owner-only.

## Provision a customer (owner-only)
Send `POST /api/admin/customers` with a server-side owner credential and JSON body `{"label":"Pilot customer"}`. The response contains a one-time customer key. Do not paste the owner credential into the browser or a public page. Provisioning is not exposed in the public UI.

## Durable usage controls
- D1 stores tenant status, credential hash, role and quota configuration.
- One Durable Object is addressed by the server-resolved tenant ID. Its SQLite-backed storage transaction atomically checks and increments minute and daily request/character counters.
- A per-request usage ledger entry is stored in Durable Object storage with request ID, date, character count, outcome and a rough cost proxy. It contains no prompt or response text.
- The current estimate uses a provisional proxy of USD 0.002 per 1,000 characters; it is not provider billing, not an invoice amount and must be calibrated against actual model token usage and Cloudflare charges.
- Requests fail closed if the D1 or Durable Object binding is missing. Owner requests remain exempt for controlled owner testing.

## Privacy and limitations
- Application structured logs include request/correlation IDs, stage, status, error class, duration, model and internal tenant ID. No prompt, response, bearer key or raw provider exception is logged.
- Cloudflare invocation/trace persistence settings are unchanged. Account-level retention, access, export and deletion policy still require review before customer data is accepted.
- Credential revocation is performed by changing `customer_credentials.status` to `revoked`; tenant suspension uses `tenants.status='suspended'`.
- No customer billing, payment, invoice, refunds or prepaid-credit settlement is implemented.
- This is a development implementation. It requires staging Worker bindings and live end-to-end tests before customer onboarding.

## Development resources
- D1: `mehr-ai-studio-customers-dev` (EU jurisdiction)
- D1 binding: `DB`
- Durable Object binding: `TENANT_LIMITER`
- No deployment was performed by this change.
