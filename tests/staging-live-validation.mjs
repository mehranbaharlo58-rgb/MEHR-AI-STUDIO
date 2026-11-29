import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";

const base = process.env.STAGING_BASE_URL;
const origin = process.env.STAGING_ALLOWED_ORIGIN;
const ownerToken = process.env.MEHR_API_TOKEN;
const probeToken = process.env.LIVE_PROBE_TOKEN;
const database = "mehr-ai-studio-staging-isolated";

for (const [name, value] of Object.entries({ base, origin, ownerToken, probeToken })) {
  if (!value) throw new Error(`Missing required environment variable: ${name}`);
}
const headers = (token, extra = {}) => ({
  Origin: origin,
  Authorization: `Bearer ${token}`,
  "Content-Type": "application/json",
  ...extra,
});
async function call(path, token, body, extra = {}) {
  const response = await fetch(new URL(path, base), {
    method: body === undefined ? "GET" : "POST",
    headers: headers(token, extra),
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
  });
  const data = await response.json().catch(() => ({}));
  return { status: response.status, data, requestId: response.headers.get("x-request-id") };
}
function setTenantLimits(tenantId, dailyRequests, requestsPerMinute) {
  assert.match(tenantId, /^[0-9a-f-]{36}$/i, "unexpected tenant identifier");
  const sql = `UPDATE tenants SET daily_request_quota=${dailyRequests}, requests_per_minute=${requestsPerMinute} WHERE tenant_id='${tenantId}'`;
  execFileSync("wrangler", [
    "d1", "execute", database, "--remote", "--command", sql, "--config", "wrangler.jsonc",
  ], { stdio: "pipe", encoding: "utf8" });
}
async function provision(label) {
  const result = await call("/api/admin/customers", ownerToken, { label });
  assert.equal(result.status, 201, `customer provisioning failed: HTTP ${result.status}`);
  assert.equal(result.data.ok, true);
  assert.match(result.data.tenant?.tenantId || "", /^[0-9a-f-]{36}$/i);
  assert.match(result.data.customerKey || "", /^mehr_[0-9a-f]{64}$/);
  return { tenantId: result.data.tenant.tenantId, key: result.data.customerKey };
}
async function pairedLimitTest(customer, body, expectedError) {
  const requests = await Promise.all([
    call("/api/generate", customer.key, body),
    call("/api/generate", customer.key, body),
  ]);
  const successes = requests.filter(x => x.status === 200 && x.data.ok === true);
  const rejected = requests.filter(x => x.status === 429 && x.data.error === expectedError);
  assert.equal(successes.length, 1, `expected exactly one successful inference; got ${requests.map(x => x.status).join(",")}`);
  assert.equal(rejected.length, 1, `expected ${expectedError}; got ${requests.map(x => x.data.error || x.status).join(",")}`);
  assert.ok(requests.every(x => x.requestId), "missing request correlation identifier");
}

const invalid = await call("/api/readiness", "invalid-staging-credential", undefined);
assert.equal(invalid.status, 401, "invalid owner credential was not rejected");

const ready = await call("/api/readiness", ownerToken, undefined);
assert.equal(ready.status, 200, "valid owner authentication failed");
assert.equal(ready.data.ai_binding_available, true);
assert.equal(ready.data.live_inference_tested, false, "readiness must not claim inference");

const probe = await call("/api/live_probe", ownerToken, {}, { "X-Probe-Token": probeToken });
assert.equal(probe.status, 200, `live probe failed: HTTP ${probe.status} / ${probe.data.error || "unknown"}`);
assert.equal(probe.data.live_inference_tested, true);
assert.equal(probe.data.probe, "passed");

const tenantA = await provision("staging-quota-validation-a");
const tenantB = await provision("staging-rate-validation-b");
setTenantLimits(tenantA.tenantId, 1, 12);
setTenantLimits(tenantB.tenantId, 10, 1);

const promptA = { prompt: "Staging quota smoke test.", tenantId: tenantB.tenantId };
await pairedLimitTest(tenantA, promptA, "quota_exceeded");
await pairedLimitTest(tenantB, { prompt: "Staging rate limit smoke test." }, "rate_limit_exceeded");

console.log(JSON.stringify({
  status: "pass",
  checks: {
    invalid_owner_rejected: true,
    valid_owner_accepted: true,
    readiness_distinguished_from_inference: true,
    live_probe_inference: true,
    customer_credentials_provisioned: 2,
    tenant_id_override_ignored_and_quota_isolated: true,
    durable_daily_quota_enforced: true,
    durable_minute_rate_limit_enforced: true,
    request_ids_present: true,
  },
}));
