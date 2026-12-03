import test from "node:test";
import { createHash, createHmac } from "node:crypto";
import assert from "node:assert/strict";
import gateway from "../cloudflare/d1-gateway.mjs";

const TOKEN = "staging-gateway-token-that-is-at-least-32-bytes";
const SIGNING_SECRET = "tenant-signing-secret-that-is-at-least-32-bytes";
const tenant = "tenant-a";
function req(path, { method = "POST", token = TOKEN, body, tenantId = tenant, timestamp = String(Math.floor(Date.now() / 1000)), signed = true } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (tenantId) headers["X-Mehr-Tenant"] = tenantId;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const raw = body === undefined ? "" : JSON.stringify(body);
  if (signed && tenantId) {
    const bodyHash = createHash("sha256").update(raw).digest("hex");
    const canonical = [method.toUpperCase(), path, tenantId, timestamp, bodyHash].join("\\n");
    headers["X-Mehr-Timestamp"] = timestamp;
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
      return { sql, values: [], bind(...values) { this.values = values; return this; } };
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
    prepare(sql) { return { sql, bind() { return this; } }; },
    async batch() { return [{ meta: { changes: 0 } }, { meta: { changes: 0 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db }));
  assert.equal(response.status, 429);
});
test("rejects over-limit quote before database writes", async () => {
  let batched = false;
  const db = {
    prepare(sql) { return { sql, bind() { return this; } }; },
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
        bind() { return this; },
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
      return { sql, values: [], bind(...values) { this.values = values; return this; } };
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
      return { sql, values: [], bind(...values) { this.values = values; return this; } };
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
    prepare(sql) { statements.push(sql); return { bind() { return this; } }; },
    async batch() { return [{ meta: { changes: 1 } }, { meta: { changes: 1 } }]; },
  };
  const response = await gateway.fetch(req("/internal/v1/jobs/reserve", { body: payload }), env({ DB: db }));
  assert.equal(response.status, 201);
  assert.match(statements[0], /CASE WHEN state = 'settled' THEN COALESCE\(actual_usd_micros, amount_usd_micros\)/);
});
