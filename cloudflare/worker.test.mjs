import test from "node:test";
import assert from "node:assert/strict";
import worker from "./worker.mjs";

const ORIGIN = "https://mehranbaharlo58-rgb.github.io";
const ENV = {
  ALLOWED_ORIGIN: ORIGIN,
  TURNSTILE_SECRET: "t".repeat(40),
  TURNSTILE_SITEKEY: "public-site-key",
  TURNSTILE_HOSTNAMES: "mehranbaharlo58-rgb.github.io",
  IAI_SESSION_SIGNING_SECRET: "s".repeat(48),
  MEHR_API_TOKEN: "o".repeat(48),
  SESSION_LIMITER: { limit: async () => ({ success: true }) },
  GENERATION_LIMITER: { limit: async () => ({ success: true }) },
  AI: { run: async () => ({ response: "پاسخ آزمایشی" }) }
};

function request(path, { method = "GET", token, body, origin = ORIGIN } = {}) {
  const headers = { Origin: origin, "CF-Connecting-IP": "203.0.113.10" };
  if (token) headers.Authorization = "Bearer " + token;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  return new Request("https://worker.example" + path, {
    method, headers, body: body === undefined ? undefined : JSON.stringify(body)
  });
}
async function payload(response) { return response.json(); }

test("guest config exposes only the public sitekey for the allowed hostname", async () => {
  const ok = await worker.fetch(request("/api/config"), ENV);
  assert.equal(ok.status, 200);
  const config = await payload(ok);
  assert.equal(config.guest_enabled, true);
  assert.equal(config.turnstile_sitekey, "public-site-key");
  assert.equal("TURNSTILE_SECRET" in config, false);
  const other = await worker.fetch(request("/api/config", { origin: "https://evil.example" }), ENV);
  assert.equal(other.status, 403);
});

test("Turnstile challenge creates a short-lived session that can generate", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    success: true, action: "iai_guest_session", hostname: "mehranbaharlo58-rgb.github.io"
  }), { status: 200, headers: { "content-type": "application/json" } });
  try {
    const sessionResponse = await worker.fetch(request("/api/session", {
      method: "POST", body: { turnstileToken: "one-time-challenge" }
    }), ENV);
    assert.equal(sessionResponse.status, 200);
    const session = await payload(sessionResponse);
    assert.equal(session.expires_in, 900);
    assert.equal(typeof session.token, "string");
    const generated = await worker.fetch(request("/api/generate", {
      method: "POST", token: session.token,
      body: { messages: [{ role: "user", content: "سلام" }] }
    }), ENV);
    assert.equal(generated.status, 200);
    assert.equal((await payload(generated)).generated.text, "پاسخ آزمایشی");
  } finally { globalThis.fetch = originalFetch; }
});

test("Turnstile action or hostname mismatch is rejected", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => new Response(JSON.stringify({
    success: true, action: "wrong_action", hostname: "mehranbaharlo58-rgb.github.io"
  }), { status: 200 });
  try {
    const response = await worker.fetch(request("/api/session", {
      method: "POST", body: { turnstileToken: "challenge" }
    }), ENV);
    assert.equal(response.status, 403);
    assert.equal((await payload(response)).error, "challenge_failed");
  } finally { globalThis.fetch = originalFetch; }
});

test("missing signing configuration and denied rate limits fail closed", async () => {
  const noSecret = await worker.fetch(request("/api/session", {
    method: "POST", body: { turnstileToken: "challenge" }
  }), { ...ENV, IAI_SESSION_SIGNING_SECRET: "" });
  assert.equal(noSecret.status, 503);
  const limited = await worker.fetch(request("/api/session", {
    method: "POST", body: { turnstileToken: "challenge" }
  }), { ...ENV, SESSION_LIMITER: { limit: async () => ({ success: false }) } });
  assert.equal(limited.status, 429);
});

test("tampered guest sessions cannot call the model", async () => {
  const response = await worker.fetch(request("/api/generate", {
    method: "POST", token: "not.a.valid-session",
    body: { messages: [{ role: "user", content: "سلام" }] }
  }), ENV);
  assert.equal(response.status, 401);
});

test("guest config stays disabled until secrets and both rate limiters are installed", async () => {
  const incomplete = [
    { ...ENV, TURNSTILE_SECRET: "" },
    { ...ENV, IAI_SESSION_SIGNING_SECRET: "" },
    { ...ENV, SESSION_LIMITER: undefined },
    { ...ENV, GENERATION_LIMITER: undefined },
  ];
  for (const configuration of incomplete) {
    const response = await worker.fetch(request("/api/config"), configuration);
    assert.equal(response.status, 200);
    assert.equal((await payload(response)).guest_enabled, false);
  }
});
