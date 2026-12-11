const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};
const MAX_BODY_BYTES = 64 * 1024;
const MAX_PROMPT_CHARS = 12_000;
const MAX_CONVERSATION_MESSAGES = 20;
const MAX_CONVERSATION_CHARS = 16_000;
const MAX_COMPLETION_TOKENS = 600;
const DEFAULT_MODEL = "@cf/zai-org/glm-4.7-flash";
const GUEST_SESSION_TTL_SECONDS = 900;
const TURNSTILE_ACTION = "iai_guest_session";
function b64url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
}
function fromB64url(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]+$/.test(value)) return null;
  try {
    const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat((4 - value.length % 4) % 4);
    return Uint8Array.from(atob(padded), c => c.charCodeAt(0));
  } catch { return null; }
}
async function signingKey(secret) {
  return crypto.subtle.importKey("raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}
async function issueSession(secret) {
  const now = Math.floor(Date.now() / 1000);
  const payload = b64url(new TextEncoder().encode(JSON.stringify({
    iss: "iai-worker", aud: "iai-generate", iat: now, exp: now + GUEST_SESSION_TTL_SECONDS, jti: crypto.randomUUID()
  })));
  const sig = new Uint8Array(await crypto.subtle.sign("HMAC", await signingKey(secret), new TextEncoder().encode(payload)));
  return payload + "." + b64url(sig);
}
async function validSession(token, secret) {
  if (!secret || secret.length < 32 || typeof token !== "string" || token.length > 2048) return false;
  const parts = token.split(".");
  if (parts.length !== 2) return false;
  const sig = fromB64url(parts[1]), bytes = fromB64url(parts[0]);
  if (!sig || !bytes) return false;
  let p;
  try { p = JSON.parse(new TextDecoder().decode(bytes)); } catch { return false; }
  const now = Math.floor(Date.now() / 1000);
  if (p?.iss !== "iai-worker" || p?.aud !== "iai-generate" || !Number.isInteger(p.iat) ||
      !Number.isInteger(p.exp) || p.exp <= now || p.iat > now + 30 ||
      p.exp - p.iat !== GUEST_SESSION_TTL_SECONDS || typeof p.jti !== "string") return false;
  try { return await crypto.subtle.verify("HMAC", await signingKey(secret), sig, new TextEncoder().encode(parts[0])); }
  catch { return false; }
}
async function limited(binding, key) {
  if (!binding || typeof binding.limit !== "function" || !key) return false;
  try {
    const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(String(key)));
    const rateKey = b64url(new Uint8Array(digest));
    return (await binding.limit({ key: rateKey }))?.success === true;
  } catch { return false; }
}
async function verifyChallenge(token, request, env) {
  if (typeof token !== "string" || !token || token.length > 2048 ||
      !env.TURNSTILE_SECRET || !env.TURNSTILE_HOSTNAMES) return false;
  const origin = request.headers.get("Origin");
  let pageHostname;
  try { pageHostname = new URL(origin).hostname; } catch { return false; }
  const hosts = env.TURNSTILE_HOSTNAMES.split(",").map(x => x.trim()).filter(Boolean);
  if (!hosts.includes(pageHostname)) return false;
  try {
    const response = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", {
      method: "POST", headers: { "content-type": "application/x-www-form-urlencoded" },
      body: new URLSearchParams({ secret: env.TURNSTILE_SECRET, response: token, remoteip: request.headers.get("CF-Connecting-IP") || "" })
    });
    if (!response.ok) return false;
    const result = await response.json();
    return result?.success === true && result?.action === TURNSTILE_ACTION && result?.hostname === pageHostname;
  } catch { return false; }
}
function bearer(request) {
  const h = request.headers.get("Authorization") || "";
  return h.startsWith("Bearer ") ? h.slice(7) : "";
}


