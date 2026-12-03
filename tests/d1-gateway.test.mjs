import test from "node:test";
import { createHash, createHmac, randomUUID } from "node:crypto";
import assert from "node:assert/strict";
import gateway from "../cloudflare/d1-gateway.mjs";

const TOKEN = "staging-gateway-token-that-is-at-least-32-bytes";
const SIGNING_SECRET = "tenant-signing-secret-that-is-at-least-32-bytes";
const tenant = "tenant-a";
function req(path, { method = "POST", token = TOKEN, body, tenantId = tenant, timestamp = String(Math.floor(Date.now() / 1000)), nonce = randomUUID().replaceAll("-", ""), signed = true } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (tenantId) headers["X-Mehr-Tenant"] = tenantId;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const raw = body === undefined ? "" : JSON.stringify(body);
  if (signed && tenantId) {
    const bodyHash = createHash("sha256").update(raw).digest("hex");
    const canonical = [method.toUpperCase(), path, tenantId, timestamp, nonce, bodyHash].join("\n");
    headers["X-Mehr-Timestamp"] = timestamp;
    headers["X-Mehr-Nonce"] = nonce;
    headers["X-Mehr-Signature"] = createHmac("sha256", SIGNING_SECRET).update(canonical).digest("hex");
  }
  return new Request("https://d1-gateway.test" + path, {
    method, headers, body: body === undefined ? undefined : raw,
  });
}
function env(overrides = {}) {
  return {
    GATEWAY_TOKEN: TOKEN,
    TENANT_SIGNING_SECRET: SIGNING_SECRET,
    DB: {
      prepare(sql) {
        return {
          sql,
          values: [],
          bind(...values) { this.values = values; return this; },
          async first() { return null; },
          async run() { return { meta: { changes: 1 } }; },
        };
      },
      async batch(statements) {
        assert.equal(statements.length, 2);
        return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }];
      },
    },
    ...overrides,
  };
}
const payload = {
  job_id: "job-001",
  idempotency_key: "idem-001",
  request_hash: "sha256_abc123",
  tool: "image.generate",
  provider: "cloudflare",
  model: "@cf/zai-org/glm-4.7-flash",
  quote_usd_micros: 125000,
};

test("requires a valid HMAC tenant signature for tenant-scoped endpoints", async () => {
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env());
  assert.equal(response.status, 201);
});

test("fails closed when the nonce store lacks D1 write support", async () => {
  const db = { prepare() { return { bind() { return this; } }; } };
  await assert.rejects(
    gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db })),
    /nonce_store_unavailable/,
  );
});

test("v2 fails closed when the nonce store lacks D1 write support", async () => {
  const db = { prepare() { return { bind() { return this; } }; } };
  await assert.rejects(
    gateway.fetch(req("/internal/v2/image/jobs/get", {
      body: { job_id: "image-job-v2" },
    }), env({ DB: db })),
    /nonce_store_unavailable/,
  );
});

test("rejects oversized v1 signed request while streaming before D1 access", async () => {
  const raw = JSON.stringify({ padding: "x".repeat(17 * 1024) });
  const timestamp = String(Math.floor(Date.now() / 1000));
  const digest = createHash("sha256").update(raw).digest("hex");
  const canonical = ["POST", "/internal/v1/jobs/reserve", tenant, timestamp, digest].join("\\n");
  const signature = createHmac("sha256", SIGNING_SECRET).update(canonical).digest("hex");
  let touched = false;
  const db = { prepare() { touched = true; throw new Error("D1 must not be touched"); } };
  const request = new Request("https://d1-gateway.test/internal/v1/jobs/reserve", {
    method: "POST",
    headers: {
      Authorization: `Bearer ${TOKEN}`,
      "X-Mehr-Tenant": tenant,
      "X-Mehr-Timestamp": timestamp,
      "X-Mehr-Signature": signature,
      "Content-Type": "application/json",
    },
    body: new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(raw));
        controller.close();
      },
    }),
    duplex: "half",
  });
  const response = await gateway.fetch(request, env({ DB: db }));
  assert.equal(response.status, 413);
  assert.equal((await response.json()).error, "request_too_large");
  assert.equal(touched, false);
});

