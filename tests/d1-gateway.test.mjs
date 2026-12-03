import test from "node:test";
import assert from "node:assert/strict";
import gateway from "../cloudflare/d1-gateway.mjs";

const TOKEN = "staging-gateway-token-that-is-at-least-32-bytes";
const tenant = "tenant-a";
function req(path, { method = "POST", token = TOKEN, body, tenantId = tenant } = {}) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (tenantId) headers["X-Mehr-Tenant"] = tenantId;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  return new Request("https://d1-gateway.test" + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body),
  });
}
function env(overrides = {}) {
  return {
    GATEWAY_TOKEN: TOKEN,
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