function json(data, status, cors = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: { ...JSON_HEADERS, ...cors },
  });
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin || origin !== env.ALLOWED_ORIGIN) return null;
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "Authorization, Content-Type",
    "access-control-max-age": "86400",
    "vary": "Origin",
  };
}

function equalSecret(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  let diff = a.length ^ b.length;
  const length = Math.max(a.length, b.length);
  for (let i = 0; i < length; i += 1) {
    diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  }
  return diff === 0;
}

function authorized(request, env) {
  const configured = env.MEHR_API_TOKEN;
  const header = request.headers.get("Authorization") || "";
  const supplied = header.startsWith("Bearer ") ? header.slice(7) : "";
  return typeof configured === "string" &&
    configured.length >= 32 &&
    equalSecret(supplied, configured);
}

async function readLimitedText(request, limit) {
  const declaredLength = Number(request.headers.get("Content-Length") || 0);
  if (declaredLength > limit) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > limit) {
      await reader.cancel();
      return null;
    }
    chunks.push(value);
  }
  const merged = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    merged.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return new TextDecoder().decode(merged);
}

function normalizeMessages(body) {
  let messages;
  if (Array.isArray(body?.messages)) {
    messages = body.messages;
  } else if (typeof body?.prompt === "string") {
    messages = [{ role: "user", content: body.prompt }];
  } else {
    return null;
  }

  if (messages.length === 0 || messages.length > MAX_CONVERSATION_MESSAGES) return null;

  let totalChars = 0;
  const normalized = [];
  for (const message of messages) {
    if (
      !message ||
      (message.role !== "user" && message.role !== "assistant") ||
      typeof message.content !== "string"
    ) return null;

    const content = message.content.trim();
    if (!content || content.length > MAX_PROMPT_CHARS) return null;
    totalChars += content.length;
    if (totalChars > MAX_CONVERSATION_CHARS) return null;
    normalized.push({ role: message.role, content });
  }

  if (normalized[normalized.length - 1].role !== "user") return null;
  return normalized;
}

function extractText(result) {
  const content = result?.choices?.[0]?.message?.content;
  if (typeof content === "string" && content.trim()) return content.trim();
  if (typeof result?.response === "string" && result.response.trim()) {
    return result.response.trim();
  }
  return null;
}

