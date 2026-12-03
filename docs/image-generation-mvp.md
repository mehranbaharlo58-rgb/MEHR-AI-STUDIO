# Image Generation MVP

## Implemented

- OpenAI-compatible `POST /images/generations` adapter.
- Tenant-scoped SQLite job records, credit accounts, and an append-only credit ledger.
- Idempotent credit grants and job creation.
- Atomic credit reservation before generation, settlement on success, and release on a known failure.
- Unknown provider timeout state (`reconcile_required`) that keeps the reservation rather than risking a duplicate paid request.
- Pluggable private asset storage: local filesystem for development or Cloudflare R2 through its S3-compatible API; tenant-scoped metadata gallery; accepted formats are PNG, JPEG, and WebP.
- MCP tools on the local stdio server and authenticated MCP server:
  - `image_credit_balance`
  - `create_image_job`
  - `read_image_job`
  - `list_image_assets`
- The local stdio server additionally exposes `grant_image_credits` as an owner-local administrative operation. The authenticated server deliberately does not expose a public credit-grant operation.

## Configure an image model

Register the selected `AIModel` with `output_modalities` containing `image` and `status` set to `configured` or `tested`. Its display metadata is tenant-scoped, but the provider connection itself is deliberately **not** taken from tenant-editable model fields.

Set these owner-controlled server environment values:

- `AI_IMAGE_CATALOG_MODEL_ID`: exact catalog record ID enabled for image generation
- `AI_IMAGE_PROVIDER_MODEL_ID`: actual provider model identifier
- `AI_IMAGE_PROVIDER_ID`: provider identity for audit metadata
- `AI_IMAGE_BASE_URL`: trusted HTTPS API base URL, normally ending in `/v1`
- `AI_IMAGE_API_KEY`: provider secret

The runtime uses these fixed values rather than tenant-editable `AIModel.model_id`, `provider`, or `endpoint` fields. This prevents a tenant from redirecting the shared API key to an arbitrary host or selecting an unpriced provider model. Never put keys in the model record, UI, or repository.

Optional settings:

- `MEHR_IMAGE_STORAGE_BACKEND`: `local` (default) or `r2`; unknown values fail closed.\n- `MEHR_IMAGE_ASSET_DIR`: local asset directory; default `mehr_image_assets` (used only by the local backend).\n- For R2: install `pip install '.[r2]'`, then set `CLOUDFLARE_ACCOUNT_ID`, `R2_ACCESS_KEY_ID`, `R2_SECRET_ACCESS_KEY`, and `R2_BUCKET_NAME`. Create a private bucket and scope the R2 API token to that bucket with object read/write permissions. Never expose R2 credentials to the browser.
- `MEHR_IMAGE_CREDITS_PER_IMAGE`: internal credits reserved per job; default `1` (not a USD cost control)
- `MEHR_IMAGE_PAID_GENERATION_ENABLED`: default `false`; new paid image jobs fail before credit reservation unless explicitly set to `true`. Keep it `false` until trusted per-model USD quotes, per-request maximum cost, and tenant/global daily/monthly spend ceilings are implemented and tested. Request-count limits and internal credits do not enforce monetary budgets.
- When enabling the paid flag, all of the following server-only settings are mandatory; missing or invalid values fail closed:
  - Price mapping: `MEHR_IMAGE_PRICE_PROVIDER_ID`, `MEHR_IMAGE_PRICE_MODEL_ID`, `MEHR_IMAGE_PRICE_VERSION`, `MEHR_IMAGE_PRICE_SOURCE`, `MEHR_IMAGE_MAX_COST_USD_MICROS`.
  - Budget ceilings (integer USD micros): `MEHR_IMAGE_MAX_REQUEST_USD_MICROS`, `MEHR_IMAGE_TENANT_DAILY_USD_MICROS`, `MEHR_IMAGE_TENANT_MONTHLY_USD_MICROS`, `MEHR_IMAGE_GLOBAL_DAILY_USD_MICROS`, `MEHR_IMAGE_GLOBAL_MONTHLY_USD_MICROS`.
  - Optional quote TTL: `MEHR_IMAGE_QUOTE_TTL_SECONDS` (default 120; accepted range 1–900).
  - The environment quote provider is a server-owned, owner-maintained upper-bound price table, not a live provider pricing API. The owner must verify the maximum price against the provider's current published pricing and update the version/source when it changes. The exact provider/model mapping must match the configured image adapter.
  - Money is stored as integer USD micros (1 USD = 1,000,000 micros). Reservations are atomic across tenant and global daily/monthly ceilings. Concurrent requests share the same SQLite database and transaction lock.
  - On confirmed pre-provider failure the reservation is released. On timeout, accepted-but-invalid response, or successful generation without authoritative USD usage, the reservation remains counted as `unknown`; it is not silently released. A verified actual provider charge can be applied through the internal `SQLiteSpendBudget.settle` operation only with a non-empty provider invoice/usage evidence reference and operator identity. Both are written to the append-only spend ledger; repeated settlement is idempotent only when amount, evidence reference, and actor all match. Existing SQLite ledgers are upgraded additively. No public reconciliation endpoint or authenticated owner CLI is exposed yet.
  - SQLite budget enforcement is single-database/single-instance only. It is not safe for multiple replicas with separate local disks; shared transactional persistence remains a release blocker.

