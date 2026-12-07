import test from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac, randomUUID } from "node:crypto";

const baseUrl = process.env.MEHR_D1_TEST_URL || "http://127.0.0.1:8787";
const gatewayToken = process.env.GATEWAY_TOKEN;
const ownerToken = process.env.OWNER_TOKEN;
const signingSecret = process.env.TENANT_SIGNING_SECRET;
assert.ok(gatewayToken && gatewayToken.length >= 32, "test GATEWAY_TOKEN is required");
assert.ok(ownerToken && ownerToken.length >= 32, "test OWNER_TOKEN is required");
assert.ok(signingSecret && signingSecret.length >= 32, "test TENANT_SIGNING_SECRET is required");

const tenantA = "ci-tenant-a";
const tenantB = "ci-tenant-b";
const concurrencyTenant = "ci-tenant-concurrency";

function signedHeaders(method, path, tenantId, rawBody, nonce = randomUUID().replaceAll("-", "")) {
  const timestamp = String(Math.floor(Date.now() / 1000));
  const digest = createHash("sha256").update(rawBody).digest("hex");
  const canonical = [method, path, tenantId, timestamp, nonce, digest].join("\n");
  const signature = createHmac("sha256", signingSecret).update(canonical).digest("hex");
  return {
    Authorization: `Bearer ${gatewayToken}`,
    "Content-Type": "application/json",
    "X-Mehr-Tenant": tenantId,
    "X-Mehr-Timestamp": timestamp,
    "X-Mehr-Nonce": nonce,
    "X-Mehr-Signature": signature,
  };
}

