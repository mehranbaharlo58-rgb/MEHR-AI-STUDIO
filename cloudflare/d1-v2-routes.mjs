const ID_RE = /^[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}$/;
const NAME_RE = /^[a-zA-Z0-9@][a-zA-Z0-9._:/@+-]{0,127}$/;
const MAX_BODY_BYTES = 16 * 1024;
const HEADERS = {
  "content-type": "application/json; charset=utf-8",
  "cache-control": "no-store",
  "x-content-type-options": "nosniff",
};

function bearerMatches(request, token) {
  const expected = typeof token === "string" ? token : "";
  const supplied = request.headers.get("Authorization") || "";
  if (expected.length < 32 || !supplied.startsWith("Bearer ")) return false;
  const actual = supplied.slice(7);
  let difference = actual.length ^ expected.length;
  for (let index = 0; index < Math.max(actual.length, expected.length); index += 1) {
    difference |= (actual.charCodeAt(index) || 0) ^ (expected.charCodeAt(index) || 0);
  }
  return difference === 0;
}

function response(data, status = 200) {
  return new Response(JSON.stringify(data), { status, headers: HEADERS });
}
function positiveLimit(value, fallback) {
  const number = Number(value);
  return Number.isSafeInteger(number) && number > 0 ? number : fallback;
}
function validString(value, regex = ID_RE, max = 128) {
  return typeof value === "string" && value.length > 0 && value.length <= max && regex.test(value);
}
async function readBody(request) {
  const declared = Number(request.headers.get("Content-Length") || 0);
  if (Number.isFinite(declared) && declared > MAX_BODY_BYTES) {
    return { error: "request_too_large", status: 413 };
  }
  const reader = request.body?.getReader();
  if (!reader) return { error: "invalid_json", status: 400 };
  const chunks = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > MAX_BODY_BYTES) {
        await reader.cancel();
        return { error: "request_too_large", status: 413 };
      }
      chunks.push(value);
    }
  } catch {
    return { error: "invalid_json", status: 400 };
  }
  const raw = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) {
    raw.set(chunk, offset);
    offset += chunk.byteLength;
  }
  try {
    const body = JSON.parse(new TextDecoder().decode(raw));
    if (!body || typeof body !== "object" || Array.isArray(body)) {
      return { error: "invalid_json", status: 400 };
    }
    return { body, raw };
  } catch {
    return { error: "invalid_json", status: 400 };
  }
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
async function verifyTenantSignature(request, env, tenantId, pathname, rawBody) {
  const timestamp = request.headers.get("X-Mehr-Timestamp") || "";
  const signature = request.headers.get("X-Mehr-Signature") || "";
  const nonce = request.headers.get("X-Mehr-Nonce") || "";
  const secret = typeof env.TENANT_SIGNING_SECRET === "string" ? env.TENANT_SIGNING_SECRET : "";
  if (secret.length < 32 || !/^[1-9][0-9]{0,11}$/.test(timestamp)
    || !/^[a-f0-9]{32,64}$/.test(nonce) || !/^[a-f0-9]{64}$/.test(signature)) return false;
  const signedAt = Number(timestamp);
  if (!Number.isSafeInteger(signedAt) || Math.abs(Math.floor(Date.now() / 1000) - signedAt) > 300) return false;
  const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", rawBody));
  const digestHex = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  const canonical = [request.method.toUpperCase(), pathname, tenantId, timestamp, nonce, digestHex].join("\n");
  const key = await crypto.subtle.importKey(
    "raw", new TextEncoder().encode(secret), { name: "HMAC", hash: "SHA-256" }, false, ["verify"],
  );
  const signatureBytes = new Uint8Array(signature.match(/.{2}/g).map((part) => Number.parseInt(part, 16)));
  return crypto.subtle.verify("HMAC", key, signatureBytes, new TextEncoder().encode(canonical));
}
function spendInsert(db, { domain, tenantId, jobId, approvalId, quoteId, providerId, modelId, pricingVersion, pricingSource, amount, day, month, env, creditAmount = 0, idempotencyKey }) {
  const limits = {
    request: positiveLimit(env.V2_MAX_REQUEST_USD_MICROS, 1000000),
    tenantDay: positiveLimit(env.V2_TENANT_DAILY_USD_MICROS, 5000000),
    tenantMonth: positiveLimit(env.V2_TENANT_MONTHLY_USD_MICROS, 50000000),
    globalDay: positiveLimit(env.V2_GLOBAL_DAILY_USD_MICROS, 20000000),
    globalMonth: positiveLimit(env.V2_GLOBAL_MONTHLY_USD_MICROS, 200000000),
  };
  const identityGuard = domain === "image"
    ? "AND NOT EXISTS (SELECT 1 FROM image_jobs WHERE tenant_id = ? AND job_id = ?)"
    : "AND NOT EXISTS (SELECT 1 FROM hoosha_media_jobs WHERE approval_id = ?)";
  return db.prepare(`
    INSERT INTO workflow_spend_reservations
      (domain, tenant_id, job_id, quote_id, provider_id, model_id, pricing_version,
       pricing_source, reserved_usd_micros, state, utc_day, utc_month)
    SELECT ?, ?, ?, ?, ?, ?, ?, ?, ?, 'reserved', ?, ?
    WHERE EXISTS (SELECT 1 FROM tenants WHERE tenant_id = ? AND status = 'active')
      AND ? <= ?
      AND NOT EXISTS (
        SELECT 1 FROM ${domain === "image" ? "image_jobs" : "hoosha_media_jobs"}
        WHERE tenant_id = ? AND idempotency_key = ?
      )
      ${identityGuard}
      AND (
        ? = 0 OR EXISTS (
          SELECT 1 FROM image_credit_accounts
          WHERE tenant_id = ? AND available >= ?
        )
      )
      AND COALESCE((SELECT SUM(CASE WHEN state='settled' THEN COALESCE(actual_usd_micros,reserved_usd_micros) ELSE reserved_usd_micros END)
        FROM workflow_spend_reservations WHERE tenant_id=? AND utc_day=? AND state IN ('reserved','unknown','settled')),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state='settled' THEN COALESCE(actual_usd_micros,reserved_usd_micros) ELSE reserved_usd_micros END)
        FROM workflow_spend_reservations WHERE tenant_id=? AND utc_month=? AND state IN ('reserved','unknown','settled')),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state='settled' THEN COALESCE(actual_usd_micros,reserved_usd_micros) ELSE reserved_usd_micros END)
        FROM workflow_spend_reservations WHERE utc_day=? AND state IN ('reserved','unknown','settled')),0) + ? <= ?
      AND COALESCE((SELECT SUM(CASE WHEN state='settled' THEN COALESCE(actual_usd_micros,reserved_usd_micros) ELSE reserved_usd_micros END)
        FROM workflow_spend_reservations WHERE utc_month=? AND state IN ('reserved','unknown','settled')),0) + ? <= ?
  `).bind(
    domain, tenantId, jobId, quoteId, providerId, modelId, pricingVersion, pricingSource,
    amount, day, month, tenantId, amount, limits.request, tenantId,
    idempotencyKey,
    ...(domain === "image" ? [tenantId, jobId] : [approvalId]),
    creditAmount, tenantId, creditAmount,
    tenantId, day, amount, limits.tenantDay,
    tenantId, month, amount, limits.tenantMonth,
    day, amount, limits.globalDay,
    month, amount, limits.globalMonth,
  );
}
function spendValues(body) {
  if (!Number.isSafeInteger(body.quote_usd_micros) || body.quote_usd_micros <= 0
    || !validString(body.quote_id) || !validString(body.pricing_version, NAME_RE)
    || typeof body.pricing_source !== "string" || body.pricing_source.length < 1 || body.pricing_source.length > 256
    || !validString(body.provider_id, NAME_RE) || !validString(body.model_id, NAME_RE)) return false;
  return true;
}
async function findExisting(db, table, tenantId, idempotencyKey, requestHash) {
  const sql = table === "hoosha_media_jobs"
    ? "SELECT idempotency_key AS job_id, request_sha256 AS request_hash, status FROM hoosha_media_jobs WHERE tenant_id = ? AND idempotency_key = ?"
    : "SELECT job_id, request_hash, status FROM image_jobs WHERE tenant_id = ? AND idempotency_key = ?";
  const row = await db.prepare(sql).bind(tenantId, idempotencyKey).first();
  if (!row) return null;
  if (row.request_hash !== requestHash) return response({ ok: false, error: "idempotency_conflict" }, 409);
  return response({ ok: true, job_id: row.job_id, status: row.status, reused: true });
}
async function reserveImage(db, tenantId, body, env) {
  const fields = ["job_id", "idempotency_key", "request_hash", "catalog_model_id",
    "provider_model_id", "provider_id", "quote_id", "pricing_version"];
  if (fields.some((key) => !validString(body[key], key.includes("model") || key === "provider_id" ? NAME_RE : ID_RE))
    || typeof body.prompt !== "string" || body.prompt.length < 1 || body.prompt.length > 8000
    || !Number.isSafeInteger(body.credits_to_reserve) || body.credits_to_reserve <= 0 || body.credits_to_reserve > 1000000000
    || !spendValues({ ...body, model_id: body.provider_model_id })) {
    return response({ ok: false, error: "invalid_image_reservation_fields" }, 422);
  }
  const existing = await findExisting(db, "image_jobs", tenantId, body.idempotency_key, body.request_hash);
  if (existing) return existing;
  const now = new Date();
  const day = now.toISOString().slice(0, 10);
  const month = now.toISOString().slice(0, 7);
  const spend = spendInsert(db, {
    domain: "image", tenantId, jobId: body.job_id,
    quoteId: body.quote_id, providerId: body.provider_id, modelId: body.provider_model_id,
    pricingVersion: body.pricing_version, pricingSource: body.pricing_source,
    amount: body.quote_usd_micros, day, month, env, creditAmount: body.credits_to_reserve, idempotencyKey: body.idempotency_key,
  });
  const insertJob = db.prepare(`
    INSERT INTO image_jobs
      (tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,provider_model_id,
       provider_id,prompt,status,credits_reserved)
    SELECT ?,?,?,?,?,?,?,?,
      CASE WHEN EXISTS (SELECT 1 FROM workflow_spend_reservations
        WHERE domain='image' AND tenant_id=? AND job_id=?)
        AND EXISTS (SELECT 1 FROM image_credit_accounts
          WHERE tenant_id=? AND available>=?) THEN 'queued' ELSE 'blocked' END,
      ?
  `).bind(
    tenantId, body.job_id, body.idempotency_key, body.request_hash, body.catalog_model_id,
    body.provider_model_id, body.provider_id, body.prompt,
    tenantId, body.job_id, tenantId, body.credits_to_reserve,
    body.credits_to_reserve,
  );
  const reserveCredits = db.prepare(`
    UPDATE image_credit_accounts
    SET available=available-?, reserved=reserved+?,
        updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE tenant_id=?
      AND EXISTS (SELECT 1 FROM image_jobs WHERE tenant_id=? AND job_id=?)
  `).bind(body.credits_to_reserve, body.credits_to_reserve, tenantId, tenantId, body.job_id);
  const ledger = db.prepare(`
    INSERT INTO image_credit_ledger(ledger_id,tenant_id,event_key,job_id,event_type,amount)
    VALUES(?,?,?,?,'reserve',?)
  `).bind(crypto.randomUUID(), tenantId, `reserve:${body.job_id}`, body.job_id,
    body.credits_to_reserve);
  try {
    const results = await db.batch([spend, insertJob, reserveCredits, ledger]);
    if ((results[0]?.meta?.changes || 0) !== 1) {
      const reused = await findExisting(db, "image_jobs", tenantId, body.idempotency_key, body.request_hash);
      return reused || response({ ok: false, error: "tenant_credit_or_spend_limit_gate" }, 429);
    }
    if (results.slice(1).some((item) => (item?.meta?.changes || 0) !== 1)) {
      return response({ ok: false, error: "image_reservation_incomplete" }, 409);
    }
    return response({ ok: true, job_id: body.job_id, status: "queued" }, 201);
  } catch {
    const reused = await findExisting(db, "image_jobs", tenantId, body.idempotency_key, body.request_hash);
    return reused || response({ ok: false, error: "image_reservation_transaction_failed" }, 409);
  }
}
async function reserveHoosha(db, tenantId, body, env) {
  const fields = ["idempotency_key", "approval_id", "user_id", "tool_name", "request_sha256",
    "quote_id", "provider_id", "model_id", "pricing_version"];
  if (fields.some((key) => !validString(body[key], key === "tool_name" || key === "provider_id" || key === "model_id" ? NAME_RE : ID_RE))
    || !/^[a-f0-9]{64}$/.test(body.request_sha256 || "")
    || !Number.isSafeInteger(body.expected_credits) || body.expected_credits <= 0 || body.expected_credits > 1000000000
    || !spendValues(body)) return response({ ok: false, error: "invalid_hoosha_reservation_fields" }, 422);
  const existing = await findExisting(db, "hoosha_media_jobs", tenantId, body.idempotency_key, body.request_sha256);
  if (existing) return existing;
  const now = new Date();
  const day = now.toISOString().slice(0, 10);
  const month = now.toISOString().slice(0, 7);
  const spend = spendInsert(db, {
    domain: "hoosha", tenantId, jobId: body.idempotency_key, idempotencyKey: body.idempotency_key,
    approvalId: body.approval_id,
    quoteId: body.quote_id, providerId: body.provider_id, modelId: body.model_id,
    pricingVersion: body.pricing_version, pricingSource: body.pricing_source,
    amount: body.quote_usd_micros, day, month, env,
  });
  const insertJob = db.prepare(`
    INSERT INTO hoosha_media_jobs
      (tenant_id,idempotency_key,approval_id,user_id,tool_name,request_sha256,
       expected_credits,quote_id,status)
    SELECT ?,?,?,?,?,?,?,?,
      CASE WHEN EXISTS (SELECT 1 FROM workflow_spend_reservations
        WHERE domain='hoosha' AND tenant_id=? AND job_id=?)
        AND NOT EXISTS (SELECT 1 FROM hoosha_media_jobs WHERE approval_id=?)
        THEN 'prepared' ELSE 'blocked' END
  `).bind(
    tenantId, body.idempotency_key, body.approval_id, body.user_id, body.tool_name,
    body.request_sha256, body.expected_credits, body.quote_id,
    tenantId, body.idempotency_key, body.approval_id,
  );
  try {
    const results = await db.batch([spend, insertJob]);
    if ((results[0]?.meta?.changes || 0) !== 1) {
      const reused = await findExisting(db, "hoosha_media_jobs", tenantId, body.idempotency_key, body.request_sha256);
      return reused || response({ ok: false, error: "tenant_or_spend_limit_gate" }, 429);
    }
    if ((results[1]?.meta?.changes || 0) !== 1) {
      return response({ ok: false, error: "hoosha_job_not_created" }, 409);
    }
    return response({ ok: true, job_id: body.idempotency_key, status: "prepared" }, 201);
  } catch {
    const reused = await findExisting(db, "hoosha_media_jobs", tenantId, body.idempotency_key, body.request_sha256);
    return reused || response({ ok: false, error: "approval_consumed_or_reservation_failed" }, 409);
  }
}
async function updateImageStatus(db, tenantId, body) {
  const allowed = ["running", "failed", "reconcile_required"];
  if (!validString(body.job_id) || !allowed.includes(body.status)
    || (body.status === "failed" && (body.failure_confirmed !== true || body.failure_stage !== "pre_provider"))) {
    return response({ ok: false, error: "invalid_image_status_fields" }, 422);
  }
  const update = db.prepare(`
    UPDATE image_jobs SET status=?, error_code=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE tenant_id=? AND job_id=? AND (
      (status='queued' AND ?='running') OR
      (status='running' AND ? IN ('failed','reconcile_required')) OR
      (status='reconcile_required' AND ?='failed')
    )
      AND (? != 'failed' OR (
        EXISTS (SELECT 1 FROM image_credit_accounts a JOIN image_jobs j ON j.tenant_id=a.tenant_id
          WHERE j.tenant_id=? AND j.job_id=? AND a.reserved>=j.credits_reserved)
        AND EXISTS (SELECT 1 FROM image_credit_ledger WHERE tenant_id=? AND event_key=?)
        AND EXISTS (SELECT 1 FROM workflow_spend_reservations
          WHERE domain='image' AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown'))
      ))
  `).bind(body.status, body.error_code || null, tenantId, body.job_id,
    body.status, body.status, body.status, body.status, tenantId, body.job_id,
    tenantId, `reserve:${body.job_id}`, tenantId, body.job_id);
  const releaseSpend = db.prepare(`
    UPDATE workflow_spend_reservations SET state='released', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE domain='image' AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown')
      AND ?='failed' AND ?=1
      AND EXISTS (SELECT 1 FROM image_jobs WHERE tenant_id=? AND job_id=? AND status='failed')
  `).bind(tenantId, body.job_id, body.status, body.failure_confirmed ? 1 : 0, tenantId, body.job_id);
  const markSpendUnknown = db.prepare(`
    UPDATE workflow_spend_reservations SET state='unknown', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE domain='image' AND tenant_id=? AND job_id=? AND state='reserved'
      AND ?='reconcile_required'
  `).bind(tenantId, body.job_id, body.status);
  try {
    const results = await db.batch([update, releaseSpend, markSpendUnknown]);
    // Image terminal-state triggers also update the credit account and ledger;
    // D1 may include those trigger side effects in this statement's change count.
    if ((results[0]?.meta?.changes || 0) < 1) return response({ ok: false, error: "invalid_transition_or_job_not_found" }, 409);
    return response({ ok: true, job_id: body.job_id, status: body.status });
  } catch {
    return response({ ok: false, error: "image_status_update_failed" }, 409);
  }
}
async function updateHooshaStatus(db, tenantId, body) {
  const allowed = ["submitting", "unknown", "submitted", "failed"];
  if (!validString(body.idempotency_key) || !allowed.includes(body.status)
    || (body.status === "failed" && (body.failure_confirmed !== true || body.failure_stage !== "pre_provider"))) {
    return response({ ok: false, error: "invalid_hoosha_status_fields" }, 422);
  }
  let resultJson = null;
  if (body.result !== undefined) {
    try {
      resultJson = JSON.stringify(body.result);
    } catch {
      return response({ ok: false, error: "invalid_hoosha_result" }, 422);
    }
    if (typeof resultJson !== "string" || resultJson.length > 8192) {
      return response({ ok: false, error: "hoosha_result_too_large" }, 422);
    }
  }
  if (body.credits_charged !== undefined
    && (!Number.isSafeInteger(body.credits_charged) || body.credits_charged < 0)) {
    return response({ ok: false, error: "invalid_credits_charged" }, 422);
  }
  const update = db.prepare(`
    UPDATE hoosha_media_jobs SET status=?, provider_generation_id=COALESCE(?,provider_generation_id),
      credits_charged=COALESCE(?,credits_charged), result_json=COALESCE(?,result_json),
      failure_code=?, updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE tenant_id=? AND idempotency_key=? AND (
      (status='prepared' AND ?='submitting') OR
      (status='submitting' AND ? IN ('unknown','submitted','failed')) OR
      (status='unknown' AND ? IN ('submitted','failed'))
    )
      AND (? != 'failed' OR EXISTS (
        SELECT 1 FROM workflow_spend_reservations
        WHERE domain='hoosha' AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown')
      ))
  `).bind(body.status, body.provider_generation_id || null,
    body.credits_charged ?? null, resultJson, body.failure_code || null,
    tenantId, body.idempotency_key, body.status, body.status, body.status,
    body.status, tenantId, body.idempotency_key);
  const release = db.prepare(`
    UPDATE workflow_spend_reservations SET state='released', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE domain='hoosha' AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown')
      AND ?='failed' AND ?=1
      AND EXISTS (SELECT 1 FROM hoosha_media_jobs WHERE tenant_id=? AND idempotency_key=? AND status='failed')
  `).bind(tenantId, body.idempotency_key, body.status, body.failure_confirmed ? 1 : 0,
    tenantId, body.idempotency_key);
  const markUnknown = db.prepare(`
    UPDATE workflow_spend_reservations SET state='unknown', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE domain='hoosha' AND tenant_id=? AND job_id=? AND state='reserved'
      AND ? IN ('unknown','submitted')
  `).bind(tenantId, body.idempotency_key, body.status);
  try {
    const results = await db.batch([update, release, markUnknown]);
    if ((results[0]?.meta?.changes || 0) !== 1) return response({ ok: false, error: "invalid_transition_or_job_not_found" }, 409);
    return response({ ok: true, job_id: body.idempotency_key, status: body.status });
  } catch {
    return response({ ok: false, error: "hoosha_status_update_failed" }, 409);
  }
}