- `AI_TIMEOUT_SECONDS`: provider timeout, shared with the existing server configuration
- Tenant API quotas (SQLite-backed, shared across processes using the same persistent volume): `MEHR_IMAGE_READ_PER_MINUTE` (default 120), `MEHR_IMAGE_GENERATE_PER_MINUTE` (default 3), and `MEHR_IMAGE_GENERATE_PER_DAY` (default 20). Exceeded limits return HTTP 429 with `Retry-After`. These are request-count limits, not a provider-spend guarantee.

## Owner workflow

1. Configure an operational image model and its server-side key.
2. On the local stdio MCP server, call `grant_image_credits(amount, event_key)`. The event key is idempotent.
3. Check `image_credit_balance`.
4. Call `create_image_job(catalog_model_id, prompt, idempotency_key)`. This explicitly submits a provider request and may incur provider charges.
5. Check the returned job, balance, and asset metadata; later use `read_image_job` and `list_image_assets`.

The same tenant-scoped image tools are available through the authenticated MCP server. Credits must be provisioned by a trusted administrative process outside that public tool surface.

## Job states and billing

- `queued`: credits reserved, provider call not yet started.
- `running`: one provider request is in progress.
- `succeeded`: assets persisted and reserved credits settled.
- `failed`: known failure; reserved credits returned.
- `reconcile_required`: provider outcome is unknown after a timeout or interrupted worker; reserved credits remain held until an owner reviews provider billing evidence.
- The owner-local stdio tool `reconcile_stale_image_jobs(stale_after_seconds=900)` flags old `running` jobs as `reconcile_required`. It never retries generation or releases credits. Use only after the configured threshold and manually verify provider-side request/billing evidence before any credit adjustment.
- Owner-local stdio tools `list_image_spend_reconciliation(limit=50)` and `settle_image_spend(job_id, actual_cost_usd_micros, evidence_reference)` list outstanding monetary reservations and settle them against a verified provider invoice/usage record. Settlement writes the evidence reference and the fixed local-owner actor to the append-only ledger. These tools are not exposed by authenticated HTTP. Never settle from an estimate or prompt text; use the provider's actual invoice/usage record.

The adapter intentionally does not retry. A timeout does not prove that the provider failed to accept or bill the request.

## Authenticated HTTP and browser UI

The opt-in HTTP server exposes these OIDC-protected routes. Every request derives its tenant from the verified bearer token; tenant IDs are never accepted from the browser.

- `GET /api/image/models`
- `GET /api/image/credits`
- `POST /api/image/jobs` with `catalog_model_id`, `prompt`, and `idempotency_key`
- `GET /api/image/jobs/{job_id}`
- `GET /api/image/assets`
- `GET /api/image/assets/{asset_id}` returns private image bytes with `no-store`

The new `ui/image-studio.html` page uses the same API URL and bearer token saved in the dashboard's session-only browser storage. It includes a model picker, prompt form, credit balance, generation status, and image gallery. Repeated attempts after a network uncertainty reuse the same idempotency key. Configure `MEHR_ALLOWED_ORIGINS` with the exact HTTPS browser origin when the UI and API are hosted on different origins.

## Boundaries not yet complete

- The authenticated REST API and browser Image Studio screen are implemented, but not yet deployed or live-tested against a real OIDC issuer.
- No live provider account/key has been configured or used in CI; tests use mocked HTTP transports and fake adapters.
- The R2 adapter and private tenant-prefixed object keys are implemented and covered by mocked storage tests. Actual R2 storage is not enabled or integration-tested yet. Production still requires bucket creation, scoped credentials, backup/retention/deletion policy, and a private authenticated asset-serving route.\n- Job, credit-ledger, and registry metadata remain in SQLite. `MEHR_DB_PATH` must point to a persistent mounted volume for a single-instance deployment; multi-replica production requires a shared transactional database and migration/recovery tests. R2 alone does not make SQLite metadata durable.
- Credit grants are administrative ledger entries, not payments. No payment processor or customer checkout has been connected.
- `reconcile_required` needs a human-reviewed provider reconciliation operation; there is no automatic refund or retry.

Do not deploy publicly until authenticated HTTP integration, durable storage, rate limits, per-tenant quotas, audit/retention policy, and real provider integration tests are complete.
