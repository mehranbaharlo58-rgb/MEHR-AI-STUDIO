const JSON_HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};
const MAX_BODY_BYTES = 16 * 1024;
const ID_RE = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/;
const NAME_RE = /^[a-zA-Z0-9@][a-zA-Z0-9._:/@+-]{0,127}$/;

function reply(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: JSON_HEADERS });
}
function safeInt(value, fallback) {
  const n = Number(value);
  return Number.isSafeInteger(n) && n > 0 ? n : fallback;
}
function authorized(request, env) {
  const supplied = request.headers.get("Authorization") || "";
  const expected = typeof env.GATEWAY_TOKEN === "string" ? env.GATEWAY_TOKEN : "";
  if (expected.length < 32 || !supplied.startsWith("Bearer ")) return false;
  const actual = supplied.slice(7);
  let diff = actual.length ^ expected.length;
  for (let i = 0; i < Math.max(actual.length, expected.length); i += 1) {
    diff |= (actual.charCodeAt(i) || 0) ^ (expected.charCodeAt(i) || 0);
  }
  return diff === 0;
}
async function readJson(request) {
  const declared = Number(request.headers.get("Content-Length") || 0);
  if (declared > MAX_BODY_BYTES) return null;
  const reader = request.body?.getReader();
  if (!reader) return {};
  const chunks = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    total += value.byteLength;
    if (total > MAX_BODY_BYTES) { await reader.cancel(); return null; }
    chunks.push(value);
  }
  const bytes = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) { bytes.set(chunk, offset); offset += chunk.byteLength; }
  try { return JSON.parse(new TextDecoder().decode(bytes)); } catch { return undefined; }
}
async function reserveJob(db, tenantId, body, env) {
  const amount = body.quote_usd_micros;
  const maxRequest = safeInt(env.MAX_REQUEST_USD_MICROS, 1000000);
  if (!Number.isSafeInteger(amount) || amount <= 0 || amount > maxRequest) {
    return reply({ ok: false, error: "quote_out_of_bounds" }, 422);
  }
  const now = new Date().toISOString();
  const day = now.slice(0, 10);
  const month = now.slice(0, 7);
  const limits = {
    tenantDay: safeInt(env.TENANT_DAILY_USD_MICROS, 5000000),
    tenantMonth: safeInt(env.TENANT_MONTHLY_USD_MICROS, 50000000),
    globalDay: safeInt(env.GLOBAL_DAILY_USD_MICROS, 20000000),
    globalMonth: safeInt(env.GLOBAL_MONTHLY_USD_MICROS, 200000000),
  };
  const reservationId = crypto.randomUUID();
  const insertReservation = db.prepare(`
    INSERT INTO spend_reservations
      (reservation_id, job_id, tenant_id, amount_usd_micros, state)
    SELECT ?, ?, ?, ?, 'reserved'
    WHERE EXISTS (SELECT 1 FROM tenants WHERE tenant_id = ? AND status = 'active')
      AND ? <= ?
      AND COALESCE((SELECT SUM(amount_usd_micros) FROM spend_reservations
        WHERE tenant_id = ? AND state IN ('reserved','unknown','settled')
        AND substr(created_at,1,10)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(amount_usd_micros) FROM spend_reservations
        WHERE tenant_id = ? AND state IN ('reserved','unknown','settled')
        AND substr(created_at,1,7)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(amount_usd_micros) FROM spend_reservations
        WHERE state IN ('reserved','unknown','settled')
        AND substr(created_at,1,10)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(amount_usd_micros) FROM spend_reservations
        WHERE state IN ('reserved','unknown','settled')
        AND substr(created_at,1,7)=?),0) + ? <= ?
  `).bind(
    reservationId, body.job_id, tenantId, amount, tenantId,
    amount, maxRequest,
    tenantId, day, amount, limits.tenantDay,
    tenantId, month, amount, limits.tenantMonth,
    day, amount, limits.globalDay,
    month, amount, limits.globalMonth,
  );
  const insertJob = db.prepare(`
    INSERT INTO jobs (job_id, tenant_id, idempotency_key, request_hash, tool, provider, model, status)
    SELECT ?, ?, ?, ?, ?, ?, ?, 'prepared'
    WHERE EXISTS (SELECT 1 FROM spend_reservations WHERE reservation_id = ? AND tenant_id = ?)
  `).bind(
    body.job_id, tenantId, body.idempotency_key, body.request_hash,
    body.tool, body.provider, body.model, reservationId, tenantId,
  );
  try {
    const results = await db.batch([insertReservation, insertJob]);
    if ((results[0]?.meta?.changes || 0) !== 1) {
      return reply({ ok: false, error: "spend_limit_or_tenant_gate" }, 429);
    }
    if ((results[1]?.meta?.changes || 0) !== 1) {
      return reply({ ok: false, error: "job_not_created" }, 409);
    }
    return reply({ ok: true, job_id: body.job_id, reservation_id: reservationId, state: "prepared" }, 201);
  } catch {
    const existing = await db.prepare(
      "SELECT job_id, request_hash, status FROM jobs WHERE tenant_id = ? AND idempotency_key = ?"
    ).bind(tenantId, body.idempotency_key).first();
    if (existing) {
      if (existing.request_hash !== body.request_hash) {
        return reply({ ok: false, error: "idempotency_conflict" }, 409);
      }
      return reply({ ok: true, job_id: existing.job_id, state: existing.status, reused: true }, 200);
    }
    return reply({ ok: false, error: "reservation_transaction_failed" }, 409);
  }
}
export default {
  async fetch(request, env) {
    if (request.method !== "POST" && request.method !== "GET") {
      return reply({ ok: false, error: "method_not_allowed" }, 405);
    }
    if (!authorized(request, env)) return reply({ ok: false, error: "unauthorized" }, 401);
    if (!env.DB) return reply({ ok: false, error: "d1_binding_missing" }, 503);
    const url = new URL(request.url);
    if (url.pathname === "/internal/health" && request.method === "GET") {
      return reply({ ok: true, service: "mehr-d1-staging-gateway", schema: 1 });
    }
    if (url.pathname !== "/internal/v1/jobs/reserve" || request.method !== "POST") {
      return reply({ ok: false, error: "not_found" }, 404);
    }
    const tenantId = request.headers.get("X-Mehr-Tenant") || "";
    if (!ID_RE.test(tenantId)) return reply({ ok: false, error: "invalid_tenant" }, 400);
    const body = await readJson(request);
    if (body === null) return reply({ ok: false, error: "request_too_large" }, 413);
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return reply({ ok: false, error: "invalid_json" }, 400);
    }
    const required = ["job_id", "idempotency_key", "request_hash", "tool", "provider", "model"];
    if (required.some((key) => typeof body[key] !== "string" || !(["provider", "model", "tool"].includes(key) ? NAME_RE : ID_RE).test(body[key]))) {
      return reply({ ok: false, error: "invalid_job_fields" }, 422);
    }
    return reserveJob(env.DB, tenantId, body, env);
  },
};
