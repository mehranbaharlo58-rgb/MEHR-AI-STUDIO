export const DEFAULT_LIMITS = { requestsPerMinute: 12, dailyRequests: 100, dailyChars: 100000 };

export async function sha256Hex(value) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return [...new Uint8Array(digest)].map(x => x.toString(16).padStart(2, "0")).join("");
}

export function bearerToken(request) {
  const header = request.headers.get("Authorization") || "";
  return header.startsWith("Bearer ") ? header.slice(7) : "";
}

export async function authenticateCustomer(request, env) {
  const token = bearerToken(request);
  if (!token.startsWith("mehr_") || token.length !== 69 || !env.DB) return null;
  const tokenHash = await sha256Hex(token);
  const row = await env.DB.prepare(
    "SELECT c.tenant_id AS tenantId, c.role AS role, c.status AS credentialStatus, t.status AS tenantStatus, t.daily_request_quota AS dailyRequestQuota, t.daily_char_quota AS dailyCharQuota, t.requests_per_minute AS requestsPerMinute FROM customer_credentials c JOIN tenants t ON t.tenant_id = c.tenant_id WHERE c.token_hash = ? LIMIT 1"
  ).bind(tokenHash).first();
  if (!row || row.role !== "customer" || row.credentialStatus !== "active" || row.tenantStatus !== "active") return null;
  return {
    role: "customer",
    tenantId: row.tenantId,
    limits: {
      requestsPerMinute: Math.max(1, Number(row.requestsPerMinute) || DEFAULT_LIMITS.requestsPerMinute),
      dailyRequests: Math.max(1, Number(row.dailyRequestQuota) || DEFAULT_LIMITS.dailyRequests),
      dailyChars: Math.max(1000, Number(row.dailyCharQuota) || DEFAULT_LIMITS.dailyChars),
    },
  };
}

export function createCustomerKey() {
  const bytes = crypto.getRandomValues(new Uint8Array(32));
  return "mehr_" + [...bytes].map(x => x.toString(16).padStart(2, "0")).join("");
}

export async function reserveUsage(env, principal, requestId, chars) {
  if (!env.TENANT_LIMITER) throw new Error("tenant_limiter_binding_missing");
  const stub = env.TENANT_LIMITER.get(env.TENANT_LIMITER.idFromName(principal.tenantId));
  const response = await stub.fetch("https://tenant-limiter/consume", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ requestId, chars, limits: principal.limits }),
  });
  return response.json();
}

export async function finalizeUsage(env, principal, requestId, outcome) {
  if (!principal || principal.role !== "customer" || !env.TENANT_LIMITER) return;
  const stub = env.TENANT_LIMITER.get(env.TENANT_LIMITER.idFromName(principal.tenantId));
  await stub.fetch("https://tenant-limiter/finalize", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ requestId, outcome }),
  });
}

export class TenantRateLimiter {
  constructor(ctx) { this.ctx = ctx; }
  async fetch(request) {
    const path = new URL(request.url).pathname;
    if (request.method !== "POST" || !["/consume", "/finalize"].includes(path)) return new Response("Not found", { status: 404 });
    const body = await request.json();
    if (path === "/finalize") {
      const key = "ledger:" + String(body.requestId || "");
      const entry = await this.ctx.storage.get(key);
      if (entry) await this.ctx.storage.put(key, { ...entry, outcome: String(body.outcome || "unknown").slice(0, 40), completedAt: Date.now() });
      return Response.json({ ok: true });
    }
    const requestId = String(body.requestId || "");
    const chars = Number(body.chars);
    if (!/^[0-9a-f-]{36}$/i.test(requestId) || !Number.isSafeInteger(chars) || chars < 0 || chars > 16000) {
      return Response.json({ ok: false, error: "invalid_input" }, { status: 400 });
    }
    const limits = body.limits || {};
    const now = Date.now();
    const minute = Math.floor(now / 60000);
    const day = new Date(now).toISOString().slice(0, 10);
    const result = await this.ctx.storage.transaction(async tx => {
      const state = await tx.get("usage_state") || { minute, minuteRequests: 0, day, dayRequests: 0, dayChars: 0 };
      if (state.minute !== minute) { state.minute = minute; state.minuteRequests = 0; }
      if (state.day !== day) { state.day = day; state.dayRequests = 0; state.dayChars = 0; }
      const maxMinute = Math.min(120, Math.max(1, Number(limits.requestsPerMinute) || 12));
      const maxRequests = Math.min(100000, Math.max(1, Number(limits.dailyRequests) || 100));
      const maxChars = Math.min(10000000, Math.max(1000, Number(limits.dailyChars) || 100000));
      if (state.minuteRequests >= maxMinute) return { ok: false, error: "rate_limit_exceeded", retryAfter: 60 - Math.floor((now % 60000) / 1000) };
      if (state.dayRequests >= maxRequests || state.dayChars + chars > maxChars) return { ok: false, error: "quota_exceeded" };
      state.minuteRequests += 1;
      state.dayRequests += 1;
      state.dayChars += chars;
      await tx.put("usage_state", state);
      await tx.put("ledger:" + requestId, { requestId, day, chars, estimatedTokens: Math.ceil(chars / 4), estimatedCostMicrousd: Math.ceil(chars * 2), costEstimateBasis: "USD 0.002 per 1,000 characters; provisional proxy only", outcome: "reserved", createdAt: now });
      return { ok: true, remainingRequests: maxRequests - state.dayRequests, remainingChars: maxChars - state.dayChars };
    });
    if (result.ok) await this.ctx.storage.setAlarm(now + 86400000);
    return Response.json(result, { status: result.ok ? 200 : 429 });
  }
  async alarm() {
    const cutoff = Date.now() - 2592000000;
    const records = await this.ctx.storage.list({ prefix: "ledger:" });
    const expired = [];
    for (const [key, value] of records) if (Number(value.createdAt) < cutoff) expired.push(key);
    if (expired.length) await this.ctx.storage.delete(expired);
    await this.ctx.storage.setAlarm(Date.now() + 86400000);
  }
}
