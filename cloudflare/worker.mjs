import { authenticateCustomer, createCustomerKey, sha256Hex, reserveUsage, finalizeUsage, DEFAULT_LIMITS } from "./customer-auth.mjs";
export { TenantRateLimiter } from "./customer-auth.mjs";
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
const LIVE_PROBE_PROMPT = "Reply with the single word OK. This is a synthetic service health probe.";

function requestContext(request) {
  const supplied = request.headers.get("X-Correlation-ID") || "";
  const correlationId = /^[A-Za-z0-9._:-]{1,128}$/.test(supplied) ? supplied : null;
  return { requestId: crypto.randomUUID(), correlationId };
}

function json(data, status, cors = {}, context = {}) {
  const body = { ...data };
  if (context.requestId) body.requestId = context.requestId;
  if (context.correlationId) body.correlationId = context.correlationId;
  const headers = { ...JSON_HEADERS, ...cors };
  if (context.requestId) headers["x-request-id"] = context.requestId;
  if (context.correlationId) headers["x-correlation-id"] = context.correlationId;
  return new Response(JSON.stringify(body), { status, headers });
}

function logEvent({ context, stage, errorCode = null, status, startedAt, model }) {
  // Never log prompts, completions, headers, tokens, or provider exception text.
  console.log(JSON.stringify({
    event: "mehr_worker_request",
    requestId: context.requestId,
    correlationId: context.correlationId,
    stage,
    errorCode,
    status,
    durationMs: Math.max(0, Date.now() - startedAt),
    model: model || null,
    tenantId: context.tenantId || null,
  }));
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin || origin !== env.ALLOWED_ORIGIN) return null;
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-methods": "GET, POST, OPTIONS",
    "access-control-allow-headers": "Authorization, Content-Type, X-Correlation-ID",
    "access-control-expose-headers": "X-Request-ID, X-Correlation-ID",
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
  if (Array.isArray(body?.messages)) messages = body.messages;
  else if (typeof body?.prompt === "string") messages = [{ role: "user", content: body.prompt }];
  else return null;

  if (messages.length === 0 || messages.length > MAX_CONVERSATION_MESSAGES) return null;
  let totalChars = 0;
  const normalized = [];
  for (const message of messages) {
    if (!message || (message.role !== "user" && message.role !== "assistant") ||
      typeof message.content !== "string") return null;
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
  if (typeof result?.response === "string" && result.response.trim()) return result.response.trim();
  return null;
}

function classifyProviderError(error) {
  const message = typeof error?.message === "string" ? error.message.toLowerCase() : "";
  if (/timeout|timed out|deadline exceeded|aborterror/.test(message)) {
    return { errorCode: "ai_timeout", status: 504, diagnosticCode: "provider_timeout" };
  }
  if (/quota|billing|rate.?limit|too many requests|insufficient.*credit|neuron/.test(message)) {
    return { errorCode: "ai_quota_or_billing_limit", status: 429, diagnosticCode: "provider_capacity_or_billing" };
  }
  if (/invalid.*model|model.*(not found|unknown|invalid)|does not exist/.test(message)) {
    return { errorCode: "invalid_model", status: 500, diagnosticCode: "model_configuration" };
  }
  return { errorCode: "provider_unavailable", status: 502, diagnosticCode: "provider_failure" };
}