async function listImageAssets(db, tenantId, body) {
  const limit = body.limit === undefined ? 50 : body.limit;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100) {
    return response({ ok: false, error: "invalid_limit" }, 422);
  }
  const rows = await db.prepare(`
    SELECT asset_id, job_id, storage_key, mime_type, byte_size, created_at
    FROM image_assets WHERE tenant_id=? ORDER BY created_at DESC, asset_id DESC LIMIT ?
  `).bind(tenantId, limit).all();
  return response({ ok: true, items: rows.results || [] });
}

async function getImageAsset(db, tenantId, body) {
  if (!validString(body.asset_id)) return response({ ok: false, error: "invalid_asset_id" }, 422);
  const asset = await db.prepare(`
    SELECT asset_id, job_id, storage_key, mime_type, byte_size, created_at
    FROM image_assets WHERE tenant_id=? AND asset_id=?
  `).bind(tenantId, body.asset_id).first();
  if (!asset) return response({ ok: false, error: "asset_not_found" }, 404);
  return response({ ok: true, asset });
}

async function getImageCreditBalance(db, tenantId) {
  const account = await db.prepare(`
    SELECT available, reserved FROM image_credit_accounts WHERE tenant_id=?
  `).bind(tenantId).first();
  return response({
    ok: true,
    balance: {
      available: Number(account?.available || 0),
      reserved: Number(account?.reserved || 0),
    },
  });
}