export default {
  async fetch(request, env) {
    const cors = corsHeaders(request, env);
    if (!cors) return json({ ok: false, error: "origin_not_allowed" }, 403);

    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }

    if (url.pathname === "/api/health" && request.method === "GET") {
      if (!authorized(request, env)) {
        return json({ ok: false, error: "unauthorized" }, 401, cors);
      }
      return json({
        ok: true,
        service: "MEHR AI STUDIO API",
        provider_configured: Boolean(env.AI && (env.AI_MODEL || DEFAULT_MODEL)),
        model: env.AI_MODEL || DEFAULT_MODEL,
        auth: "owner-token",
      }, 200, cors);
    }

    if (url.pathname === "/api/config" && request.method === "GET") {
      let pageHostname;
      try { pageHostname = new URL(request.headers.get("Origin")).hostname; } catch { pageHostname = ""; }
      const hosts = (env.TURNSTILE_HOSTNAMES || "").split(",").map(value => value.trim()).filter(Boolean);
      const guestReady = Boolean(
        env.TURNSTILE_SITEKEY &&
        env.TURNSTILE_SECRET &&
        env.IAI_SESSION_SIGNING_SECRET &&
        env.IAI_SESSION_SIGNING_SECRET.length >= 32 &&
        env.SESSION_LIMITER &&
        env.GENERATION_LIMITER &&
        hosts.includes(pageHostname)
      );
      if (!guestReady) {
        return json({ ok: true, guest_enabled: false }, 200, cors);
      }
      return json({ ok: true, guest_enabled: true, turnstile_sitekey: env.TURNSTILE_SITEKEY, turnstile_action: TURNSTILE_ACTION }, 200, cors);
    }

    if (url.pathname === "/api/session" && request.method === "POST") {
      if (!env.IAI_SESSION_SIGNING_SECRET || env.IAI_SESSION_SIGNING_SECRET.length < 32 ||
          !env.TURNSTILE_SECRET || !env.TURNSTILE_HOSTNAMES || !env.SESSION_LIMITER || !env.GENERATION_LIMITER) {
        return json({ ok: false, error: "guest_access_not_configured" }, 503, cors);
      }
      const ip = request.headers.get("CF-Connecting-IP") || "";
      if (!ip || !await limited(env.SESSION_LIMITER, "ip:" + ip)) return json({ ok: false, error: "session_rate_limited" }, 429, cors);
      let raw;
      try { raw = await readLimitedText(request, 4096); }
      catch { return json({ ok: false, error: "invalid_request" }, 400, cors); }
      if (raw === null) return json({ ok: false, error: "request_too_large" }, 413, cors);
      let body;
      try { body = JSON.parse(raw); } catch { return json({ ok: false, error: "invalid_json" }, 400, cors); }
      if (!await verifyChallenge(body?.turnstileToken, request, env)) return json({ ok: false, error: "challenge_failed" }, 403, cors);
      return json({ ok: true, token: await issueSession(env.IAI_SESSION_SIGNING_SECRET), expires_in: GUEST_SESSION_TTL_SECONDS }, 200, cors);
    }

    if (url.pathname !== "/api/generate" || request.method !== "POST") {
      return json({ ok: false, error: "not_found" }, 404, cors);
    }

    const owner = authorized(request, env);
    const guest = !owner && await validSession(bearer(request), env.IAI_SESSION_SIGNING_SECRET);
    if (!owner && !guest) return json({ ok: false, error: "unauthorized" }, 401, cors);
    if (guest) {
      const ip = request.headers.get("CF-Connecting-IP") || "";
      const sessionKey = bearer(request).split(".")[0].slice(0, 80);
      if (!ip || !env.GENERATION_LIMITER || !await limited(env.GENERATION_LIMITER, "ip:" + ip) || !await limited(env.GENERATION_LIMITER, "session:" + sessionKey)) {
        return json({ ok: false, error: "generation_rate_limited" }, 429, cors);
      }
    }

    let raw;
    try {
      raw = await readLimitedText(request, MAX_BODY_BYTES);
    } catch {
      return json({ ok: false, error: "invalid_request" }, 400, cors);
    }
    if (raw === null) {
      return json({ ok: false, error: "request_too_large" }, 413, cors);
    }

    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return json({ ok: false, error: "invalid_json" }, 400, cors);
    }

    const messages = normalizeMessages(body);
    if (!messages) {
      return json({ ok: false, error: "invalid_messages" }, 422, cors);
    }

    if (!env.AI || typeof env.AI.run !== "function") {
      return json({ ok: false, error: "workers_ai_binding_missing" }, 503, cors);
    }

    const model = env.AI_MODEL || DEFAULT_MODEL;
    try {
      const result = await env.AI.run(model, {
        messages: [
          {
            role: "system",
            content: "You are MEHR AI STUDIO, a precise and helpful assistant. Reply in the user's language. Be transparent about uncertainty and never invent completed actions.",
          },
          ...messages,
        ],
        max_completion_tokens: MAX_COMPLETION_TOKENS,
        temperature: 0.35,
        stream: false,
      });
      const text = extractText(result);
      if (!text) {
        return json({ ok: false, error: "provider_response_invalid" }, 502, cors);
      }
      return json({
        ok: true,
        generated: { text, model },
        usage: result?.usage || null,
      }, 200, cors);
    } catch (error) {
      const message = typeof error?.message === "string" ? error.message : "";
      const isLimit = /limit|quota|billing|neuron/i.test(message);
      return json({
        ok: false,
        error: isLimit ? "ai_quota_or_billing_limit" : "provider_unavailable",
      }, isLimit ? 429 : 502, cors);
    }
  },
};