export default {
  async fetch(request, env) {
    const startedAt = Date.now();
    const context = requestContext(request);
    let stage = "cors";
    let model = null;
    let response;

    const finish = (data, status, cors = {}, errorCode = null) => {
      response = json(data, status, cors, context);
      logEvent({ context, stage, errorCode, status, startedAt, model });
      return response;
    };

    try {
    const cors = corsHeaders(request, env);
    if (!cors) {
      stage = "origin_check";
      return finish({ ok: false, error: "forbidden" }, 403, {}, "forbidden");
    }

    const url = new URL(request.url);
    if (request.method === "OPTIONS") {
      const headers = { ...cors, "x-request-id": context.requestId };
      if (context.correlationId) headers["x-correlation-id"] = context.correlationId;
      return new Response(null, { status: 204, headers });
    }

    if ((url.pathname === "/api/readiness" || url.pathname === "/api/health") && request.method === "GET") {
      stage = "readiness_auth";
      const readinessPrincipal = authorized(request, env) ? { role: "owner" } : await authenticateCustomer(request, env);
      if (!readinessPrincipal) return finish({ ok: false, error: "unauthorized" }, 401, cors, "unauthorized");
      if (readinessPrincipal.role === "customer") context.tenantId = readinessPrincipal.tenantId;
      stage = "readiness";
      const available = Boolean(env.AI && typeof env.AI.run === "function");
      return finish({
        ok: available,
        service: "MEHR AI STUDIO API",
        readiness: available ? "ready" : "not_ready",
        ai_binding_available: available,
        live_inference_tested: false,
        model: env.AI_MODEL || DEFAULT_MODEL,
        auth: readinessPrincipal.role,
      }, available ? 200 : 503, cors, available ? null : "provider_unavailable");
    }

    if (url.pathname === "/api/admin/customers" && request.method === "POST") {
      stage = "admin_customer_provision";
      if (!authorized(request, env)) return finish({ ok: false, error: "unauthorized" }, 401, cors, "unauthorized");
      if (!env.DB) return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "customer_database_binding_missing" }, 503, cors, "provider_unavailable");
      let input;
      try { input = await request.json(); } catch { return finish({ ok: false, error: "invalid_input" }, 400, cors, "invalid_input"); }
      const label = typeof input?.label === "string" ? input.label.trim().slice(0, 80) : "";
      if (!label) return finish({ ok: false, error: "invalid_input" }, 422, cors, "invalid_input");
      const tenantId = crypto.randomUUID();
      const customerKey = createCustomerKey();
      const tokenHash = await sha256Hex(customerKey);
      await env.DB.batch([
        env.DB.prepare("INSERT INTO tenants (tenant_id, label, status, daily_request_quota, daily_char_quota, requests_per_minute, created_at) VALUES (?, ?, 'active', ?, ?, ?, CURRENT_TIMESTAMP)").bind(tenantId, label, DEFAULT_LIMITS.dailyRequests, DEFAULT_LIMITS.dailyChars, DEFAULT_LIMITS.requestsPerMinute),
        env.DB.prepare("INSERT INTO customer_credentials (credential_id, tenant_id, token_hash, role, status, created_at) VALUES (?, ?, ?, 'customer', 'active', CURRENT_TIMESTAMP)").bind(crypto.randomUUID(), tenantId, tokenHash),
      ]);
      return finish({ ok: true, tenant: { tenantId, label }, customerKey, warning: "This key is shown once; only its SHA-256 hash is retained." }, 201, cors);
    }

    if (url.pathname === "/api/live_probe" && request.method === "POST") {
      stage = "live_probe_auth";
      if (!authorized(request, env)) {
        return finish({ ok: false, error: "unauthorized" }, 401, cors, "unauthorized");
      }
      if (env.LIVE_PROBE_ENABLED !== "true" ||
        typeof env.LIVE_PROBE_TOKEN !== "string" ||
        env.LIVE_PROBE_TOKEN.length < 32 ||
        !equalSecret(request.headers.get("X-Probe-Token") || "", env.LIVE_PROBE_TOKEN)) {
        stage = "live_probe_gate";
        return finish({ ok: false, error: "forbidden" }, 403, cors, "forbidden");
      }
      if (!env.AI || typeof env.AI.run !== "function") {
        stage = "live_probe_readiness";
        return finish({ ok: false, error: "provider_unavailable" }, 503, cors, "provider_unavailable");
      }
      stage = "live_probe_inference";
      model = env.AI_MODEL || DEFAULT_MODEL;
      try {
        let timeoutHandle;
        let result;
        try {
          result = await Promise.race([
            env.AI.run(model, {
              messages: [{ role: "user", content: LIVE_PROBE_PROMPT }],
              max_completion_tokens: 8,
              temperature: 0,
              stream: false,
            }),
            new Promise((_, reject) => {
              timeoutHandle = setTimeout(() => reject(new Error("probe timeout")), 12_000);
            }),
          ]);
        } finally {
          clearTimeout(timeoutHandle);
        }
        if (!extractText(result)) {
          return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "invalid_probe_response" }, 502, cors, "provider_unavailable");
        }
        return finish({ ok: true, probe: "passed", live_inference_tested: true, model }, 200, cors);
      } catch (error) {
        const classified = classifyProviderError(error);
        return finish({ ok: false, error: classified.errorCode, diagnosticCode: classified.diagnosticCode }, classified.status, cors, classified.errorCode);
      }
    }

    if (url.pathname !== "/api/generate" || request.method !== "POST") {
      stage = "routing";
      return finish({ ok: false, error: "invalid_input" }, 404, cors, "invalid_input");
    }

    stage = "generate_auth";
    let principal = null;
    if (authorized(request, env)) principal = { role: "owner", tenantId: null };
    else principal = await authenticateCustomer(request, env);
    if (!principal) return finish({ ok: false, error: "unauthorized" }, 401, cors, "unauthorized");
    if (principal.role === "customer") context.tenantId = principal.tenantId;

    stage = "read_body";
    let raw;
    try {
      raw = await readLimitedText(request, MAX_BODY_BYTES);
    } catch {
      return finish({ ok: false, error: "invalid_input", diagnosticCode: "body_read_failed" }, 400, cors, "invalid_input");
    }
    if (raw === null) {
      return finish({ ok: false, error: "invalid_input", diagnosticCode: "body_too_large" }, 413, cors, "invalid_input");
    }

    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return finish({ ok: false, error: "invalid_input", diagnosticCode: "malformed_json" }, 400, cors, "invalid_input");
    }

    stage = "validate_input";
    const messages = normalizeMessages(body);
    if (!messages) {
      return finish({ ok: false, error: "invalid_input", diagnosticCode: "invalid_messages" }, 422, cors, "invalid_input");
    }

    stage = "model_readiness";
    if (!env.AI || typeof env.AI.run !== "function") {
      return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "ai_binding_missing" }, 503, cors, "provider_unavailable");
    }

    model = env.AI_MODEL || DEFAULT_MODEL;
    if (typeof model !== "string" || !/^@cf\/[a-zA-Z0-9._-]+\/[a-zA-Z0-9._-]+$/.test(model)) {
      return finish({ ok: false, error: "invalid_model", diagnosticCode: "model_configuration" }, 500, cors, "invalid_model");
    }

    stage = "tenant_usage_reservation";
    if (principal.role === "customer") {
      if (!env.TENANT_LIMITER) return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "tenant_limiter_binding_missing" }, 503, cors, "provider_unavailable");
      let usage;
      try { usage = await reserveUsage(env, principal, context.requestId, messages.reduce((sum, item) => sum + item.content.length, 0)); }
      catch { return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "tenant_usage_store_unavailable" }, 503, cors, "provider_unavailable"); }
      if (!usage.ok) {
        const status = 429;
        const headers = usage.retryAfter ? { "retry-after": String(usage.retryAfter) } : {};
        response = json({ ok: false, error: usage.error }, status, { ...cors, ...headers }, context);
        logEvent({ context, stage, errorCode: usage.error, status, startedAt, model });
        return response;
      }
    }

    stage = "model_inference";
    try {
      const result = await env.AI.run(model, {
        messages: [
          {
            role: "system",
            content: "You are MEHR AI STUDIO, a construction-office assistant. Reply in the user's language. For construction reports and project-document analysis: preserve source facts exactly; never invent names, dates, quantities, measurements, approvals, contractual clauses, standards, or site events; distinguish extracted facts from interpretation and recommendations; explicitly list missing information and ambiguities; do not claim to have inspected files or drawings that were not provided as text; do not certify engineering or legal compliance; label every deliverable as a draft requiring review by the responsible professional. Be concise, structured, and transparent about uncertainty.",
          },
          ...messages,
        ],
        max_completion_tokens: MAX_COMPLETION_TOKENS,
        temperature: 0.35,
        stream: false,
      });
      const text = extractText(result);
      if (!text) {
        await finalizeUsage(env, principal, context.requestId, "provider_invalid_response");
        return finish({ ok: false, error: "provider_unavailable", diagnosticCode: "invalid_provider_response" }, 502, cors, "provider_unavailable");
      }
      await finalizeUsage(env, principal, context.requestId, "success");
      return finish({
        ok: true,
        generated: { text, model },
        usage: result?.usage || null,
      }, 200, cors);
    } catch (error) {
      await finalizeUsage(env, principal, context.requestId, "provider_error");
      const classified = classifyProviderError(error);
      return finish({
        ok: false,
        error: classified.errorCode,
        diagnosticCode: classified.diagnosticCode,
      }, classified.status, cors, classified.errorCode);
    }
    } catch {
      stage = "internal";
      return finish({ ok: false, error: "internal_error", diagnosticCode: "unexpected_internal_failure" }, 500, corsHeaders(request, env) || {}, "internal_error");
    }
  },
};