async function getImageJob(db, tenantId, body) {
  if (!validString(body.job_id)) return response({ ok: false, error: "invalid_job_id" }, 422);
  const job = await db.prepare(`
    SELECT job_id, idempotency_key, status, credits_reserved, error_code, created_at, updated_at
    FROM image_jobs WHERE tenant_id=? AND job_id=?
  `).bind(tenantId, body.job_id).first();
  if (!job) return response({ ok: false, error: "job_not_found" }, 404);
  const assets = await db.prepare(`
    SELECT asset_id, storage_key, mime_type, byte_size, created_at
    FROM image_assets WHERE tenant_id=? AND job_id=? ORDER BY created_at
  `).bind(tenantId, body.job_id).all();
  return response({ ok: true, job, assets: assets.results || [] });
}
async function listHooshaJobsForReconciliation(db, tenantId, body) {
  const limit = body.limit === undefined ? 50 : body.limit;
  const statuses = body.statuses === undefined ? ["prepared", "submitting", "unknown"] : body.statuses;
  if (!Number.isSafeInteger(limit) || limit < 1 || limit > 100
    || !Array.isArray(statuses) || statuses.length < 1 || statuses.length > 3
    || statuses.some((status) => !["prepared", "submitting", "unknown"].includes(status))
    || new Set(statuses).size !== statuses.length) {
    return response({ ok: false, error: "invalid_reconciliation_filter" }, 422);
  }
  const placeholders = statuses.map(() => "?").join(",");
  const rows = await db.prepare(`
    SELECT idempotency_key, user_id, tool_name, request_sha256, expected_credits,
      approval_id, quote_id, status, provider_generation_id, credits_charged,
      failure_code, created_at, updated_at
    FROM hoosha_media_jobs
    WHERE tenant_id=? AND status IN (${placeholders})
    ORDER BY updated_at ASC, idempotency_key ASC LIMIT ?
  `).bind(tenantId, ...statuses, limit).all();
  return response({ ok: true, items: rows.results || [] });
}

