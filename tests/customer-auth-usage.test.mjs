import test from "node:test";
import assert from "node:assert/strict";
import worker from "../cloudflare/worker.mjs";
import { sha256Hex } from "../cloudflare/customer-auth.mjs";

const customerKey = "mehr_" + "a".repeat(64);
const tokenHash = await sha256Hex(customerKey);
const origin = "https://mehranbaharlo58-rgb.github.io";

function makeEnv({ limiter = true, tenantId = "tenant-a" } = {}) {
  const calls = [];
  const tenantKeys = [];
  const env = {
    ALLOWED_ORIGIN: origin,
    MEHR_API_TOKEN: "owner-test-secret-with-at-least-32-characters",
    AI_MODEL: "@cf/zai-org/glm-4.7-flash",
    AI: { async run() { calls.push("model"); return { choices: [{ message: { content: "پاسخ آزمایشی" } }] }; } },
    DB: { prepare() { return { bind(hash) { return { async first() {
      assert.equal(hash, tokenHash);
      return { tenantId, role: "customer", credentialStatus: "active", tenantStatus: "active", dailyRequestQuota: 2, dailyCharQuota: 1000, requestsPerMinute: 1 };
    } }; } }; } },
  };
  if (limiter) env.TENANT_LIMITER = {
    idFromName(id) { tenantKeys.push(id); return id; },
    get() { return { async fetch(url) {
      if (url.endsWith("/consume")) return Response.json({ ok: true, remainingRequests: 1 });
      return Response.json({ ok: true });
    } }; },
  };
  return { env, calls, tenantKeys };
}

function request(key = customerKey) {
  return new Request("https://worker.test/api/generate", {
    method: "POST",
    headers: { Origin: origin, Authorization: "Bearer " + key, "Content-Type": "application/json" },
    body: JSON.stringify({ prompt: "گزارش کارگاه" }),
  });
}

test("customer credential maps to server-resolved tenant and invokes its own limiter", async () => {
  const { env, calls, tenantKeys } = makeEnv();
  const response = await worker.fetch(request(), env);
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.ok, true);
  assert.deepEqual(tenantKeys, ["tenant-a", "tenant-a"]);
  assert.deepEqual(calls, ["model"]);
});

test("customer requests fail closed without a durable limiter binding", async () => {
  const { env, calls } = makeEnv({ limiter: false });
  const response = await worker.fetch(request(), env);
  const body = await response.json();
  assert.equal(response.status, 503);
  assert.equal(body.diagnosticCode, "tenant_limiter_binding_missing");
  assert.deepEqual(calls, []);
});

test("unknown customer key is rejected before model invocation", async () => {
  const { env, calls } = makeEnv();
  env.DB.prepare = () => ({ bind: () => ({ first: async () => null }) });
  const response = await worker.fetch(request("mehr_" + "b".repeat(64)), env);
  assert.equal(response.status, 401);
  assert.deepEqual(calls, []);
});

test("tenant limiter rejects invalid request accounting payloads", async () => {
  const { TenantRateLimiter } = await import("../cloudflare/customer-auth.mjs");
  const storage = {
    async get() { return undefined; },
    async put() {},
    async transaction(fn) { return fn(this); },
  };
  const limiter = new TenantRateLimiter({ storage });
  const response = await limiter.fetch(new Request("https://tenant-limiter/consume", {
    method: "POST", body: JSON.stringify({ requestId: "not-a-uuid", chars: 10, limits: {} }),
  }));
  assert.equal(response.status, 400);
  assert.equal((await response.json()).error, "invalid_input");
});

test("Durable Object transaction enforces daily quota without in-memory counters", async () => {
  const { TenantRateLimiter } = await import("../cloudflare/customer-auth.mjs");
  const values = new Map();
  const storage = {
    async get(key) { return values.get(key); },
    async put(key, value) { values.set(key, value); },
    async setAlarm() {},
    async transaction(fn) { return fn(this); },
  };
  const limiter = new TenantRateLimiter({ storage });
  const consume = (requestId) => limiter.fetch(new Request("https://tenant-limiter/consume", {
    method: "POST",
    body: JSON.stringify({ requestId, chars: 10, limits: { requestsPerMinute: 10, dailyRequests: 1, dailyChars: 100 } }),
  }));
  const first = await consume("11111111-1111-4111-8111-111111111111");
  const second = await consume("22222222-2222-4222-8222-222222222222");
  assert.equal(first.status, 200);
  assert.equal(second.status, 429);
  assert.equal((await second.json()).error, "quota_exceeded");
  assert.ok(values.has("usage_state"));
});

test("Durable Object enforces minute rate limit separately from daily quota", async () => {
  const { TenantRateLimiter } = await import("../cloudflare/customer-auth.mjs");
  const values = new Map();
  const storage = {
    async get(key) { return values.get(key); },
    async put(key, value) { values.set(key, value); },
    async setAlarm() {},
    async transaction(fn) { return fn(this); },
  };
  const limiter = new TenantRateLimiter({ storage });
  const consume = (requestId) => limiter.fetch(new Request("https://tenant-limiter/consume", {
    method: "POST",
    body: JSON.stringify({ requestId, chars: 1, limits: { requestsPerMinute: 1, dailyRequests: 50, dailyChars: 500 } }),
  }));
  const first = await consume("33333333-3333-4333-8333-333333333333");
  const second = await consume("44444444-4444-4444-8444-444444444444");
  assert.equal(first.status, 200);
  assert.equal(second.status, 429);
  assert.equal((await second.json()).error, "rate_limit_exceeded");
});