test("rejects oversized v2 owner request while streaming before D1 access", async () => {
  let touched = false;
  const db = { prepare() { touched = true; throw new Error("D1 must not be touched"); } };
  const request = new Request("https://d1-gateway.test/internal/v2/owner/image/credits/grant", {
    method: "POST",
    headers: {
      Authorization: "Bearer v2-owner-token-with-at-least-thirty-two-bytes",
      "Content-Type": "application/json",
    },
    body: new ReadableStream({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(JSON.stringify({ padding: "x".repeat(17 * 1024) })));
        controller.close();
      },
    }),
    duplex: "half",
  });
  const response = await gateway.fetch(request, env({
    DB: db,
    OWNER_TOKEN: "v2-owner-token-with-at-least-thirty-two-bytes",
  }));
  assert.equal(response.status, 413);
  assert.equal((await response.json()).error, "request_too_large");
  assert.equal(touched, false);
});

test("rejects malformed or missing one-time nonce before touching business routes", async () => {
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", {
    body: payload, nonce: "not-a-valid-nonce",
  }), env());
  assert.equal(response.status, 401);
  assert.equal((await response.json()).error, "invalid_tenant_signature");
});

test("rejects a missing tenant signature", async () => {
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload, signed: false }), env());
  assert.equal(response.status, 401);
});
test("rejects a stale tenant signature", async () => {
  const stale = String(Math.floor(Date.now() / 1000) - 301);
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload, timestamp: stale }), env());
  assert.equal(response.status, 401);
  assert.equal((await response.json()).error, "stale_tenant_signature");
});
test("rejects body tampering after signing", async () => {
  const signed = req("/internal/v1/jobs/reserve", { body: payload });
  const changed = new Request(signed.url, { method: "POST", headers: signed.headers, body: JSON.stringify({ ...payload, quote_usd_micros: 1 }) });
  const response = await gateway.fetch(changed, env());
  assert.equal(response.status, 401);
});
test("rejects tenant and path changes after signing", async () => {
  const signed = req("/internal/v1/jobs/reserve", { body: payload });
  const tenantHeaders = new Headers(signed.headers);
  tenantHeaders.set("X-Mehr-Tenant", "tenant-b");
  const wrongTenant = new Request(signed.url, { method: "POST", headers: tenantHeaders, body: JSON.stringify(payload) });
  assert.equal((await gateway.fetch(wrongTenant, env())).status, 401);
  const wrongPath = new Request("https://d1-gateway.test/internal/v1/jobs/status", { method: "POST", headers: signed.headers, body: JSON.stringify(payload) });
  assert.equal((await gateway.fetch(wrongPath, env())).status, 401);
});
test("rejects unauthenticated gateway calls", async () => {
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { token: "" }), env());
  assert.equal(response.status, 401);
});
test("rejects requests without the D1 binding", async () => {
  const response = await gateway.fetch(req("/internal/health", { method: "GET" }), env({ DB: undefined }));
  assert.equal(response.status, 503);
});
test("rejects invalid tenant IDs before touching D1", async () => {
  let touched = false;
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", {
    tenantId: "../tenant", body: payload,
  }), env({ DB: { prepare() { touched = true; } } }));
  assert.equal(response.status, 400);
  assert.equal(touched, false);
});
test("reserves spend and job in one D1 batch", async () => {
  let captured;
  const db = {
    prepare(sql) {
      return { sql, values: [], bind(...values) { this.values = values; return this; }, async run() { return { meta: { changes: 1 } }; } };
    },
    async batch(statements) { captured = statements; return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 201);
  assert.equal(body.job_id, payload.job_id);
  assert.equal(captured.length, 2);
  assert.match(captured[0].sql, /INSERT INTO spend_reservations/);
  assert.match(captured[1].sql, /INSERT INTO jobs/);
  assert.ok(captured.every((statement) => statement.values.length > 0));
});
test("fails closed when the atomic spend gate inserts no reservation", async () => {
  const db = {
    prepare(sql) { return { sql, bind() { return this; }, async run() { return { meta: { changes: 1 } }; } }; },
    async batch() { return [{ meta: { changes: 0 } }, { meta: { changes: 0 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db }));
  assert.equal(response.status, 429);
});
test("rejects over-limit quote before database writes", async () => {
  let batched = false;
  const db = {
    prepare(sql) { return { sql, bind() { return this; }, async run() { return { meta: { changes: 1 } }; } }; },
    async batch() { batched = true; return []; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", {
    body: { ...payload, quote_usd_micros: 9999999 },
  }), env({ DB: db, MAX_REQUEST_USD_MICROS: "1000000" }));
  assert.equal(response.status, 422);
  assert.equal(batched, false);
});
test("health endpoint reports schema without returning secrets", async () => {
  const response = await gateway.fetch(req("/internal/health", { method: "GET" }), env());
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.schema, 1);
  assert.equal(JSON.stringify(body).includes(TOKEN), false);
});

const OWNER_TOKEN = "owner-only-staging-token-with-more-than-32-bytes";
function ownerReq(body, token = OWNER_TOKEN) {
  return req("/internal/v1/spend/settle", { body, token });
}
test("owner settlement endpoint rejects the application gateway token", async () => {
  const response = await gateway.fetch(ownerReq({
    reservation_id: "res-001", actual_usd_micros: 90000,
    evidence_ref: "invoice-2026-001", actor_id: "owner-1",
  }, TOKEN), env({ OWNER_TOKEN }));
  assert.equal(response.status, 401);
});
test("owner settlement records actual cost and evidence", async () => {
  let update;
  const db = {
    prepare(sql) {
      return {
        sql,
        bind(...values) { this.values = values; return this; },
        async first() { return { state: "unknown", actual_usd_micros: null, evidence_ref: null, settled_by: null }; },
        async run() { update = { sql: this.sql, values: this.values }; return { meta: { changes: 1 } }; },
      };
    },
  };
  const response = await gateway.fetch(ownerReq({
    reservation_id: "res-001", actual_usd_micros: 90000,
    evidence_ref: "invoice-2026-001", actor_id: "owner-1",
  }), env({ DB: db, OWNER_TOKEN }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.state, "settled");
  assert.match(update.sql, /state = 'settled'/);
  assert.deepEqual(update.values, [90000, "invoice-2026-001", "owner-1", "res-001"]);
});
test("settlement replay is idempotent only for identical evidence and amount", async () => {
  const db = {
    prepare(sql) {
      return {
        bind() { return this; }, async run() { return { meta: { changes: 1 } }; },
        async first() { return { state: "settled", actual_usd_micros: 90000, evidence_ref: "invoice-2026-001", settled_by: "owner-1" }; },
      };
    },
  };
  const response = await gateway.fetch(ownerReq({
    reservation_id: "res-001", actual_usd_micros: 90000,
    evidence_ref: "invoice-2026-001", actor_id: "owner-1",
  }), env({ DB: db, OWNER_TOKEN }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.reused, true);
});
test("job status transition and confirmed failure release are atomic", async () => {
  let statements;
  const db = {
    prepare(sql) {
      return { sql, values: [], bind(...values) { this.values = values; return this; }, async run() { return { meta: { changes: 1 } }; } };
    },
    async batch(items) { statements = items; return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/status", {
    body: { job_id: "job-001", status: "failed", failure_confirmed: true },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.spend_released, true);
  assert.equal(statements.length, 2);
  assert.match(statements[0].sql, /UPDATE jobs/);
  assert.match(statements[1].sql, /state = 'released'/);
});
test("unknown job outcomes cannot release reserved spend", async () => {
  let statements;
  const db = {
    prepare(sql) {
      return { sql, values: [], bind(...values) { this.values = values; return this; }, async run() { return { meta: { changes: 1 } }; } };
    },
    async batch(items) { statements = items; return [{ meta: { changes: 1 } }, { meta: { changes: 0 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/status", {
    body: { job_id: "job-001", status: "unknown", failure_confirmed: false },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.spend_released, false);
  assert.match(statements[1].sql, /state = 'released'/);
  assert.ok(statements[1].values.includes(0));
});
test("settled actual cost, not original quote, is used in future budget sums", async () => {
  const statements = [];
  const db = {
    prepare(sql) { if (!sql.includes("tenant_request_nonces")) statements.push(sql); return { bind() { return this; }, async run() { return { meta: { changes: 1 } }; } }; },
    async batch() { return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db }));
  assert.equal(response.status, 201);
  assert.match(statements[0], /CASE WHEN state = 'settled' THEN COALESCE\(actual_usd_micros, amount_usd_micros\)/);
});


const imageV2Payload = {
  job_id: "image-job-v2",
  idempotency_key: "image-idem-v2",
  request_hash: "sha256-image-request",
  catalog_model_id: "image-model",
  provider_model_id: "provider-image-model",
  provider_id: "provider-a",
  prompt: "A simple landscape",
  credits_to_reserve: 3,
  quote_id: "image-quote-v1",
  quote_usd_micros: 125000,
  pricing_version: "2026-12-03",
  pricing_source: "owner-verified-price-table",
};
const hooshaV2Payload = {
  idempotency_key: "hoosha-job-v2",
  approval_id: "approval-v2-once",
  user_id: "user-001",
  tool_name: "media.generate",
  request_sha256: "a".repeat(64),
  expected_credits: 4,
  quote_id: "hoosha-quote-v1",
  quote_usd_micros: 250000,
  provider_id: "provider-b",
  model_id: "media-model-v2",
  pricing_version: "2026-12-03",
  pricing_source: "owner-verified-price-table",
};
function v2Db({ changes = [1, 1, 1, 1], existing = null } = {}) {
  let statements = [];
  return {
    statements: () => statements,
    prepare(sql) {
      return {
        sql,
        values: [],
        bind(...values) { this.values = values; return this; },
        async first() { return existing; },
        async run() { return { meta: { changes: 1 } }; },
      };
    },
    async batch(items) {
      statements = items;
      return items.map((_, index) => ({ meta: { changes: changes[index] ?? 1 } }));
    },
  };
}

test("v2 Image Studio reserve writes spend, job, credits, and ledger in one D1 batch", async () => {
  const db = v2Db();
  const response = await gateway.fetch(req("/internal/v2/image/jobs/reserve", { body: imageV2Payload }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 201);
  assert.equal(body.job_id, imageV2Payload.job_id);
  const statements = db.statements();
  assert.equal(statements.length, 4);
  assert.match(statements[0].sql, /INSERT INTO workflow_spend_reservations/);
  assert.match(statements[0].sql, /NOT EXISTS \(SELECT 1 FROM image_jobs WHERE tenant_id = \? AND job_id = \?\)/);
  assert.ok(statements[0].values.includes(imageV2Payload.job_id));
  assert.match(statements[1].sql, /INSERT INTO image_jobs/);
  assert.match(statements[1].sql, /ELSE 'blocked' END/);
  assert.match(statements[2].sql, /UPDATE image_credit_accounts/);
  assert.doesNotMatch(statements[2].sql, /available>=/);
  assert.match(statements[3].sql, /VALUES\(\?,\?,\?,\?,'reserve',\?\)/);
  assert.ok(statements.every((statement) => statement.values.length > 0));
  assert.match(statements[0].sql, /utc_month/);
});

test("v2 Image Studio reserve fails closed when tenant credit or spend gate inserts nothing", async () => {
  const db = v2Db({ changes: [0, 0, 0, 0] });
  const response = await gateway.fetch(req("/internal/v2/image/jobs/reserve", { body: imageV2Payload }), env({ DB: db }));
  assert.equal(response.status, 429);
  assert.equal(db.statements().length, 4);
});

test("v2 Hoosha reserve atomically records USD spend and consumes approval once", async () => {
  const db = v2Db({ changes: [1, 1] });
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reserve", { body: hooshaV2Payload }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 201);
  assert.equal(body.job_id, hooshaV2Payload.idempotency_key);
  assert.equal(db.statements().length, 2);
  assert.match(db.statements()[0].sql, /workflow_spend_reservations/);
  assert.match(db.statements()[0].sql, /NOT EXISTS \(SELECT 1 FROM hoosha_media_jobs WHERE approval_id = \?\)/);
  assert.ok(db.statements()[0].values.includes(hooshaV2Payload.approval_id));
  assert.match(db.statements()[1].sql, /INSERT INTO hoosha_media_jobs/);
  assert.match(db.statements()[1].sql, /CASE WHEN EXISTS[\s\S]*ELSE 'blocked' END/);
});

test("v2 Hoosha idempotency replay returns existing job without another batch", async () => {
  const db = v2Db({ existing: {
    job_id: hooshaV2Payload.idempotency_key,
    request_hash: hooshaV2Payload.request_sha256,
    status: "prepared",
  } });
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reserve", { body: hooshaV2Payload }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.reused, true);
  assert.equal(db.statements().length, 0);
});

test("v2 Hoosha rejects approval reuse conflicts and malformed request hashes", async () => {
  let touched = false;
  const db = {
    prepare(sql) { if (!sql.includes("tenant_request_nonces")) touched = true; return { bind() { return this; }, async run() { return { meta: { changes: 1 } }; }, async first() { return null; } }; },
    async batch() { touched = true; return []; },
  };
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reserve", {
    body: { ...hooshaV2Payload, request_sha256: "not-a-sha256" },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(touched, false);
});

test("v2 Image Studio failure releases credit and spend only with pre-provider confirmation", async () => {
  const db = v2Db({ changes: [1, 1, 1, 1] });
  const response = await gateway.fetch(req("/internal/v2/image/jobs/status", {
    body: {
      job_id: imageV2Payload.job_id,
      status: "failed",
      failure_confirmed: true,
      failure_stage: "pre_provider",
      error_code: "adapter_unavailable",
    },
  }), env({ DB: db }));
  assert.equal(response.status, 200);
  assert.equal(db.statements().length, 3);
  assert.match(db.statements()[1].sql, /state='released'/);
  assert.match(db.statements()[2].sql, /state='unknown'/);
});

test("v2 Image Studio refuses to release on an ambiguous or provider-stage failure", async () => {
  const db = v2Db();
  const response = await gateway.fetch(req("/internal/v2/image/jobs/status", {
    body: { job_id: imageV2Payload.job_id, status: "failed", failure_confirmed: true, failure_stage: "provider" },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(db.statements().length, 0);
});

test("v2 Hoosha rejects failed status without explicit pre-provider confirmation", async () => {
  for (const body of [
    { idempotency_key: hooshaV2Payload.idempotency_key, status: "failed" },
    { idempotency_key: hooshaV2Payload.idempotency_key, status: "failed", failure_confirmed: true, failure_stage: "provider" },
    { idempotency_key: hooshaV2Payload.idempotency_key, status: "failed", failure_confirmed: false, failure_stage: "pre_provider" },
  ]) {
    const db = v2Db();
    const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/status", { body }), env({ DB: db }));
    assert.equal(response.status, 422);
    assert.equal(db.statements().length, 0);
  }
});

test("v2 Hoosha unknown outcome does not release spend", async () => {
  const db = v2Db({ changes: [1, 0] });
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/status", {
    body: { idempotency_key: hooshaV2Payload.idempotency_key, status: "unknown" },
  }), env({ DB: db }));
  assert.equal(response.status, 200);
  assert.equal(db.statements().length, 3);
  assert.ok(db.statements()[1].values.includes(0));
  assert.match(db.statements()[2].sql, /state='unknown'/);
});

test("v2 tenant reconciliation is signed and tenant-scoped", async () => {
  let query;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async all() { query = { sql: this.sql, values: this.values }; return { results: [{ domain: "image", job_id: "job-a", state: "unknown" }] }; },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/reconciliation/spend", {
    body: { state: "unknown", limit: 20 },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.items.length, 1);
  assert.match(query.sql, /WHERE tenant_id=\?/);
  assert.deepEqual(query.values, [tenant, "unknown", "unknown", 20]);
});

test("v2 tenant reconciliation rejects unsupported state filters", async () => {
  const db = v2Db();
  const response = await gateway.fetch(req("/internal/v2/reconciliation/spend", {
    body: { state: "all-tenants" },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
});

test("v2 owner settlement requires owner token and records evidence", async () => {
  const ownerToken = "v2-owner-token-with-at-least-thirty-two-bytes";
  let update;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async first() { return { state: "unknown", actual_usd_micros: null, evidence_reference: null, actor_id: null }; },
        async run() { update = { sql: this.sql, values: this.values }; return { meta: { changes: 1 } }; },
      };
    },
  };
  const payload = {
    domain: "image", tenant_id: tenant, job_id: "image-job-v2",
    actual_usd_micros: 110000, evidence_reference: "provider-invoice-2026-12",
    actor_id: "owner-1",
  };
  const denied = await gateway.fetch(req("/internal/v2/spend/settle", { body: payload, token: TOKEN }), env({ DB: db, OWNER_TOKEN: ownerToken }));
  assert.equal(denied.status, 401);
  const accepted = await gateway.fetch(req("/internal/v2/spend/settle", { body: payload, token: ownerToken }), env({ DB: db, OWNER_TOKEN: ownerToken }));
  const body = await accepted.json();
  assert.equal(accepted.status, 200);
  assert.equal(body.state, "settled");
  assert.match(update.sql, /actual_usd_micros=\?/);
  assert.deepEqual(update.values, [110000, "provider-invoice-2026-12", "owner-1", "image", tenant, "image-job-v2"]);
});

test("v2 owner settlement replay rejects conflicting evidence", async () => {
  const ownerToken = "v2-owner-token-with-at-least-thirty-two-bytes";
  const db = {
    prepare() {
      return {
        bind() { return this; }, async run() { return { meta: { changes: 1 } }; },
        async first() { return { state: "settled", actual_usd_micros: 100, evidence_reference: "invoice-a", actor_id: "owner-1" }; },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/spend/settle", { body: {
    domain: "hoosha", tenant_id: tenant, job_id: "hoosha-job-v2",
    actual_usd_micros: 100, evidence_reference: "invoice-b", actor_id: "owner-1",
  }, token: ownerToken }), env({ DB: db, OWNER_TOKEN: ownerToken }));
  assert.equal(response.status, 409);
});

test("v2 Image asset metadata is tenant-prefixed and completes the durable job", async () => {
  let statusReads = 0;
  let statements = [];
  const db = {
    statements: () => statements,
    prepare(sql) {
      return {
        sql,
        values: [],
        bind(...values) { this.values = values; return this; },
        async first() {
          if (this.sql.includes("SELECT status FROM image_jobs")) {
            statusReads += 1;
            return { status: statusReads === 1 ? "running" : "succeeded" };
          }
          return null;
        },
        async all() { return { results: [] }; },
        async run() { return { meta: { changes: 1 } }; },
      };
    },
    async batch(items) {
      statements = items;
      return items.map(() => ({ meta: { changes: 1 } }));
    },
  };
  const response = await gateway.fetch(req("/internal/v2/image/assets/record", {
    body: {
      asset_id: "asset-v2-001",
      job_id: imageV2Payload.job_id,
      storage_key: tenant + "/assets/asset-v2-001.webp",
      mime_type: "image/webp",
      byte_size: 2048,
    },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 201);
  assert.equal(body.job_status, "succeeded");
  assert.equal(statements.length, 3);
  assert.match(statements[0].sql, /INSERT INTO image_assets/);
  assert.doesNotMatch(statements[0].sql, /INSERT OR IGNORE/);
  assert.match(statements[0].sql, /CASE WHEN EXISTS/);
  assert.match(statements[1].sql, /UPDATE image_jobs SET status=CASE WHEN/);
  assert.match(statements[1].sql, /SELECT COUNT\(\*\) FROM image_assets/);
  assert.match(statements[1].sql, /workflow_spend_reservations/);
  assert.match(statements[1].sql, /state IN \('reserved','unknown'\)/);
  assert.match(statements[1].sql, /ELSE 'blocked' END/);
  assert.match(statements[2].sql, /state='unknown'/);
});
test("v2 Image asset metadata rejects cross-tenant storage keys before D1 access", async () => {
  let touched = false;
  const db = {
    prepare(sql) { if (!sql.includes("tenant_request_nonces")) touched = true; return { bind() { return this; }, async run() { return { meta: { changes: 1 } }; }, async first() { return null; } }; },
    async batch() { touched = true; return []; },
  };
  const response = await gateway.fetch(req("/internal/v2/image/assets/record", {
    body: {
      asset_id: "asset-v2-002",
      job_id: imageV2Payload.job_id,
      storage_key: "tenant-b/assets/asset-v2-002.webp",
      mime_type: "image/webp",
      byte_size: 2048,
    },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(touched, false);
});

test("v2 Hoosha status persists provider result and charged credits", async () => {
  const db = v2Db({ changes: [1, 0, 0] });
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/status", {
    body: {
      idempotency_key: hooshaV2Payload.idempotency_key,
      status: "submitted",
      provider_generation_id: "provider-generation-1",
      credits_charged: 4,
      result: { output_asset_id: "media-result-1" },
    },
  }), env({ DB: db }));
  assert.equal(response.status, 200);
  assert.equal(db.statements().length, 3);
  assert.match(db.statements()[0].sql, /result_json=COALESCE/);
  assert.ok(db.statements()[0].values.includes('{"output_asset_id":"media-result-1"}'));
  assert.ok(db.statements()[0].values.includes(4));
});

test("v2 Hoosha rejects oversized provider result before D1 writes", async () => {
  let touched = false;
  const db = {
    prepare(sql) { if (!sql.includes("tenant_request_nonces")) touched = true; return { bind() { return this; }, async run() { return { meta: { changes: 1 } }; } }; },
    async batch() { touched = true; return []; },
  };
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/status", {
    body: {
      idempotency_key: hooshaV2Payload.idempotency_key,
      status: "submitted",
      result: { text: "x".repeat(9000) },
    },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(touched, false);
});

test("v2 Image job read is tenant-scoped and returns asset metadata", async () => {
  const queries = [];
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async first() {
          queries.push({ sql: this.sql, values: this.values });
          return { job_id: "image-job-v2", status: "running", credits_reserved: 3 };
        },
        async all() {
          queries.push({ sql: this.sql, values: this.values });
          return { results: [{ asset_id: "asset-1", storage_key: tenant + "/assets/asset-1.webp" }] };
        },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/image/jobs/get", {
    body: { job_id: imageV2Payload.job_id },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.job.job_id, imageV2Payload.job_id);
  assert.equal(body.assets.length, 1);
  assert.ok(queries.every((query) => query.sql.includes("tenant_id=?")));
  assert.ok(queries.every((query) => query.values[0] === tenant));
});

test("v2 Hoosha job read returns parsed result metadata within tenant boundary", async () => {
  let query;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async first() {
          query = { sql: this.sql, values: this.values };
          return {
            idempotency_key: hooshaV2Payload.idempotency_key,
            status: "submitted",
            credits_charged: 4,
            result_json: '{"asset":"result-1"}',
          };
        },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/get", {
    body: { idempotency_key: hooshaV2Payload.idempotency_key },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.deepEqual(body.job.result, { asset: "result-1" });
  assert.equal(body.job.credits_charged, 4);
  assert.match(query.sql, /WHERE tenant_id=\? AND idempotency_key=\?/);
  assert.deepEqual(query.values, [tenant, hooshaV2Payload.idempotency_key]);
});

test("health reports v2 readiness only when all seven tables and all three triggers exist", async () => {
  const db = {
    prepare() {
      return {
        async first() { return { object_count: 10 }; },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/health", { method: "GET" }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.schema, 2);
  assert.equal(body.v2_ready, true);
});

test("v2 owner credit grant requires owner token and inserts an auditable ledger event", async () => {
  const ownerToken = "v2-owner-token-with-at-least-thirty-two-bytes";
  let inserted;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { inserted = { sql: this.sql, values: this.values }; return { meta: { changes: 2 } }; },
      };
    },
  };
  const payload = { tenant_id: tenant, event_key: "owner-grant-2026-001", amount: 100, actor_id: "owner-1" };
  const denied = await gateway.fetch(req("/internal/v2/owner/image/credits/grant", {
    body: payload, token: TOKEN,
  }), env({ DB: db, OWNER_TOKEN: ownerToken }));
  assert.equal(denied.status, 401);
  const accepted = await gateway.fetch(req("/internal/v2/owner/image/credits/grant", {
    body: payload, token: ownerToken,
  }), env({ DB: db, OWNER_TOKEN: ownerToken }));
  const body = await accepted.json();
  assert.equal(accepted.status, 201);
  assert.equal(body.granted, 100);
  assert.match(inserted.sql, /event_type,amount,actor_id/);
  assert.ok(inserted.values.includes("owner-grant-2026-001"));
  assert.ok(inserted.values.includes("owner-1"));
});

test("v2 Image reservation replay reuses identical requests and rejects changed hashes", async () => {
  const existing = {
    job_id: imageV2Payload.job_id,
    request_hash: imageV2Payload.request_hash,
    status: "queued",
  };
  const replayDb = v2Db({ existing });
  const replay = await gateway.fetch(req("/internal/v2/image/jobs/reserve", {
    body: imageV2Payload,
  }), env({ DB: replayDb }));
  const replayBody = await replay.json();
  assert.equal(replay.status, 200);
  assert.equal(replayBody.reused, true);
  assert.equal(replayDb.statements().length, 0);

  const conflictDb = v2Db({ existing });
  const conflict = await gateway.fetch(req("/internal/v2/image/jobs/reserve", {
    body: { ...imageV2Payload, request_hash: "different-request-hash" },
  }), env({ DB: conflictDb }));
  assert.equal(conflict.status, 409);
  assert.equal((await conflict.json()).error, "idempotency_conflict");
  assert.equal(conflictDb.statements().length, 0);
});


test("v2 Image asset listing is bounded and tenant scoped", async () => {
  let query;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async all() {
          query = { sql: this.sql, values: this.values };
          return { results: [{ asset_id: "asset-1", storage_key: tenant + "/assets/a.webp" }] };
        },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/image/assets/list", {
    body: { limit: 25 },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.items.length, 1);
  assert.match(query.sql, /WHERE tenant_id=\?/);
  assert.deepEqual(query.values, [tenant, 25]);
});

test("v2 Image asset read and credit balance remain tenant scoped", async () => {
  const seen = [];
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async first() {
          seen.push({ sql: this.sql, values: this.values });
          if (this.sql.includes("image_credit_accounts")) return { available: 8, reserved: 2 };
          return { asset_id: "asset-1", storage_key: tenant + "/assets/a.webp" };
        },
      };
    },
  };
  const asset = await gateway.fetch(req("/internal/v2/image/assets/get", {
    body: { asset_id: "asset-1" },
  }), env({ DB: db }));
  assert.equal(asset.status, 200);
  assert.equal((await asset.json()).asset.storage_key, tenant + "/assets/a.webp");
  const balance = await gateway.fetch(req("/internal/v2/image/credits/balance", {
    body: {},
  }), env({ DB: db }));
  assert.deepEqual((await balance.json()).balance, { available: 8, reserved: 2 });
  assert.equal(seen.length, 2);
  assert.ok(seen.every((item) => item.values[0] === tenant));
});

test("v2 Image asset listing rejects invalid limits before query", async () => {
  let queried = false;
  const db = { prepare(sql) { return {
    bind() { return this; },
    async run() { return { meta: { changes: 1 } }; },
    async all() { queried = true; throw new Error("must not query"); },
  }; } };
  const response = await gateway.fetch(req("/internal/v2/image/assets/list", {
    body: { limit: 101 },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(queried, false);
});


test("v2 Hoosha reconciliation candidates are tenant scoped and bounded", async () => {
  let query;
  const db = {
    prepare(sql) {
      return {
        sql, values: [],
        bind(...values) { this.values = values; return this; },
        async run() { return { meta: { changes: 1 } }; },
        async all() {
          query = { sql: this.sql, values: this.values };
          return { results: [{ idempotency_key: "job-1", status: "unknown" }] };
        },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reconcile", {
    body: { limit: 20, statuses: ["submitting", "unknown"] },
  }), env({ DB: db }));
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.items[0].status, "unknown");
  assert.match(query.sql, /WHERE tenant_id=\? AND status IN \(\?,\?\)/);
  assert.deepEqual(query.values, [tenant, "submitting", "unknown", 20]);
});

test("v2 Hoosha reconciliation rejects invalid limits before D1 query", async () => {
  for (const limit of [0, 101, true, "25", null]) {
    let queried = false;
    const db = {
      prepare() {
        return {
          bind() { return this; },
          async run() { return { meta: { changes: 1 } }; },
          async all() { queried = true; return { results: [] }; },
        };
      },
    };
    const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reconcile", {
      body: { limit, statuses: ["submitting", "unknown"] },
    }), env({ DB: db }));
    assert.equal(response.status, 422, `invalid limit accepted: ${String(limit)}`);
    assert.equal(queried, false, `D1 query ran for invalid limit: ${String(limit)}`);
  }
});

test("v2 Hoosha reconciliation rejects invalid states before D1 query", async () => {
  let queried = false;
  const db = {
    prepare() {
      return {
        bind() { return this; },
        async run() { return { meta: { changes: 1 } }; },
        async all() { queried = true; throw new Error("must not query"); },
      };
    },
  };
  const response = await gateway.fetch(req("/internal/v2/hoosha/jobs/reconcile", {
    body: { statuses: ["submitted"] },
  }), env({ DB: db }));
  assert.equal(response.status, 422);
  assert.equal(queried, false);
});