async function getHooshaJob(db, tenantId, body) {
  if (!validString(body.idempotency_key)) return response({ ok: false, error: "invalid_idempotency_key" }, 422);
  const job = await db.prepare(`
    SELECT idempotency_key, user_id, approval_id, tool_name, request_sha256,
      expected_credits, quote_id, status, provider_generation_id, credits_charged,
      result_json, failure_code, created_at, updated_at
    FROM hoosha_media_jobs WHERE tenant_id=? AND idempotency_key=?
  `).bind(tenantId, body.idempotency_key).first();
  if (!job) return response({ ok: false, error: "job_not_found" }, 404);
  let result = null;
  if (job.result_json !== null) {
    try { result = JSON.parse(job.result_json); }
    catch { return response({ ok: false, error: "stored_result_invalid" }, 500); }
  }
  const { result_json: _discard, ...safeJob } = job;
  return response({ ok: true, job: { ...safeJob, result } });
}

async function recordImageAsset(db, tenantId, body) {
  const assets = Array.isArray(body.assets) ? body.assets : [body];
  if (assets.length < 1 || assets.length > 8) {
    return response({ ok: false, error: "invalid_image_asset_count" }, 422);
  }
  const seen = new Set();
  for (const asset of assets) {
    const keyParts = typeof asset.storage_key === "string" ? asset.storage_key.split("/") : [];
    const safeStorageKey = keyParts.length >= 2 && keyParts[0] === tenantId
      && keyParts.slice(1).every((part) => part.length > 0 && part !== "." && part !== "..")
      && !asset.storage_key.includes(String.fromCharCode(92))
      && !asset.storage_key.includes(String.fromCharCode(0));
    if (!validString(asset.asset_id) || seen.has(asset.asset_id)
      || typeof asset.storage_key !== "string" || asset.storage_key.length < 1 || asset.storage_key.length > 512
      || !safeStorageKey
      || !["image/png", "image/jpeg", "image/webp"].includes(asset.mime_type)
      || !Number.isSafeInteger(asset.byte_size) || asset.byte_size <= 0 || asset.byte_size > 25 * 1024 * 1024) {
      return response({ ok: false, error: "invalid_image_asset_fields" }, 422);
    }
    seen.add(asset.asset_id);
  }
  if (!validString(body.job_id)) return response({ ok: false, error: "invalid_image_asset_fields" }, 422);

  const currentJob = await db.prepare(
    "SELECT status FROM image_jobs WHERE tenant_id=? AND job_id=?"
  ).bind(tenantId, body.job_id).first();
  if (!currentJob) return response({ ok: false, error: "image_job_not_found" }, 404);

  const existingRows = await db.prepare(
    "SELECT asset_id,job_id,storage_key,mime_type,byte_size FROM image_assets WHERE tenant_id=? AND job_id=?"
  ).bind(tenantId, body.job_id).all();
  const existing = existingRows.results || [];
  const matchesRequested = (row, asset) => row
    && row.job_id === body.job_id
    && row.storage_key === asset.storage_key
    && row.mime_type === asset.mime_type
    && Number(row.byte_size) === asset.byte_size;

  if (currentJob.status === "succeeded") {
    const sameSet = existing.length === assets.length
      && assets.every((asset) => existing.some((row) =>
        row.asset_id === asset.asset_id && matchesRequested(row, asset)));
    return sameSet
      ? response({ ok: true, job_status: "succeeded", asset_ids: assets.map((asset) => asset.asset_id), reused: true })
      : response({ ok: false, error: "asset_set_conflict" }, 409);
  }
  if (!["running", "reconcile_required"].includes(currentJob.status)) {
    return response({ ok: false, error: "image_job_not_recordable" }, 409);
  }

  // Plain INSERT makes an asset-ID collision abort the whole D1 batch.
  // The CASE sentinel makes a stale/non-recordable job fail the NOT NULL check
  // instead of silently inserting zero rows and committing earlier statements.
  const inserts = assets.map((asset) => db.prepare(
    "INSERT INTO image_assets(tenant_id,asset_id,job_id,storage_key,mime_type,byte_size) " +
    "SELECT ?, CASE WHEN EXISTS (SELECT 1 FROM image_jobs " +
    "WHERE tenant_id=? AND job_id=? AND status IN ('running','reconcile_required')) " +
    "THEN ? ELSE NULL END, ?,?,?,?"
  ).bind(tenantId, tenantId, body.job_id, asset.asset_id, body.job_id,
    asset.storage_key, asset.mime_type, asset.byte_size));

  // A zero-row guarded UPDATE would not roll back preceding INSERTs. Use the
  // schema's invalid-status CHECK sentinel so an incomplete asset set aborts
  // the complete batch and leaves no partial metadata behind.
  let completeSql =
    "UPDATE image_jobs SET status=CASE WHEN (SELECT COUNT(*) FROM image_assets " +
    "WHERE tenant_id=? AND job_id=?)=? " +
    "AND EXISTS (SELECT 1 FROM workflow_spend_reservations " +
    "WHERE domain='image' AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown')) ";
  completeSql += " THEN 'succeeded' ELSE 'blocked' END, " +
    "updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') " +
    "WHERE tenant_id=? AND job_id=? AND status IN ('running','reconcile_required')";
  const completeBindings = [
    tenantId, body.job_id, assets.length,
    tenantId, body.job_id,
    tenantId, body.job_id,
  ];
  for (const asset of assets) {
    completeSql += " AND EXISTS (SELECT 1 FROM image_assets WHERE tenant_id=? AND asset_id=? " +
      "AND job_id=? AND storage_key=? AND mime_type=? AND byte_size=?)";
    completeBindings.push(tenantId, asset.asset_id, body.job_id,
      asset.storage_key, asset.mime_type, asset.byte_size);
  }
  const complete = db.prepare(completeSql).bind(...completeBindings);
  const markSpendUnknown = db.prepare(
    "UPDATE workflow_spend_reservations SET state='unknown', updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') " +
    "WHERE domain='image' AND tenant_id=? AND job_id=? AND state='reserved' " +
    "AND EXISTS (SELECT 1 FROM image_jobs WHERE tenant_id=? AND job_id=? AND status='succeeded')"
  ).bind(tenantId, body.job_id, tenantId, body.job_id);
  try {
    await db.batch([...inserts, complete, markSpendUnknown]);
    const completedJob = await db.prepare(
      "SELECT status FROM image_jobs WHERE tenant_id=? AND job_id=?"
    ).bind(tenantId, body.job_id).first();
    if (completedJob?.status !== "succeeded") {
      return response({ ok: false, error: "asset_record_or_job_transition_failed" }, 409);
    }
    return response({
      ok: true,
      job_status: "succeeded",
      asset_ids: assets.map((asset) => asset.asset_id),
      reused: false,
    }, 201);
  } catch {
    const replayRows = await db.prepare(
      "SELECT asset_id,job_id,storage_key,mime_type,byte_size FROM image_assets WHERE tenant_id=? AND job_id=?"
    ).bind(tenantId, body.job_id).all();
    const rows = replayRows.results || [];
    const sameSet = rows.length === assets.length
      && assets.every((asset) => rows.some((row) =>
        row.asset_id === asset.asset_id && matchesRequested(row, asset)));
    if (sameSet) {
      const job = await db.prepare("SELECT status FROM image_jobs WHERE tenant_id=? AND job_id=?")
        .bind(tenantId, body.job_id).first();
      if (job?.status === "succeeded") {
        return response({ ok: true, job_status: "succeeded", asset_ids: assets.map((asset) => asset.asset_id), reused: true });
      }
    }
    return response({ ok: false, error: "asset_record_failed" }, 409);
  }
}
async function listTenantSpend(db, tenantId, body) {
  const limit = Number.isSafeInteger(body.limit) ? Math.min(Math.max(body.limit, 1), 100) : 50;
  const state = body.state || null;
  if (state !== null && !["reserved", "unknown", "settled", "released"].includes(state)) {
    return response({ ok: false, error: "invalid_reconciliation_filter" }, 422);
  }
  const query = db.prepare(`
    SELECT domain, job_id, quote_id, provider_id, model_id, pricing_version,
      pricing_source, reserved_usd_micros, actual_usd_micros, state,
      evidence_reference, actor_id, created_at, updated_at
    FROM workflow_spend_reservations
    WHERE tenant_id=? AND (? IS NULL OR state=?)
    ORDER BY created_at DESC LIMIT ?
  `).bind(tenantId, state, state, limit);
  const result = await query.all();
  return response({ ok: true, items: result.results || [], limit });
}

