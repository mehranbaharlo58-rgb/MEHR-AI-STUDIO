import test from "node:test";
import assert from "node:assert/strict";
import { createIaiChatClient, createIaiGuestChatClient } from "../iai-chat-client.js";

const endpoint = "https://iai.example.workers.dev";
const token = "x".repeat(40);
const response = (payload, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: async () => payload
});

test("health uses bearer authorization and rejects credential persistence", async () => {
  let request;
  const client = createIaiChatClient({
    endpoint, token,
    fetchImpl: async (url, init) => {
      request = { url, init };
      return response({ ok: true, provider_configured: true, model: "test-model" });
    }
  });
  assert.deepEqual(await client.health(), { model: "test-model" });
  assert.equal(request.url, endpoint + "/api/health");
  assert.equal(request.init.headers.Authorization, "Bearer " + token);
  assert.equal(request.init.credentials, "omit");
  assert.equal(request.init.cache, "no-store");
});

test("send posts only bounded user and assistant messages", async () => {
  let body;
  const client = createIaiChatClient({
    endpoint, token,
    fetchImpl: async (_url, init) => {
      body = JSON.parse(init.body);
      return response({ ok: true, generated: { text: "پاسخ معتبر", model: "test-model" } });
    }
  });
  const result = await client.send([
    { role: "user", content: "سلام" }
  ]);
  assert.deepEqual(result, { text: "پاسخ معتبر", model: "test-model" });
  assert.deepEqual(body, { messages: [{ role: "user", content: "سلام" }] });
});

test("rejects non-HTTPS endpoints, short secrets, malformed messages and excessive history", async () => {
  assert.throws(() => createIaiChatClient({ endpoint: "http://remote.example", token }), /HTTPS/);
  assert.throws(() => createIaiChatClient({ endpoint, token: "short" }), /۳۲/);
  const client = createIaiChatClient({ endpoint, token, fetchImpl: async () => response({ ok: true }) });
  await assert.rejects(client.send([{ role: "system", content: "not allowed" }]), /ساختار پیام/);
  await assert.rejects(client.send(Array.from({ length: 21 }, () => ({ role: "user", content: "x" }))), /تعداد پیام/);
  await assert.rejects(client.send([{ role: "assistant", content: "wrong final role" }]), /حجم یا ترتیب/);
});

test("maps server failures to safe messages without exposing response bodies", async () => {
  const client = createIaiChatClient({
    endpoint, token,
    fetchImpl: async () => response({ ok: false, error: "unauthorized", private: "secret detail" }, 401)
  });
  await assert.rejects(client.health(), error => {
    assert.match(error.message, /نشست یا کلید دسترسی معتبر نیست/);
    assert.equal(error.message.includes("secret detail"), false);
    assert.equal(error.message.includes(token), false);
    return true;
  });
});

test("network errors do not expose request credentials", async () => {
  const client = createIaiChatClient({
    endpoint, token,
    fetchImpl: async () => { throw new Error("network leaked " + token); }
  });
  await assert.rejects(client.health(), error => {
    assert.match(error.message, /ارتباط امن/);
    assert.equal(error.message.includes(token), false);
    return true;
  });
});

test("IAI UI targets the verified deployed Cloudflare Worker hostname", async () => {
  const { readFileSync } = await import("node:fs");
  const page = readFileSync(new URL("../index.html", import.meta.url), "utf8");
  assert.ok(page.includes('const MODEL_API_ENDPOINT = "https://mehr-ai-studio.mehran-baharlo58.workers.dev";'));
  assert.ok(!page.includes("https://mehr-ai-studio.mehranbaharlo58.workers.dev"));
});


test("guest client exchanges one-time challenge for a memory-only session and sends it as bearer", async () => {
  const requests = [];
  const client = await createIaiGuestChatClient({
    endpoint, turnstileToken: "one-time-challenge",
    fetchImpl: async (url, init) => {
      requests.push({ url, init });
      if (url.endsWith("/api/session")) return response({ ok: true, token: "signed-guest-session", expires_in: 900 });
      return response({ ok: true, generated: { text: "پاسخ مهمان", model: "test-model" } });
    }
  });
  assert.equal(requests[0].url, endpoint + "/api/session");
  assert.equal(JSON.parse(requests[0].init.body).turnstileToken, "one-time-challenge");
  assert.equal(requests[0].init.headers.Authorization, undefined);
  const result = await client.send([{ role: "user", content: "سلام" }]);
  assert.deepEqual(result, { text: "پاسخ مهمان", model: "test-model" });
  assert.equal(requests[1].init.headers.Authorization, "Bearer signed-guest-session");
  assert.equal(requests[1].init.credentials, "omit");
  client.clear();
  await assert.rejects(client.send([{ role: "user", content: "بعدی" }]), /منقضی شده/);
});

test("guest client rejects missing challenge and never falls back to owner credentials", async () => {
  await assert.rejects(createIaiGuestChatClient({ endpoint, turnstileToken: "" }), /اعتبارسنجی امنیتی/);
});
