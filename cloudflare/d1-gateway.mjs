import { handleD1V2 } from "./d1-v2-routes.mjs";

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
function tokenMatches(request, token) {
  const supplied = request.headers.get("Authorization") || "";
  const expected = typeof token === "string" ? token : "";
  if (expected.length < 32 || !supplied.startsWith("Bearer ")) return false;
  const actual = supplied.slice(7);
  let diff = actual.length ^ expected.length;
  for (let i = 0; i < Math.max(actual.length, expected.length); i += 1) {
    diff |= (actual.charCodeAt(i) || 0) ^ (expected.charCodeAt(i) || 0);
  }
  return diff === 0;
}
function authorized(request, env) {
  return tokenMatches(request, env.GATEWAY_TOKEN);
}
function ownerAuthorized(request, env) {
  return tokenMatches(request, env.OWNER_TOKEN);
}
async function readLimitedBody(request) {
  const declared = Number(request.headers.get("Content-Length") || 0);
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) return null;
  const reader = request.body?.getReader();
  if (!reader) return new Uint8Array();
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_BODY_BYTES) {
        await reader.cancel();
        return null;
      }
      chunks.push(value);
    }
  } catch {
    return null;
  }
  const raw = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    raw.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return raw;
}
async function consumeTenantNonce(db, tenantId, nonce) {
  const now = Math.floor(Date.now() / 1000);
  const prune = db.prepare("DELETE FROM tenant_request_nonces WHERE expires_at < ?").bind(now);
  // Fail closed if the D1 binding is incomplete; replay protection must never be bypassed.
  if (typeof prune.run !== "function") throw new Error("nonce_store_unavailable");
  await prune.run();
  const insert = db.prepare(`
    INSERT OR IGNORE INTO tenant_request_nonces(tenant_id, nonce, expires_at)
    SELECT ?, ?, ? WHERE EXISTS (
      SELECT 1 FROM tenants WHERE tenant_id = ? AND status = 'active'
    )
  `).bind(tenantId, nonce, now + 600, tenantId);
  if (typeof insert.run !== "function") throw new Error("nonce_store_unavailable");
  const inserted = await insert.run();
  return (inserted?.meta?.changes || 0) === 1;
}
async function readSignedTenantJson(request, env, db, tenantId, pathname) {
  const raw = await readLimitedBody(request);
  if (raw === null) return { error: "request_too_large" };
  const timestamp = request.headers.get("X-Mehr-Timestamp") || "";
  const signature = request.headers.get("X-Mehr-Signature") || "";
  const nonce = request.headers.get("X-Mehr-Nonce") || "";
  const secret = typeof env.TENANT_SIGNING_SECRET === "string" ? env.TENANT_SIGNING_SECRET : "";
  if (secret.length < 32 || !/^[1-9][0-9]{0,11}$/.test(timestamp)
    || !/^[a-f0-9]{32,64}$/.test(nonce) || !/^[a-f0-9]{64}$/.test(signature)) return { error: "invalid_tenant_signature" };
  const now = Math.floor(Date.now() / 1000);
  const signedAt = Number(timestamp);
  if (!Number.isSafeInteger(signedAt) || Math.abs(now - signedAt) > 300) {
    return { error: "stale_tenant_signature" };
  }
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", raw));
  const digestHex = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  const canonical = [request.method.toUpperCase(), pathname, tenantId, timestamp, nonce, digestHex].join("\n");
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["verify"],
  );
  const signatureBytes = new Uint8Array(signature.match(/.{2}/g).map((part) => Number.parseInt(part, 16)));
  const valid = await crypto.subtle.verify("HMAC", key, signatureBytes, new TextEncoder().encode(canonical));
  if (!valid) return { error: "invalid_tenant_signature" };
  const nonceResult = await consumeTenantNonce(db, tenantId, nonce);
  if (!nonceResult) return { error: "tenant_request_replay" };
  if (raw.byteLength === 0) return { body: {} };
  try { return { body: JSON.parse(new TextDecoder().decode(raw)) }; }
  catch { return { error: "invalid_json" }; }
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
      AND COALESCE((SELECT SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd_micros, amount_usd_micros) ELSE amount_usd_micros END) FROM spend_reservations
        WHERE tenant_id = ? AND state IN ('reserved','unknown','settled')
        AND substr(created_at,1,10)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd_micros, amount_usd_micros) ELSE amount_usd_micros END) FROM spend_reservations
        WHERE tenant_id = ? AND state IN ('reserved','unknown','settled')
        AND substr(created_at,1,7)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd_micros, amount_usd_micros) ELSE amount_usd_micros END) FROM spend_reservations
        WHERE state IN ('reserved','unknown','settled')
        AND substr(created_at,1,10)=?),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state = 'settled' THEN COALESCE(actual_usd_micros, amount_usd_micros) ELSE amount_usd_micros END) FROM spend_reservations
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
async function updateJobStatus(db, tenantId, body) {
  const updateJob = db.prepare(`
    UPDATE jobs
    SET status = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE job_id = ? AND tenant_id = ?
      AND (
        (status = 'prepared' AND ? = 'submitting')
        OR (status = 'submitting' AND ? IN ('unknown','submitted','failed'))
        OR (status = 'unknown' AND ? IN ('submitted','failed'))
      )
  `).bind(body.status, body.job_id, tenantId, body.status, body.status, body.status);
  const releaseReservation = db.prepare(`
    UPDATE spend_reservations
    SET state = 'released', updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE job_id = ? AND tenant_id = ? AND state IN ('reserved','unknown')
      AND ? = 'failed' AND ? = 1
      AND EXISTS (SELECT 1 FROM jobs WHERE job_id = ? AND tenant_id = ? AND status = 'failed')
  `).bind(body.job_id, tenantId, body.status, body.failure_confirmed ? 1 : 0, body.job_id, tenantId);
  try {
    const results = await db.batch([updateJob, releaseReservation]);
    if ((results[0]?.meta?.changes || 0) !== 1) {
      return reply({ ok: false, error: "invalid_transition_or_job_not_found" }, 409);
    }
    return reply({
      ok: true, job_id: body.job_id, status: body.status,
      spend_released: (results[1]?.meta?.changes || 0) === 1,
    });
  } catch {
    return reply({ ok: false, error: "status_update_failed" }, 409);
  }
}
async function settleSpend(db, body) {
  const existing = await db.prepare(
    "SELECT state, actual_usd_micros, evidence_ref, settled_by FROM spend_reservations WHERE reservation_id = ?"
  ).bind(body.reservation_id).first();
  if (!existing) return reply({ ok: false, error: "reservation_not_found" }, 404);
  if (existing.state === "settled") {
    const same = Number(existing.actual_usd_micros) === body.actual_usd_micros
      && existing.evidence_ref === body.evidence_ref && existing.settled_by === body.actor_id;
    return same
      ? reply({ ok: true, reservation_id: body.reservation_id, state: "settled", reused: true })
      : reply({ ok: false, error: "settlement_conflict" }, 409);
  }
  if (!["reserved", "unknown"].includes(existing.state)) {
    return reply({ ok: false, error: "reservation_not_settleable" }, 409);
  }
  try {
    const result = await db.prepare(`
      UPDATE spend_reservations
      SET state = 'settled', actual_usd_micros = ?, evidence_ref = ?, settled_by = ?,
          updated_at = strftime('%Y-%m-%dT%H:%M:%fZ','now')
      WHERE reservation_id = ? AND state IN ('reserved','unknown')
    `).bind(body.actual_usd_micros, body.evidence_ref, body.actor_id, body.reservation_id).run();
    if ((result?.meta?.changes || 0) !== 1) {
      return reply({ ok: false, error: "settlement_race_retry_read" }, 409);
    }
    return reply({ ok: true, reservation_id: body.reservation_id, state: "settled" });
  } catch {
    return reply({ ok: false, error: "settlement_failed" }, 409);
  }
}
export default {
  async fetch(request, env) {
    if (request.method !== "POST" && request.method !== "GET") {
      return reply({ ok: false, error: "method_not_allowed" }, 405);
    }
    const url = new URL(request.url);
    const v2Response = await handleD1V2(request, env, url);
    if (v2Response) return v2Response;
    if (url.pathname === "/internal/health" && request.method === "GET") {
      if (!authorized(request, env)) return reply({ ok: false, error: "unauthorized" }, 401);
      if (!env.DB) return reply({ ok: false, error: "d1_binding_missing" }, 503);
      const schemaCheck = await env.DB.prepare(`
        SELECT COUNT(*) AS object_count FROM sqlite_master
        WHERE (type='table' AND name IN (
          'image_credit_accounts','image_credit_ledger','image_jobs',
          'image_assets','hoosha_media_jobs','workflow_spend_reservations','tenant_request_nonces'
        )) OR (type='trigger' AND name IN (
          'trg_image_job_success_settles_credits',
          'trg_image_job_preprovider_failure_releases_credits',
          'trg_image_credit_grant_applies_account'
        ))
      `).first();
      const v2Ready = Number(schemaCheck?.object_count || 0) === 10;
      return reply({
        ok: true, service: "mehr-d1-staging-gateway",
        schema: v2Ready ? 2 : 1, v2_ready: v2Ready,
      });
    }
    if (url.pathname === "/internal/v1/spend/settle" && request.method === "POST") {
      if (!ownerAuthorized(request, env)) return reply({ ok: false, error: "owner_unauthorized" }, 401);
      if (!env.DB) return reply({ ok: false, error: "d1_binding_missing" }, 503);
      const body = await readJson(request);
      if (body === null) return reply({ ok: false, error: "request_too_large" }, 413);
      if (!body || typeof body !== "object" || Array.isArray(body)
        || !ID_RE.test(body.reservation_id || "")
        || !Number.isSafeInteger(body.actual_usd_micros) || body.actual_usd_micros < 0
        || typeof body.evidence_ref !== "string" || body.evidence_ref.length < 1 || body.evidence_ref.length > 512
        || typeof body.actor_id !== "string" || !ID_RE.test(body.actor_id)) {
        return reply({ ok: false, error: "invalid_settlement_fields" }, 422);
      }
      return settleSpend(env.DB, body);
    }
    if (!authorized(request, env)) return reply({ ok: false, error: "unauthorized" }, 401);
    if (!env.DB) return reply({ ok: false, error: "d1_binding_missing" }, 503);
    if (url.pathname === "/internal/v1/jobs/status" && request.method === "POST") {
      const tenantId = request.headers.get("X-Mehr-Tenant") || "";
      if (!ID_RE.test(tenantId)) return reply({ ok: false, error: "invalid_tenant" }, 400);
      const signed = await readSignedTenantJson(request, env, env.DB, tenantId, url.pathname);
      if (signed.error === "request_too_large") return reply({ ok: false, error: signed.error }, 413);
      if (signed.error === "tenant_request_replay") return reply({ ok: false, error: signed.error }, 409);
      if (signed.error) return reply({ ok: false, error: signed.error }, 401);
      const body = signed.body;
      if (!body || typeof body !== "object" || Array.isArray(body)
        || !ID_RE.test(body.job_id || "")
        || !["submitting","unknown","submitted","failed"].includes(body.status)
        || (body.status === "failed" && body.failure_confirmed !== true)) {
        return reply({ ok: false, error: "invalid_status_fields" }, 422);
      }
      return updateJobStatus(env.DB, tenantId, body);
    }
    if (url.pathname !== "/internal/v1/jobs/reserve" || request.method !== "POST") {
      return reply({ ok: false, error: "not_found" }, 404);
    }
    const tenantId = request.headers.get("X-Mehr-Tenant") || "";
    if (!ID_RE.test(tenantId)) return reply({ ok: false, error: "invalid_tenant" }, 400);
    const signed = await readSignedTenantJson(request, env, env.DB, tenantId, url.pathname);
    if (signed.error === "request_too_large") return reply({ ok: false, error: signed.error }, 413);
    if (signed.error === "tenant_request_replay") return reply({ ok: false, error: signed.error }, 409);
    if (signed.error) return reply({ ok: false, error: signed.error }, 401);
    const body = signed.body;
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