async function grantImageCredits(db, body) {
  if (!validString(body.tenant_id) || !validString(body.event_key)
    || !Number.isSafeInteger(body.amount) || body.amount <= 0 || body.amount > 1000000000
    || !validString(body.actor_id)) {
    return response({ ok: false, error: "invalid_credit_grant_fields" }, 422);
  }
  try {
    const result = await db.prepare(`
      INSERT INTO image_credit_ledger(
        ledger_id,tenant_id,event_key,job_id,event_type,amount,actor_id
      )
      SELECT ?,?,?,NULL,'grant',?,?
      WHERE EXISTS (SELECT 1 FROM tenants WHERE tenant_id=? AND status='active')
    `).bind(crypto.randomUUID(), body.tenant_id, body.event_key, body.amount,
      body.actor_id, body.tenant_id).run();
    if ((result?.meta?.changes || 0) < 1) {
      return response({ ok: false, error: "tenant_not_active_or_not_found" }, 409);
    }
    return response({ ok: true, tenant_id: body.tenant_id, granted: body.amount, event_key: body.event_key }, 201);
  } catch {
    const existing = await db.prepare(`
      SELECT event_type,amount,actor_id FROM image_credit_ledger
      WHERE tenant_id=? AND event_key=?
    `).bind(body.tenant_id, body.event_key).first();
    if (existing?.event_type === "grant" && Number(existing.amount) === body.amount
      && existing.actor_id === body.actor_id) {
      return response({ ok: true, tenant_id: body.tenant_id, granted: body.amount, event_key: body.event_key, reused: true });
    }
    return response({ ok: false, error: "credit_grant_conflict" }, 409);
  }
}