async function tenantRequest(path, tenantId, payload, nonce) {
  const rawBody = JSON.stringify(payload);
  return fetch(new URL(path, baseUrl), {
    method: "POST",
    headers: signedHeaders("POST", path, tenantId, rawBody, nonce),
    body: rawBody,
  });
}
async function ownerRequest(path, payload) {
  return fetch(new URL(path, baseUrl), {
    method: "POST",
    headers: {
      Authorization: `Bearer ${ownerToken}`,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(payload),
  });
}
async function json(response) {
  return response.json();
}
async function waitForWorker() {
  let lastError;
  for (let attempt = 0; attempt < 40; attempt += 1) {
    try {
      const response = await fetch(new URL("/internal/health", baseUrl), {
        headers: { Authorization: `Bearer ${gatewayToken}` },
      });
      if (response.ok) return;
      lastError = new Error(`health returned ${response.status}`);
    } catch (error) {
      lastError = error;
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw lastError || new Error("local Worker did not start");
}

await waitForWorker();

test("real local Worker health requires auth and reports migrated v2 schema", async () => {
  const denied = await fetch(new URL("/internal/health", baseUrl));
  assert.equal(denied.status, 401);
  const response = await fetch(new URL("/internal/health", baseUrl), {
    headers: { Authorization: `Bearer ${gatewayToken}` },
  });
  assert.equal(response.status, 200);
  assert.deepEqual(await json(response), {
    ok: true, service: "mehr-d1-staging-gateway", schema: 2, v2_ready: true,
  });
});


test("signed tenant nonce is one-time across v2 requests", async () => {
  const nonce = "a".repeat(32);
  const path = "/internal/v2/image/jobs/get";
  const first = await tenantRequest(path, tenantA, { job_id: "missing-job-for-replay-test" }, nonce);
  assert.equal(first.status, 404);
  const replay = await tenantRequest(path, tenantA, { job_id: "missing-job-for-replay-test" }, nonce);
  assert.equal(replay.status, 409);
  assert.equal((await json(replay)).error, "tenant_request_replay");
});


test("signed tenant nonce is one-time across v1 reserve requests", async () => {
  const nonce = "b".repeat(32);
  const path = "/internal/v1/jobs/reserve";
  const payload = {
    job_id: "ci-v1-replay-job",
    idempotency_key: "ci-v1-replay-idem",
    request_hash: "ci-v1-replay-hash",
    tool: "image.generate",
    provider: "ci-provider",
    model: "ci-model",
    quote_usd_micros: 1000,
  };
  const first = await tenantRequest(path, tenantA, payload, nonce);
  assert.equal(first.status, 201);
  const replay = await tenantRequest(path, tenantA, payload, nonce);
  assert.equal(replay.status, 409);
  assert.equal((await json(replay)).error, "tenant_request_replay");
});

test("owner credit grant is audited and idempotent in local D1", async () => {
  const payload = {
    tenant_id: tenantA, event_key: "ci-owner-grant-a", amount: 20, actor_id: "ci-owner",
  };
  const first = await ownerRequest("/internal/v2/owner/image/credits/grant", payload);
  assert.equal(first.status, 201);
  const replay = await ownerRequest("/internal/v2/owner/image/credits/grant", payload);
  assert.equal(replay.status, 200);
  assert.equal((await json(replay)).reused, true);
});

const imagePayload = {
  job_id: "ci-image-job-001",
  idempotency_key: "ci-image-idem-001",
  request_hash: "ci-image-request-hash-001",
  catalog_model_id: "ci-image-model",
  provider_model_id: "ci-provider-image-model",
  provider_id: "ci-provider",
  prompt: "local integration test image",
  credits_to_reserve: 3,
  quote_id: "ci-image-quote-v1",
  quote_usd_micros: 125000,
  pricing_version: "ci-v1",
  pricing_source: "ci-test-only",
};

test("Image reserve, replay, tenant isolation, asset completion and recovery work against real local D1", async () => {
  const reserve = await tenantRequest("/internal/v2/image/jobs/reserve", tenantA, imagePayload);
  assert.equal(reserve.status, 201);
  const replay = await tenantRequest("/internal/v2/image/jobs/reserve", tenantA, imagePayload);
  assert.equal(replay.status, 200);
  assert.equal((await json(replay)).reused, true);

  const conflict = await tenantRequest("/internal/v2/image/jobs/reserve", tenantA, {
    ...imagePayload, request_hash: "different-request-hash",
  });
  assert.equal(conflict.status, 409);

  const crossTenantRead = await tenantRequest("/internal/v2/image/jobs/get", tenantB, {
    job_id: imagePayload.job_id,
  });
  assert.equal(crossTenantRead.status, 404);

  const running = await tenantRequest("/internal/v2/image/jobs/status", tenantA, {
    job_id: imagePayload.job_id, status: "running",
  });
  assert.equal(running.status, 200);

  const assetBatchPayload = {
    job_id: imagePayload.job_id,
    assets: [
      {
        asset_id: "ci-image-asset-001",
        storage_key: tenantA + "/assets/ci-image-asset-001.webp",
        mime_type: "image/webp",
        byte_size: 2048,
      },
      {
        asset_id: "ci-image-asset-002",
        storage_key: tenantA + "/assets/ci-image-asset-002.png",
        mime_type: "image/png",
        byte_size: 3072,
      },
    ],
  };
  const invalidBatch = {
    ...assetBatchPayload,
    assets: [
      assetBatchPayload.assets[0],
      { ...assetBatchPayload.assets[1], storage_key: "tenant-b/assets/cross-tenant.png" },
    ],
  };
  const rejectedBatch = await tenantRequest("/internal/v2/image/assets/record", tenantA, invalidBatch);
  assert.equal(rejectedBatch.status, 422);
  const stillRunning = await tenantRequest("/internal/v2/image/jobs/get", tenantA, {
    job_id: imagePayload.job_id,
  });
  const stillRunningBody = await json(stillRunning);
  assert.equal(stillRunningBody.job.status, "running");
  assert.equal(stillRunningBody.assets.length, 0);

  const assetBatch = await tenantRequest("/internal/v2/image/assets/record", tenantA, assetBatchPayload);
  assert.equal(assetBatch.status, 201);
  assert.equal((await json(assetBatch)).asset_ids.length, 2);

  const assetReplay = await tenantRequest("/internal/v2/image/assets/record", tenantA, assetBatchPayload);
  assert.equal(assetReplay.status, 200);
  assert.equal((await json(assetReplay)).reused, true);

  const conflictingReplay = await tenantRequest("/internal/v2/image/assets/record", tenantA, {
    ...assetBatchPayload,
    assets: [
      assetBatchPayload.assets[0],
      { ...assetBatchPayload.assets[1], byte_size: 4096 },
    ],
  });
  assert.equal(conflictingReplay.status, 409);

  // A uniqueness conflict after an earlier valid INSERT must roll back the
  // entire D1 batch, not leave the first asset attached to this second job.
  const collisionJob = {
    ...imagePayload,
    job_id: "ci-image-collision-job",
    idempotency_key: "ci-image-collision-idem",
    request_hash: "ci-image-collision-hash",
  };
  const collisionReserve = await tenantRequest(
    "/internal/v2/image/jobs/reserve", tenantA, collisionJob,
  );
  assert.equal(collisionReserve.status, 201);
  const collisionRunning = await tenantRequest("/internal/v2/image/jobs/status", tenantA, {
    job_id: collisionJob.job_id, status: "running",
  });
  assert.equal(collisionRunning.status, 200);
  const collisionBatch = await tenantRequest("/internal/v2/image/assets/record", tenantA, {
    job_id: collisionJob.job_id,
    assets: [
      {
        asset_id: "ci-image-asset-uncommitted",
        storage_key: tenantA + "/assets/ci-image-asset-uncommitted.webp",
        mime_type: "image/webp",
        byte_size: 1024,
      },
      {
        asset_id: "ci-image-asset-001",
        storage_key: tenantA + "/assets/colliding-id.webp",
        mime_type: "image/webp",
        byte_size: 1024,
      },
    ],
  });
  assert.equal(collisionBatch.status, 409);
  const collisionRecovered = await tenantRequest("/internal/v2/image/jobs/get", tenantA, {
    job_id: collisionJob.job_id,
  });
  const collisionRecoveredBody = await json(collisionRecovered);
  assert.equal(collisionRecovered.status, 200);
  assert.equal(collisionRecoveredBody.job.status, "running");
  assert.equal(collisionRecoveredBody.assets.length, 0);

  const markUncertain = await tenantRequest("/internal/v2/image/jobs/status", tenantA, {
    job_id: collisionJob.job_id,
    status: "reconcile_required",
    error_code: "provider_response_uncertain",
  });
  assert.equal(markUncertain.status, 200);
  const finalizeAfterReconcile = await tenantRequest("/internal/v2/image/assets/record", tenantA, {
    job_id: collisionJob.job_id,
    assets: [{
      asset_id: "ci-image-asset-reconciled",
      storage_key: tenantA + "/assets/ci-image-asset-reconciled.webp",
      mime_type: "image/webp",
      byte_size: 1536,
    }],
  });
  assert.equal(finalizeAfterReconcile.status, 201);
  const reconciledJob = await tenantRequest("/internal/v2/image/jobs/get", tenantA, {
    job_id: collisionJob.job_id,
  });
  const reconciledBody = await json(reconciledJob);
  assert.equal(reconciledJob.status, 200);
  assert.equal(reconciledBody.job.status, "succeeded");
  assert.equal(reconciledBody.assets.length, 1);

  const recovered = await tenantRequest("/internal/v2/image/jobs/get", tenantA, {
    job_id: imagePayload.job_id,
  });
  const recoveredBody = await json(recovered);
  assert.equal(recovered.status, 200);
  assert.equal(recoveredBody.job.status, "succeeded");
  assert.equal(recoveredBody.assets.length, 2);
});

test("confirmed Image pre-provider failure returns credits and releases USD reservation", async () => {
  const grant = await ownerRequest("/internal/v2/owner/image/credits/grant", {
    tenant_id: "ci-tenant-image-failure",
    event_key: "ci-image-failure-grant",
    amount: 3,
    actor_id: "ci-owner",
  });
  assert.equal(grant.status, 201);

  const payload = {
    ...imagePayload,
    job_id: "ci-image-failure-job-001",
    idempotency_key: "ci-image-failure-idem-001",
    request_hash: "ci-image-failure-hash-001",
    credits_to_reserve: 3,
  };
  const reserved = await tenantRequest("/internal/v2/image/jobs/reserve", "ci-tenant-image-failure", payload);
  assert.equal(reserved.status, 201);
  const running = await tenantRequest("/internal/v2/image/jobs/status", "ci-tenant-image-failure", {
    job_id: payload.job_id, status: "running",
  });
  assert.equal(running.status, 200);

  const failed = await tenantRequest("/internal/v2/image/jobs/status", "ci-tenant-image-failure", {
    job_id: payload.job_id,
    status: "failed",
    error_code: "ci_pre_provider_failure",
    failure_confirmed: true,
    failure_stage: "pre_provider",
  });
  assert.equal(failed.status, 200);
  assert.equal((await json(failed)).status, "failed");

  const spend = await tenantRequest("/internal/v2/reconciliation/spend", "ci-tenant-image-failure", {
    state: "released", limit: 10,
  });
  assert.equal(spend.status, 200);
  assert.equal((await json(spend)).items.some((item) => item.domain === "image"
    && item.job_id === payload.job_id && item.state === "released"), true);

  const second = await tenantRequest("/internal/v2/image/jobs/reserve", "ci-tenant-image-failure", {
    ...payload,
    job_id: "ci-image-failure-job-002",
    idempotency_key: "ci-image-failure-idem-002",
    request_hash: "ci-image-failure-hash-002",
  });
  assert.equal(second.status, 201, "the failed pre-provider job must restore all three credits");
});

const hooshaPayload = {
  idempotency_key: "ci-hoosha-job-001",
  approval_id: "ci-hoosha-approval-once",
  user_id: "ci-user",
  tool_name: "media.generate",
  request_sha256: "a".repeat(64),
  expected_credits: 4,
  quote_id: "ci-hoosha-quote-v1",
  quote_usd_micros: 100000,
  provider_id: "ci-provider",
  model_id: "ci-media-model",
  pricing_version: "ci-v1",
  pricing_source: "ci-test-only",
};

test("Hoosha approval is consumed once and ambiguous outcome is recoverable", async () => {
  const first = await tenantRequest("/internal/v2/hoosha/jobs/reserve", tenantA, hooshaPayload);
  assert.equal(first.status, 201);
  const firstBody = await json(first);
  assert.equal(firstBody.ok, true);
  assert.equal(firstBody.job_id, hooshaPayload.idempotency_key);
  assert.equal(firstBody.status, "prepared");
  const replay = await tenantRequest("/internal/v2/hoosha/jobs/reserve", tenantA, hooshaPayload);
  assert.equal(replay.status, 200);
  assert.equal((await json(replay)).reused, true);

  const submitting = await tenantRequest("/internal/v2/hoosha/jobs/status", tenantA, {
    idempotency_key: hooshaPayload.idempotency_key, status: "submitting",
  });
  assert.equal(submitting.status, 200);
  const unknown = await tenantRequest("/internal/v2/hoosha/jobs/status", tenantA, {
    idempotency_key: hooshaPayload.idempotency_key, status: "unknown",
  });
  assert.equal(unknown.status, 200);

  const recovered = await tenantRequest("/internal/v2/hoosha/jobs/get", tenantA, {
    idempotency_key: hooshaPayload.idempotency_key,
  });
  assert.equal(recovered.status, 200);
  const recoveredBody = await json(recovered);
  assert.equal(recoveredBody.job.status, "unknown");
  assert.equal(recoveredBody.job.user_id, hooshaPayload.user_id);
  assert.equal(recoveredBody.job.approval_id, hooshaPayload.approval_id);
  assert.equal(recoveredBody.job.request_sha256, hooshaPayload.request_sha256);
});

test("Hoosha duplicate approval causes real D1 batch rollback with no orphan spend reservation", async () => {
  const rejected = await tenantRequest("/internal/v2/hoosha/jobs/reserve", tenantA, {
    ...hooshaPayload,
    idempotency_key: "ci-hoosha-duplicate-approval",
    request_sha256: "b".repeat(64),
  });
  assert.equal(rejected.status, 409);
  const ledger = await tenantRequest("/internal/v2/reconciliation/spend", tenantA, { limit: 100 });
  const items = (await json(ledger)).items;
  assert.equal(items.some((item) => item.domain === "hoosha"
    && item.job_id === "ci-hoosha-duplicate-approval"), false);
});

test("concurrent reservations respect the tenant daily USD ceiling", async () => {
  const requests = Array.from({ length: 6 }, (_, index) => tenantRequest(
    "/internal/v2/hoosha/jobs/reserve",
    concurrencyTenant,
    {
      idempotency_key: `ci-concurrent-job-${index}`,
      approval_id: `ci-concurrent-approval-${index}`,
      user_id: "ci-user",
      tool_name: "media.generate",
      request_sha256: String(index).padStart(64, "0"),
      expected_credits: 1,
      quote_id: "ci-concurrent-quote",
      quote_usd_micros: 1000000,
      provider_id: "ci-provider",
      model_id: "ci-media-model",
      pricing_version: "ci-v1",
      pricing_source: "ci-test-only",
    },
  ));
  const responses = await Promise.all(requests);
  const statuses = responses.map((response) => response.status);
  assert.equal(statuses.filter((status) => status === 201).length, 5);
  assert.equal(statuses.filter((status) => status === 409).length, 1);
});