async function settleV2Spend(db, body) {
  if (!["image", "hoosha"].includes(body.domain) || !validString(body.tenant_id)
    || !validString(body.job_id) || !Number.isSafeInteger(body.actual_usd_micros)
    || body.actual_usd_micros < 0 || typeof body.evidence_reference !== "string"
    || body.evidence_reference.trim().length < 1 || body.evidence_reference.length > 512
    || !validString(body.actor_id)) {
    return response({ ok: false, error: "invalid_settlement_fields" }, 422);
  }
  const existing = await db.prepare(`
    SELECT state, actual_usd_micros, evidence_reference, actor_id
    FROM workflow_spend_reservations
    WHERE domain=? AND tenant_id=? AND job_id=?
  `).bind(body.domain, body.tenant_id, body.job_id).first();
  if (!existing) return response({ ok: false, error: "reservation_not_found" }, 404);
  if (existing.state === "settled") {
    const same = Number(existing.actual_usd_micros) === body.actual_usd_micros
      && existing.evidence_reference === body.evidence_reference
      && existing.actor_id === body.actor_id;
    return same
      ? response({ ok: true, state: "settled", reused: true })
      : response({ ok: false, error: "settlement_conflict" }, 409);
  }
  if (!["reserved", "unknown"].includes(existing.state)) {
    return response({ ok: false, error: "reservation_not_settleable" }, 409);
  }
  const result = await db.prepare(`
    UPDATE workflow_spend_reservations
    SET state='settled', actual_usd_micros=?, evidence_reference=?, actor_id=?,
      updated_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
    WHERE domain=? AND tenant_id=? AND job_id=? AND state IN ('reserved','unknown')
  `).bind(body.actual_usd_micros, body.evidence_reference, body.actor_id,
    body.domain, body.tenant_id, body.job_id).run();
  if ((result?.meta?.changes || 0) !== 1) {
    const replay = await db.prepare(`
      SELECT state, actual_usd_micros, evidence_reference, actor_id
      FROM workflow_spend_reservations WHERE domain=? AND tenant_id=? AND job_id=?
    `).bind(body.domain, body.tenant_id, body.job_id).first();
    const same = replay?.state === "settled"
      && Number(replay.actual_usd_micros) === body.actual_usd_micros
      && replay.evidence_reference === body.evidence_reference
      && replay.actor_id === body.actor_id;
    return same ? response({ ok: true, state: "settled", reused: true })
      : response({ ok: false, error: "settlement_conflict" }, 409);
  }
  return response({ ok: true, state: "settled" });
}

export async function handleD1V2(request, env, url) {
  const routes = new Map([
    ["/internal/v2/image/jobs/reserve", { domain: "image", action: "reserve" }],
    ["/internal/v2/image/jobs/status", { domain: "image", action: "status" }],
    ["/internal/v2/image/jobs/get", { domain: "image", action: "get" }],
    ["/internal/v2/image/assets/list", { domain: "image", action: "assets_list" }],
    ["/internal/v2/image/assets/get", { domain: "image", action: "assets_get" }],
    ["/internal/v2/image/credits/balance", { domain: "image", action: "credits_balance" }],
    ["/internal/v2/image/assets/record", { domain: "image", action: "asset" }],
    ["/internal/v2/hoosha/jobs/reserve", { domain: "hoosha", action: "reserve" }],
    ["/internal/v2/hoosha/jobs/status", { domain: "hoosha", action: "status" }],
    ["/internal/v2/hoosha/jobs/get", { domain: "hoosha", action: "get" }],
    ["/internal/v2/hoosha/jobs/reconcile", { domain: "hoosha", action: "reconcile" }],
    ["/internal/v2/reconciliation/spend", { domain: "shared", action: "list" }],
    ["/internal/v2/spend/settle", { domain: "shared", action: "owner_settle" }],
    ["/internal/v2/owner/image/credits/grant", { domain: "shared", action: "owner_credit_grant" }],
  ]);
  const route = routes.get(url.pathname);
  if (!route) return null;
  if (request.method !== "POST") return response({ ok: false, error: "method_not_allowed" }, 405);
  if (route.action === "owner_settle" || route.action === "owner_credit_grant") {
    if (!bearerMatches(request, env.OWNER_TOKEN)) {
      return response({ ok: false, error: "owner_unauthorized" }, 401);
    }
    if (!env.DB) return response({ ok: false, error: "d1_binding_missing" }, 503);
    const parsed = await readBody(request);
    if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.status);
    if (route.action === "owner_credit_grant") return grantImageCredits(env.DB, parsed.body);
    return settleV2Spend(env.DB, parsed.body);
  }
  if (!bearerMatches(request, env.GATEWAY_TOKEN)) {
    return response({ ok: false, error: "unauthorized" }, 401);
  }
  if (!env.DB) return response({ ok: false, error: "d1_binding_missing" }, 503);
  const tenantId = request.headers.get("X-Mehr-Tenant") || "";
  if (!validString(tenantId)) return response({ ok: false, error: "invalid_tenant" }, 400);
  const parsed = await readBody(request);
  if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.status);
  const signed = await verifyTenantSignature(request, env, tenantId, url.pathname, parsed.raw);
  if (!signed) return response({ ok: false, error: "invalid_tenant_signature" }, 401);
  const nonce = request.headers.get("X-Mehr-Nonce") || "";
  if (!await consumeTenantNonce(env.DB, tenantId, nonce)) {
    return response({ ok: false, error: "tenant_request_replay" }, 409);
  }
  const body = parsed.body;
  if (route.domain === "shared" && route.action === "list") return listTenantSpend(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "asset") return recordImageAsset(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "get") return getImageJob(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "assets_list") return listImageAssets(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "assets_get") return getImageAsset(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "credits_balance") return getImageCreditBalance(env.DB, tenantId);
  if (route.domain === "hoosha" && route.action === "get") return getHooshaJob(env.DB, tenantId, body);
  if (route.domain === "hoosha" && route.action === "reconcile") return listHooshaJobsForReconciliation(env.DB, tenantId, body);
  if (route.domain === "image" && route.action === "reserve") return reserveImage(env.DB, tenantId, body, env);
  if (route.domain === "image" && route.action === "status") return updateImageStatus(env.DB, tenantId, body);
  if (route.domain === "hoosha" && route.action === "reserve") return reserveHoosha(env.DB, tenantId, body, env);
  return updateHooshaStatus(env.DB, tenantId, body);
}
