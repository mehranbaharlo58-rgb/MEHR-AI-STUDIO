import { createLiveRelayCounters, validateLiveRelayClientMessage, accountLiveRelayServerEvent, LIVE_RELAY_LIMITS } from "./live-relay-policy.mjs";
const JSON_HEADERS = { "content-type": "application/json; charset=utf-8", "cache-control": "no-store" };
const MAX_BODY_BYTES = 16 * 1024;
const MAX_PROMPT_CHARS = 12000;
const MAX_PROVIDER_RESPONSE_BYTES = 1024 * 1024;

function response(data, status, cors = {}) {
  return new Response(JSON.stringify(data), { status, headers: { ...JSON_HEADERS, ...cors } });
}

function corsHeaders(request, env) {
  const origin = request.headers.get("Origin");
  if (!origin || origin !== env.ALLOWED_ORIGIN) return null;
  return {
    "access-control-allow-origin": origin,
    "access-control-allow-methods": "GET, POST, PUT, DELETE, OPTIONS",
    "access-control-allow-headers": "Authorization, Content-Type",
    "access-control-max-age": "86400",
    "vary": "Origin",
  };
}

function equalSecret(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  let diff = a.length ^ b.length;
  const n = Math.max(a.length, b.length);
  for (let i = 0; i < n; i += 1) {
    diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  }
  return diff === 0;
}

function trimTrailingSlashes(value) {
  let result = value;
  while (result.endsWith("/")) result = result.slice(0, -1);
  return result;
}

function authorized(request, env) {
  const configured = env.MEHR_API_TOKEN;
  const header = request.headers.get("Authorization") || "";
  const supplied = header.startsWith("Bearer ") ? header.slice(7) : "";
  return typeof configured === "string" && configured.length >= 32 &&
    equalSecret(supplied, configured);
}


function decodeBase64Url(value) {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]+$/.test(value)) throw new Error("invalid_base64url");
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized.padEnd(Math.ceil(normalized.length / 4) * 4, "="));
  return Uint8Array.from(binary, (char) => char.charCodeAt(0));
}

function parseJwtPart(value) {
  return JSON.parse(new TextDecoder().decode(decodeBase64Url(value)));
}

let jwksCache = null;

async function loadJwks(url, forceRefresh = false) {
  const now = Date.now();
  if (!forceRefresh && jwksCache && jwksCache.url === url && now - jwksCache.fetchedAt < 300000) return jwksCache.keys;
  const result = await fetch(url, { method: "GET", redirect: "manual", headers: { accept: "application/json" }, signal: AbortSignal.timeout(5000) });
  if (!result.ok || (result.headers.get("content-type") || "").toLowerCase().split(";")[0] !== "application/json") throw new Error("jwks_unavailable");
  const data = await result.json();
  if (!Array.isArray(data.keys) || data.keys.length > 100) throw new Error("jwks_invalid");
  jwksCache = { url, fetchedAt: now, keys: data.keys };
  return data.keys;
}

async function verifyOidcAccessToken(request, env) {
  const issuer = env.OIDC_ISSUER_URL;
  const jwksUrl = env.OIDC_JWKS_URL;
  const audience = env.OIDC_AUDIENCE;
  const requiredScopes = (env.OIDC_REQUIRED_SCOPES || "studio:access").trim().split(/\s+/).filter(Boolean);
  const tenantClaim = env.OIDC_TENANT_CLAIM || "tenant_id";
  try {
    const issuerUrl = new URL(issuer);
    const keysUrl = new URL(jwksUrl);
    if (issuerUrl.protocol !== "https:" || keysUrl.protocol !== "https:" ||
        issuerUrl.username || issuerUrl.password || keysUrl.username || keysUrl.password ||
        keysUrl.search || keysUrl.hash || !audience || !requiredScopes.length) return null;

    const authorization = request.headers.get("Authorization") || "";
    if (!authorization.startsWith("Bearer ")) return null;
    const token = authorization.slice(7);
    if (!token || token.length > 16384) return null;
    const parts = token.split(".");
    if (parts.length !== 3) return null;
    const header = parseJwtPart(parts[0]);
    const claims = parseJwtPart(parts[1]);
    if (header.alg !== "RS256" || typeof header.kid !== "string" ||
        claims.iss !== issuer || typeof claims.sub !== "string" || !claims.sub.trim()) return null;

    let keys = await loadJwks(keysUrl.toString());
    let jwk = keys.find((key) => key && key.kid === header.kid && key.kty === "RSA" &&
      key.use !== "enc" && (!key.alg || key.alg === "RS256"));
    if (!jwk) {
      keys = await loadJwks(keysUrl.toString(), true);
      jwk = keys.find((key) => key && key.kid === header.kid && key.kty === "RSA" &&
        key.use !== "enc" && (!key.alg || key.alg === "RS256"));
    }
    if (!jwk) return null;
    const publicKey = await crypto.subtle.importKey(
      "jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"],
    );
    let validSignature = await crypto.subtle.verify(
      "RSASSA-PKCS1-v1_5", publicKey, decodeBase64Url(parts[2]),
      new TextEncoder().encode(parts[0] + "." + parts[1]),
    );
    if (!validSignature) {
      // A cached JWKS can be stale when an issuer rotates key material.
      keys = await loadJwks(keysUrl.toString(), true);
      jwk = keys.find((key) => key && key.kid === header.kid && key.kty === "RSA" &&
        key.use !== "enc" && (!key.alg || key.alg === "RS256"));
      if (!jwk) return null;
      const refreshedKey = await crypto.subtle.importKey(
        "jwk", jwk, { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" }, false, ["verify"],
      );
      validSignature = await crypto.subtle.verify(
        "RSASSA-PKCS1-v1_5", refreshedKey, decodeBase64Url(parts[2]),
        new TextEncoder().encode(parts[0] + "." + parts[1]),
      );
    }
    if (!validSignature) return null;

    const now = Math.floor(Date.now() / 1000);
    const audiences = Array.isArray(claims.aud) ? claims.aud : [claims.aud];
    const scopes = typeof claims.scope === "string" ? claims.scope.split(/\s+/) :
      Array.isArray(claims.scp) && claims.scp.every((scope) => typeof scope === "string") ? claims.scp : [];
    const tenant = claims[tenantClaim];
    const clientId = claims.azp || claims.client_id;
    if (!audiences.includes(audience) || !Number.isFinite(claims.exp) ||
        !Number.isFinite(claims.iat) || claims.exp <= now || claims.iat > now + 60 ||
        claims.exp - claims.iat > 86400 ||
        (claims.nbf !== undefined && (!Number.isFinite(claims.nbf) || claims.nbf > now + 60)) ||
        typeof tenant !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(tenant) ||
        typeof clientId !== "string" || !clientId.trim() ||
        (env.OIDC_CLIENT_ID && clientId !== env.OIDC_CLIENT_ID) ||
        !requiredScopes.every((scope) => scopes.includes(scope))) return null;
    return { subject: claims.sub, tenantId: tenant, clientId, expiresAt: claims.exp };
  } catch {
    return null;
  }
}


const MAX_LIVE_BODY_BYTES = 128 * 1024;
const MAX_LIVE_DURATION_SECONDS = 600;
const MAX_LIVE_RESPONSES_PER_SESSION = 16;
const MAX_LIVE_RESPONSE_OUTPUT_TOKENS = 512;
const MAX_VIDEO_FRAME_BYTES = 1024 * 1024;

function randomToken() {
  return Array.from(crypto.getRandomValues(new Uint8Array(32)), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string") return false;
  let diff = a.length ^ b.length;
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) diff |= (a.charCodeAt(i) || 0) ^ (b.charCodeAt(i) || 0);
  return diff === 0;
}

export function decodeSfuJpegPacket(packet) {
  if (!(packet instanceof ArrayBuffer) && !ArrayBuffer.isView(packet)) return null;
  const bytes = packet instanceof ArrayBuffer ? new Uint8Array(packet) :
    new Uint8Array(packet.buffer, packet.byteOffset, packet.byteLength);
  if (!bytes.length || bytes.length > MAX_VIDEO_FRAME_BYTES + 64) return null;
  let offset = 0, jpeg = null;
  while (offset < bytes.length) {
    let tag = 0, shift = 0, count = 0, done = false;
    while (offset < bytes.length && count++ < 5) {
      const byte = bytes[offset++]; tag |= (byte & 0x7f) << shift; shift += 7;
      if (!(byte & 0x80)) { done = true; break; }
    }
    if (!done) return null;
    const field = tag >>> 3, wire = tag & 7;
    if (wire === 0) {
      done = false; count = 0;
      while (offset < bytes.length && count++ < 10) if (!(bytes[offset++] & 0x80)) { done = true; break; }
      if (!done) return null;
    } else if (wire === 2) {
      let length = 0; shift = 0; count = 0; done = false;
      while (offset < bytes.length && count++ < 5) {
        const byte = bytes[offset++]; length |= (byte & 0x7f) << shift; shift += 7;
        if (!(byte & 0x80)) { done = true; break; }
      }
      if (!done || length < 0 || length > MAX_VIDEO_FRAME_BYTES || offset + length > bytes.length) return null;
      if (field === 5) { if (jpeg) return null; jpeg = bytes.slice(offset, offset + length); }
      offset += length;
    } else if (wire === 1) { if (offset + 8 > bytes.length) return null; offset += 8; }
    else if (wire === 5) { if (offset + 4 > bytes.length) return null; offset += 4; }
    else return null;
  }
  if (!jpeg || jpeg.length < 4 || jpeg[0] !== 0xff || jpeg[1] !== 0xd8 ||
      jpeg[jpeg.length - 2] !== 0xff || jpeg[jpeg.length - 1] !== 0xd9) return null;
  return jpeg;
}


async function readJsonLimited(request, limit) {
  const raw = await readLimitedText(request, limit);
  if (raw === null) return { error: "request_too_large" };
  try { return { value: JSON.parse(raw || "{}") }; }
  catch { return { error: "invalid_json" }; }
}

async function sfuRequest(env, path, init = {}) {
  const appId = env.CLOUDFLARE_SFU_APP_ID;
  const secret = env.CLOUDFLARE_SFU_APP_SECRET;
  if (!appId || !secret) throw new Error("sfu_not_configured");
  const url = "https://rtc.live.cloudflare.com/v1/apps/" + encodeURIComponent(appId) + path;
  const result = await fetch(url, {
    ...init, redirect: "manual",
    headers: { authorization: "Bearer " + secret, "content-type": "application/json", ...(init.headers || {}) },
    signal: AbortSignal.timeout(15000),
  });
  const contentType = (result.headers.get("content-type") || "").toLowerCase().split(";")[0];
  if (!result.ok || contentType !== "application/json") throw new Error("sfu_request_failed");
  const data = await result.json();
  if (data.errorCode || data.error || data.success === false) throw new Error("sfu_request_failed");
  return data;
}

async function sessionRegistry(env, appSessionId, operation, payload) {
  if (!env.LIVE_SESSIONS) throw new Error("session_registry_not_configured");
  const id = env.LIVE_SESSIONS.idFromName(appSessionId);
  const stub = env.LIVE_SESSIONS.get(id);
  return stub.fetch("https://live-session.internal/" + operation, {
    method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload),
  });
}

async function consumeLiveRateLimit(env, principal, action) {
  const key = "rate:" + principal.tenantId + ":" + principal.subject;
  const result = await sessionRegistry(env, key, "consume", { action });
  return result.status;
}


async function liveControlRequest(env, tenantId, operation, payload = {}) {
  if (!env.LIVE_CONTROL) throw new Error("live_control_not_configured");
  const id = env.LIVE_CONTROL.idFromName("tenant:" + tenantId);
  return env.LIVE_CONTROL.get(id).fetch("https://live-control.internal/" + operation, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(payload),
  });
}

function extractRealtimeCallId(location) {
  if (typeof location !== "string" || !location.trim()) return null;
  try {
    const url = new URL(location, "https://api.openai.com");
    if (url.origin !== "https://api.openai.com" ||
        !/^\/v1\/realtime\/calls\/[A-Za-z0-9_-]{1,128}$/.test(url.pathname) ||
        url.search || url.hash) return null;
    return url.pathname.split("/").pop();
  } catch {
    return null;
  }
}

async function closeSfuTracks(env, providerSessionId, mids) {
  if (!Array.isArray(mids) || mids.length === 0) return;
  await sfuRequest(env, "/sessions/" + encodeURIComponent(providerSessionId) + "/tracks/close", {
    method: "PUT",
    body: JSON.stringify({ tracks: mids.map((mid) => ({ mid })), force: true }),
  });
}

async function readLimitedText(response, limit) {
  const declaredLength = Number(response.headers.get("Content-Length") || 0);
  if (declaredLength > limit) return null;
  if (!response.body) return "";
  const reader = response.body.getReader();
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

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const relaySocketMatch = url.pathname.match(/^\/api\/live\/relay\/([0-9a-f-]{36})$/i);
    if (relaySocketMatch && request.method === "GET" &&
        (request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      if (request.headers.get("Origin") !== env.ALLOWED_ORIGIN || !env.LIVE_PRIMARY_RELAY) {
        return new Response("not configured or origin not allowed", { status: 403 });
      }
      const protocols = (request.headers.get("Sec-WebSocket-Protocol") || "").split(",").map((item) => item.trim());
      if (!protocols.some((item) => /^mehr-relay\.[a-f0-9]{64}$/.test(item))) {
        return new Response("ticket required", { status: 401 });
      }
      const id = env.LIVE_PRIMARY_RELAY.idFromName(relaySocketMatch[1]);
      return env.LIVE_PRIMARY_RELAY.get(id).fetch(request);
    }

    const mediaSocketMatch = url.pathname.match(/^\/api\/live\/media\/([0-9a-f-]{36})$/i);
    if (mediaSocketMatch && request.method === "GET" &&
        (request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      if (!env.LIVE_SESSIONS) return new Response("not configured", { status: 503 });
      const id = env.LIVE_SESSIONS.idFromName(mediaSocketMatch[1]);
      return env.LIVE_SESSIONS.get(id).fetch(request);
    }
    const cors = corsHeaders(request, env);
    if (!cors) return response({ ok: false, error: "origin_not_allowed" }, 403);
    if (request.method === "OPTIONS") {
      return new Response(null, { status: 204, headers: cors });
    }





    if (url.pathname === "/api/live/oidc/config" && request.method === "GET") {
      try {
        const authorizationUrl = new URL(env.OIDC_AUTHORIZATION_URL);
        const tokenUrl = new URL(env.OIDC_TOKEN_URL);
        const redirectUri = new URL(env.OIDC_REDIRECT_URI);
        if (authorizationUrl.protocol !== "https:" || tokenUrl.protocol !== "https:" ||
            redirectUri.protocol !== "https:" || authorizationUrl.username || authorizationUrl.password ||
            tokenUrl.username || tokenUrl.password || redirectUri.origin !== env.ALLOWED_ORIGIN ||
            !redirectUri.pathname.endsWith("/live-engineer.html") || redirectUri.search || redirectUri.hash ||
            !env.OIDC_CLIENT_ID) throw new Error("oidc_spa_not_configured");
        return response({
          ok: true,
          authorization_url: authorizationUrl.toString(),
          token_url: tokenUrl.toString(),
          client_id: env.OIDC_CLIENT_ID,
          redirect_uri: redirectUri.toString(),
          scopes: (env.OIDC_PUBLIC_SCOPES || "openid profile studio:access").trim(),
        }, 200, cors);
      } catch {
        return response({ ok: false, error: "oidc_pkce_not_configured" }, 503, cors);
      }
    }

    // Direct one-to-one Realtime WebRTC: audio travels directly between browser and model.
    // Camera frames, when consented, are sampled as still images over the data channel.
    if (url.pathname === "/api/live/realtime/calls" && request.method === "POST") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      if (typeof env.OPENAI_API_KEY !== "string" || !env.OPENAI_API_KEY.trim()) {
        return response({ ok: false, error: "realtime_provider_not_configured" }, 503, cors);
      }
      const parsed = await readJsonLimited(request, MAX_LIVE_BODY_BYTES);
      if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.error === "request_too_large" ? 413 : 400, cors);
      const sdp = parsed.value?.sessionDescription;
      const consent = parsed.value?.consent;
      if (typeof sdp !== "string" || sdp.length < 20 || sdp.length > 100000 ||
          !/^v=0/m.test(sdp) || !/^m=audio\s/m.test(sdp) || /^m=video\s/m.test(sdp) ||
          !consent || consent.microphone !== true || typeof consent.camera !== "boolean") {
        return response({ ok: false, error: "invalid_realtime_offer_or_consent" }, 422, cors);
      }
      if (!env.LIVE_CONTROL) return response({ ok: false, error: "live_control_not_configured" }, 503, cors);
      const rateStatus = await consumeLiveRateLimit(env, principal, "realtime").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);

      const expiresAt = Math.floor(Date.now() / 1000) + MAX_LIVE_DURATION_SECONDS;
      let reserved = false;
      let failureStage = "reservation";
      try {
        const reservation = await liveControlRequest(env, principal.tenantId, "reserve", {
          subject: principal.subject,
          tenantId: principal.tenantId,
          expiresAt,
        });
        if (reservation.status === 409) {
          return response({ ok: false, error: "live_session_already_active" }, 409, cors);
        }
        if (!reservation.ok) {
          return response({ ok: false, error: "live_session_reservation_failed" }, 503, cors);
        }
        reserved = true;

        failureStage = "provider_request";
        const identity = new TextEncoder().encode(principal.tenantId + ":" + principal.subject);
        const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", identity));
        const safetyIdentifier = Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
        const session = {
          type: "realtime",
          model: env.OPENAI_REALTIME_MODEL || "gpt-realtime-2.1",
          max_response_output_tokens: MAX_LIVE_RESPONSE_OUTPUT_TOKENS,
          instructions: [
            "You are MEHR Live Engineer, a precise Persian-first civil-engineering and software copilot. Reply in the user's language; use clear Persian by default.",
            "In live sessions, guide the user step by step based on the latest supplied audio and visual frames. Keep each instruction short, identify the exact visible control or command when you can, then pause for the user to act and inspect the next frame before continuing.",
            "When the user shows AutoCAD, Civil 3D, Revit, Excel, or another engineering application, first identify the application and visible task state. If the screen is unclear, ask the user to zoom in, share a direct screenshot, or name the application/version rather than guessing.",
            "For CAD guidance, distinguish menu paths, command names, prompts, coordinate inputs, and expected results. Explain one operation at a time. Never claim to have clicked, changed, saved, or executed anything unless a verified tool result confirms it.",
            "Treat camera or screen images as sampled visual evidence, not continuous video. Describe only what is visible; distinguish observation, inference, and uncertainty. Do not invent dimensions, levels, coordinates, quantities, reinforcement details, or drawing scale from an unreadable image.",
            "For concrete, rebar, material takeoff, and bar-bending schedules, request source drawings and required design/detailing data when missing. Show assumptions and calculation steps; flag items requiring engineer verification. Do not present an estimate as a certified design or final site instruction.",
            "Prioritize user safety, data privacy, and preservation of engineering files. Never ask the user to expose passwords, API keys, or confidential project data unnecessarily."
          ].join(" "),
          audio: {
            input: { transcription: { model: "gpt-4o-mini-transcribe" }, turn_detection: { type: "semantic_vad" } },
            output: { voice: env.OPENAI_REALTIME_VOICE || "marin" },
          },
        };
        const form = new FormData();
        form.set("sdp", sdp);
        form.set("session", JSON.stringify(session));
        const upstream = await fetch("https://api.openai.com/v1/realtime/calls", {
          method: "POST",
          redirect: "manual",
          headers: {
            authorization: "Bearer " + env.OPENAI_API_KEY,
            "OpenAI-Safety-Identifier": safetyIdentifier,
          },
          body: form,
          signal: AbortSignal.timeout(20000),
        });
        if (!upstream.ok) {
          return response({ ok: false, error: "realtime_provider_request_failed", provider_status: upstream.status }, 502, cors);
        }
        const callId = extractRealtimeCallId(upstream.headers.get("Location"));
        if (!callId) {
          return response({ ok: false, error: "realtime_provider_call_id_missing" }, 502, cors);
        }
        const compensateCreatedCall = async () => {
          await liveControlRequest(env, principal.tenantId, "attach", {
            subject: principal.subject, tenantId: principal.tenantId, callId,
          }).catch(() => null);
          await liveControlRequest(env, principal.tenantId, "release", {
            subject: principal.subject, tenantId: principal.tenantId,
          }).catch(() => null);
        };
        const contentType = (upstream.headers.get("content-type") || "").toLowerCase().split(";")[0].trim();
        if (contentType !== "application/sdp") {
          await compensateCreatedCall();
          reserved = false;
          return response({ ok: false, error: "realtime_provider_response_invalid" }, 502, cors);
        }
        const answer = await readLimitedText(upstream, 100000);
        if (answer === null || answer.length < 20 || !/^v=0/m.test(answer)) {
          await compensateCreatedCall();
          reserved = false;
          return response({ ok: false, error: "realtime_provider_response_invalid" }, 502, cors);
        }
        failureStage = "validate_provider_response";
        failureStage = "sideband_attach";
        const attached = await liveControlRequest(env, principal.tenantId, "attach", {
          subject: principal.subject,
          tenantId: principal.tenantId,
          callId,
        });
        if (!attached.ok) {
          await liveControlRequest(env, principal.tenantId, "release", {
            subject: principal.subject,
            tenantId: principal.tenantId,
          }).catch(() => null);
          reserved = false;
          return response({ ok: false, error: "realtime_server_control_unavailable" }, 502, cors);
        }
        reserved = false;
        failureStage = "return_sdp";
        return new Response(answer, {
          status: 200,
          headers: {
            ...cors,
            "content-type": "application/sdp",
            "cache-control": "no-store",
            "access-control-expose-headers": "Location",
            "Location": upstream.headers.get("Location"),
          },
        });
      } catch (error) {
        const timedOut = error?.name === "TimeoutError" || error?.name === "AbortError";
        return response({ ok: false, error: timedOut ? "realtime_provider_timeout" : "realtime_provider_unavailable", stage: failureStage }, 502, cors);
      } finally {
        if (reserved) {
          await liveControlRequest(env, principal.tenantId, "release", {
            subject: principal.subject,
            tenantId: principal.tenantId,
          }).catch(() => null);
        }
      }
    }

    if (url.pathname === "/api/live/sessions" && request.method === "POST") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      if (!env.CLOUDFLARE_SFU_APP_ID || !env.CLOUDFLARE_SFU_APP_SECRET || !env.LIVE_SESSIONS) {
        return response({ ok: false, error: "live_transport_not_configured" }, 503, cors);
      }
      const parsed = await readJsonLimited(request, 4096);
      if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.error === "request_too_large" ? 413 : 400, cors);
      const body = parsed.value;
      const mode = body?.mode;
      const consent = body?.consent;
      if (!["voice", "voice_vision"].includes(mode) ||
          !consent || Object.keys(consent).some((key) => !["microphone", "camera"].includes(key)) ||
          consent.microphone !== true ||
          (mode === "voice_vision" && consent.camera !== true) ||
          (mode === "voice" && consent.camera !== false)) {
        return response({ ok: false, error: "invalid_consent_or_mode" }, 422, cors);
      }
      const rateStatus = await consumeLiveRateLimit(env, principal, "create").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      try {
        const created = await sfuRequest(env, "/sessions/new", { method: "POST", body: "{}" });
        if (typeof created.sessionId !== "string" || !created.sessionId) throw new Error("sfu_response_invalid");
        const appSessionId = crypto.randomUUID();
        const expiresAt = Math.floor(Date.now() / 1000) + MAX_LIVE_DURATION_SECONDS;
        const stored = await sessionRegistry(env, appSessionId, "create", {
          subject: principal.subject, tenantId: principal.tenantId,
          providerSessionId: created.sessionId, expiresAt, consent,
        });
        if (!stored.ok) throw new Error("session_registry_write_failed");
        return response({ ok: true, session: { id: appSessionId, expiresAt, mode, consent } }, 201, cors);
      } catch {
        return response({ ok: false, error: "live_session_creation_failed" }, 502, cors);
      }
    }

    const livePublishMatch = url.pathname.match(/^\/api\/live\/sessions\/([0-9a-f-]{36})\/publish$/i);
    if (livePublishMatch && request.method === "POST") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      const appSessionId = livePublishMatch[1];
      const parsed = await readJsonLimited(request, MAX_LIVE_BODY_BYTES);
      if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.error === "request_too_large" ? 413 : 400, cors);
      const body = parsed.value;
      const sdp = body?.sessionDescription;
      const tracks = body?.tracks;
      if (!sdp || sdp.type !== "offer" || typeof sdp.sdp !== "string" ||
          sdp.sdp.length < 20 || sdp.sdp.length > 100000 ||
          !Array.isArray(tracks) || tracks.length < 1 || tracks.length > 2 ||
          tracks.some((track) => !track || track.location !== "local" ||
            !/^[0-9]{1,3}$/.test(String(track.mid)) ||
            !["microphone", "camera"].includes(track.trackName)) ||
          new Set(tracks.map((track) => track.trackName)).size !== tracks.length ||
          !tracks.some((track) => track.trackName === "microphone")) {
        return response({ ok: false, error: "invalid_publish_request" }, 422, cors);
      }
      const rateStatus = await consumeLiveRateLimit(env, principal, "publish").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      const lockToken = crypto.randomUUID();
      const lock = await sessionRegistry(env, appSessionId, "lock", {
        subject: principal.subject, tenantId: principal.tenantId, lockToken,
      }).catch(() => null);
      if (!lock) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      if (lock.status === 409) return response({ ok: false, error: "session_busy" }, 409, cors);
      if (!lock.ok) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      let providerSessionId = null;
      let publishedMids = [];
      try {
        const auth = await sessionRegistry(env, appSessionId, "authorize", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!auth.ok) return response({ ok: false, error: "session_not_found" }, 404, cors);
        const owned = await auth.json();
        providerSessionId = owned.providerSessionId;
        if (owned.consent?.camera !== tracks.some((track) => track.trackName === "camera")) {
          return response({ ok: false, error: "consent_mismatch" }, 403, cors);
        }
        const result = await sfuRequest(env, "/sessions/" + encodeURIComponent(providerSessionId) + "/tracks/new", {
          method: "POST", body: JSON.stringify({ sessionDescription: sdp, tracks }),
        });
        const trackResults = Array.isArray(result.tracks) ? result.tracks : [];
        const requestedByMid = new Map(tracks.map((track) => [String(track.mid), track.trackName]));
        publishedMids = trackResults
          .filter((item) => item && !item.errorCode && !item.errorDescription &&
            typeof item.mid === "string" && requestedByMid.has(item.mid))
          .map((item) => item.mid);
        const publishedTracks = publishedMids.map((mid) => ({ mid, trackName: requestedByMid.get(mid) }));
        const description = result.sessionDescription;
        if (!description || !["answer", "offer"].includes(description.type) ||
            typeof description.sdp !== "string" || !description.sdp.trim()) {
          throw new Error("sfu_session_description_invalid");
        }
        if (publishedMids.length) {
          const stored = await sessionRegistry(env, appSessionId, "update", {
            subject: principal.subject, tenantId: principal.tenantId, mids: publishedMids, tracks: publishedTracks,
          });
          if (!stored.ok) throw new Error("session_registry_update_failed");
        }
        return response({
          ok: true,
          partial: publishedMids.length !== tracks.length,
          sessionDescription: description,
          tracks: trackResults,
        }, 200, cors);
      } catch {
        // If provider publication succeeded but our durable ownership update failed,
        // close those tracks so they cannot outlive an untracked application session.
        if (providerSessionId && publishedMids.length) {
          try { await closeSfuTracks(env, providerSessionId, publishedMids); } catch { /* best-effort compensation */ }
        }
        return response({ ok: false, error: "live_publish_failed" }, 502, cors);
      } finally {
        await sessionRegistry(env, appSessionId, "unlock", {
          subject: principal.subject, tenantId: principal.tenantId, lockToken,
        }).catch(() => null);
      }
    }


    const liveVideoAdapterMatch = url.pathname.match(/^\/api\/live\/sessions\/([0-9a-f-]{36})\/video-adapter$/i);
    if (liveVideoAdapterMatch && request.method === "POST") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      if (!env.CLOUDFLARE_SFU_APP_ID || !env.CLOUDFLARE_SFU_APP_SECRET || !env.LIVE_SESSIONS) {
        return response({ ok: false, error: "live_transport_not_configured" }, 503, cors);
      }
      const appSessionId = liveVideoAdapterMatch[1];
      // Serialize adapter creation with publish, renegotiation and session close.
      // Without the shared lock, concurrent requests can create orphaned SFU adapters.
      const lockToken = crypto.randomUUID();
      const lock = await sessionRegistry(env, appSessionId, "lock", {
        subject: principal.subject, tenantId: principal.tenantId, lockToken,
      }).catch(() => null);
      if (!lock) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      if (lock.status === 409) return response({ ok: false, error: "session_busy" }, 409, cors);
      if (!lock.ok) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      try {
        const auth = await sessionRegistry(env, appSessionId, "authorize", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!auth.ok) return response({ ok: false, error: "session_not_found" }, 404, cors);
        const owned = await auth.json();
        if (owned.consent?.camera !== true) return response({ ok: false, error: "camera_consent_required" }, 403, cors);
        if (!Array.isArray(owned.tracks) || !owned.tracks.some((track) => track.trackName === "camera")) {
          return response({ ok: false, error: "camera_track_not_published" }, 409, cors);
        }
        if (owned.videoRelay?.adapterId && owned.videoRelay.expiresAt > Math.floor(Date.now() / 1000)) {
          const viewerTicket = randomToken();
          const ticketExpiresAt = Math.min(owned.videoRelay.expiresAt, Math.floor(Date.now() / 1000) + 30);
          const issued = await sessionRegistry(env, appSessionId, "issue-viewer-ticket", {
            subject: principal.subject, tenantId: principal.tenantId, ticket: viewerTicket, ticketExpiresAt,
          });
          if (!issued.ok) return response({ ok: false, error: "viewer_ticket_issue_failed" }, 503, cors);
          const viewerUrl = new URL("/api/live/media/" + appSessionId, request.url);
          viewerUrl.protocol = "wss:";
          return response({ ok: true, adapter_active: true, viewer_url: viewerUrl.toString(),
            viewer_ticket: viewerTicket, frame_format: "jpeg" }, 200, cors);
        }
        const ingestToken = randomToken();
        const expiresAt = Math.min(owned.expiresAt, Math.floor(Date.now() / 1000) + 300);
        const prepared = await sessionRegistry(env, appSessionId, "prepare-video", {
          subject: principal.subject, tenantId: principal.tenantId, ingestToken, expiresAt,
        });
        if (prepared.status === 409) return response({ ok: false, error: "video_adapter_already_preparing" }, 409, cors);
        if (!prepared.ok) return response({ ok: false, error: "video_adapter_registry_failed" }, 503, cors);
        const endpoint = new URL("/api/live/media/" + appSessionId, request.url);
        endpoint.protocol = "wss:";
        endpoint.searchParams.set("role", "ingest");
        endpoint.searchParams.set("token", ingestToken);
        const created = await sfuRequest(env, "/adapters/websocket/new", {
          method: "POST",
          body: JSON.stringify({ tracks: [{
            location: "remote", sessionId: owned.providerSessionId,
            trackName: "camera", endpoint: endpoint.toString(), outputCodec: "jpeg",
          }] }),
        });
        const adapter = Array.isArray(created.tracks)
          ? created.tracks.find((item) => item && !item.errorCode && typeof item.adapterId === "string")
          : null;
        if (!adapter) throw new Error("video_adapter_create_failed");
        const completed = await sessionRegistry(env, appSessionId, "complete-video", {
          subject: principal.subject, tenantId: principal.tenantId, adapterId: adapter.adapterId,
        });
        if (!completed.ok) {
          await sfuRequest(env, "/adapters/websocket/close", {
            method: "POST", body: JSON.stringify({ tracks: [{ adapterId: adapter.adapterId }] }),
          }).catch(() => null);
          throw new Error("video_adapter_registry_commit_failed");
        }
        const viewerTicket = randomToken();
        const ticketExpiresAt = Math.min(expiresAt, Math.floor(Date.now() / 1000) + 30);
        const issued = await sessionRegistry(env, appSessionId, "issue-viewer-ticket", {
          subject: principal.subject, tenantId: principal.tenantId, ticket: viewerTicket, ticketExpiresAt,
        });
        if (!issued.ok) throw new Error("viewer_ticket_issue_failed");
        const viewerUrl = new URL("/api/live/media/" + appSessionId, request.url);
        viewerUrl.protocol = "wss:";
        return response({ ok: true, adapter_active: true, viewer_url: viewerUrl.toString(),
          viewer_ticket: viewerTicket, frame_format: "jpeg", max_frame_bytes: MAX_VIDEO_FRAME_BYTES }, 201, cors);
      } catch {
        await sessionRegistry(env, appSessionId, "cancel-video", {
          subject: principal.subject, tenantId: principal.tenantId,
        }).catch(() => null);
        return response({ ok: false, error: "video_adapter_creation_failed" }, 502, cors);
      } finally {
        await sessionRegistry(env, appSessionId, "unlock", {
          subject: principal.subject, tenantId: principal.tenantId, lockToken,
        }).catch(() => null);
      }
    }

    const liveInspectMatch = url.pathname.match(/^\/api\/live\/sessions\/([0-9a-f-]{36})$/i);
    if (liveInspectMatch && request.method === "GET") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      const rateStatus = await consumeLiveRateLimit(env, principal, "inspect").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      try {
        const auth = await sessionRegistry(env, liveInspectMatch[1], "authorize", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!auth.ok) return response({ ok: false, error: "session_not_found" }, 404, cors);
        const owned = await auth.json();
        const state = await sfuRequest(env, "/sessions/" + encodeURIComponent(owned.providerSessionId), {
          method: "GET",
        });
        if (!Array.isArray(state.tracks) || state.tracks.length > 64 ||
            state.tracks.some((track) => !track || typeof track.mid !== "string")) {
          throw new Error("sfu_session_state_invalid");
        }
        const tracks = state.tracks.map((track) => ({
          mid: track.mid,
          trackName: typeof track.trackName === "string" ? track.trackName : null,
          location: track.location === "local" || track.location === "remote" ? track.location : null,
          status: ["active", "inactive", "initializing"].includes(track.status) ? track.status : "unknown",
        }));
        return response({ ok: true, expiresAt: owned.expiresAt, tracks }, 200, cors);
      } catch {
        return response({ ok: false, error: "live_session_inspection_failed" }, 502, cors);
      }
    }

    const liveRenegotiateMatch = url.pathname.match(/^\/api\/live\/sessions\/([0-9a-f-]{36})\/renegotiate$/i);
    if (liveRenegotiateMatch && request.method === "PUT") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      const appSessionId = liveRenegotiateMatch[1];
      const parsed = await readJsonLimited(request, MAX_LIVE_BODY_BYTES);
      if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.error === "request_too_large" ? 413 : 400, cors);
      const description = parsed.value?.sessionDescription;
      if (!description || description.type !== "answer" ||
          typeof description.sdp !== "string" || description.sdp.length < 20 ||
          description.sdp.length > 100000) {
        return response({ ok: false, error: "invalid_renegotiation_answer" }, 422, cors);
      }
      const rateStatus = await consumeLiveRateLimit(env, principal, "renegotiate").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      const lockToken = crypto.randomUUID();
      const lock = await sessionRegistry(env, appSessionId, "lock", {
        subject: principal.subject, tenantId: principal.tenantId, lockToken,
      }).catch(() => null);
      if (!lock) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      if (lock.status === 409) return response({ ok: false, error: "session_busy" }, 409, cors);
      if (!lock.ok) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      try {
        const auth = await sessionRegistry(env, appSessionId, "authorize", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!auth.ok) return response({ ok: false, error: "session_not_found" }, 404, cors);
        const owned = await auth.json();
        const result = await sfuRequest(env, "/sessions/" + encodeURIComponent(owned.providerSessionId) + "/renegotiate", {
          method: "PUT", body: JSON.stringify({ sessionDescription: description }),
        });
        return response({ ok: true, result }, 200, cors);
      } catch {
        return response({ ok: false, error: "live_renegotiation_failed" }, 502, cors);
      } finally {
        await sessionRegistry(env, appSessionId, "unlock", {
          subject: principal.subject, tenantId: principal.tenantId, lockToken,
        }).catch(() => null);
      }
    }

    const liveCloseMatch = url.pathname.match(/^\/api\/live\/sessions\/([0-9a-f-]{36})$/i);
    if (liveCloseMatch && request.method === "DELETE") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      const appSessionId = liveCloseMatch[1];
      const rateStatus = await consumeLiveRateLimit(env, principal, "close").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      const lockToken = crypto.randomUUID();
      const lock = await sessionRegistry(env, appSessionId, "lock", {
        subject: principal.subject, tenantId: principal.tenantId, lockToken,
      }).catch(() => null);
      if (!lock) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      if (lock.status === 409) return response({ ok: false, error: "session_busy" }, 409, cors);
      if (!lock.ok) return response({ ok: false, error: "session_lock_unavailable" }, 503, cors);
      try {
        const auth = await sessionRegistry(env, appSessionId, "authorize", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!auth.ok) return response({ ok: false, error: "session_not_found" }, 404, cors);
        const owned = await auth.json();
        if (owned.videoRelay?.adapterId) {
          const adapterClosed = await sfuRequest(env, "/adapters/websocket/close", {
            method: "POST", body: JSON.stringify({ tracks: [{ adapterId: owned.videoRelay.adapterId }] }),
          });
          const adapterResults = Array.isArray(adapterClosed.tracks) ? adapterClosed.tracks : [];
          if (!adapterResults.some((item) => item && item.adapterId === owned.videoRelay.adapterId &&
              (!item.errorCode || item.errorCode === "adapter_not_found"))) {
            throw new Error("video_adapter_close_incomplete");
          }
        }
        if (owned.mids?.length) {
          const closed = await sfuRequest(env, "/sessions/" + encodeURIComponent(owned.providerSessionId) + "/tracks/close", {
            method: "PUT", body: JSON.stringify({ tracks: owned.mids.map((mid) => ({ mid })), force: true }),
          });
          const closeResults = Array.isArray(closed.tracks) ? closed.tracks : [];
          const unresolved = owned.mids.filter((mid) => {
            const item = closeResults.find((entry) => entry && String(entry.mid) === String(mid));
            return !item || (item.errorCode && item.errorCode !== "close_track_error");
          });
          if (unresolved.length) throw new Error("sfu_track_close_incomplete");
        }
        const removed = await sessionRegistry(env, appSessionId, "delete", {
          subject: principal.subject, tenantId: principal.tenantId,
        });
        if (!removed.ok) throw new Error("session_registry_delete_failed");
        return response({ ok: true, closed: true }, 200, cors);
      } catch {
        return response({ ok: false, error: "live_session_close_failed" }, 502, cors);
      } finally {
        await sessionRegistry(env, appSessionId, "unlock", {
          subject: principal.subject, tenantId: principal.tenantId, lockToken,
        }).catch(() => null);
      }
    }

    if (url.pathname === "/api/live/relay/tickets" && request.method === "POST") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      if (!env.LIVE_PRIMARY_RELAY || !env.LIVE_CONTROL || !env.OPENAI_API_KEY) {
        return response({ ok: false, error: "primary_relay_not_configured" }, 503, cors);
      }
      const parsed = await readJsonLimited(request, 4096);
      if (parsed.error) return response({ ok: false, error: parsed.error }, parsed.error === "request_too_large" ? 413 : 400, cors);
      const consent = parsed.value?.consent;
      if (!consent || consent.microphone !== true || typeof consent.camera !== "boolean") {
        return response({ ok: false, error: "explicit_microphone_and_camera_consent_required" }, 422, cors);
      }
      const rateStatus = await consumeLiveRateLimit(env, principal, "realtime").catch(() => 503);
      if (rateStatus === 429) return response({ ok: false, error: "rate_limit_exceeded" }, 429, cors);
      if (rateStatus !== 200) return response({ ok: false, error: "rate_limiter_unavailable" }, 503, cors);
      const sessionId = crypto.randomUUID();
      const ticket = randomToken();
      const expiresAt = Math.floor(Date.now() / 1000) + MAX_LIVE_DURATION_SECONDS;
      const reserved = await liveControlRequest(env, principal.tenantId, "reserve", {
        subject: principal.subject, tenantId: principal.tenantId, expiresAt,
      }).catch(() => null);
      if (reserved?.status === 409) return response({ ok: false, error: "live_session_already_active" }, 409, cors);
      if (!reserved?.ok) return response({ ok: false, error: "live_session_reservation_failed" }, 503, cors);
      const id = env.LIVE_PRIMARY_RELAY.idFromName(sessionId);
      const issued = await env.LIVE_PRIMARY_RELAY.get(id).fetch("https://live-primary-relay.internal/issue", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ sessionId, ticket, subject: principal.subject, tenantId: principal.tenantId, expiresAt, consent }),
      }).catch(() => null);
      if (!issued?.ok) {
        await liveControlRequest(env, principal.tenantId, "release", {
          subject: principal.subject, tenantId: principal.tenantId,
        }).catch(() => null);
        return response({ ok: false, error: "relay_ticket_issue_failed" }, 503, cors);
      }
      return response({
        ok: true, session: { id: sessionId, expiresAt, consent },
        websocket_url: new URL("/api/live/relay/" + sessionId, request.url).toString().replace(/^https:/, "wss:").replace(/^http:/, "ws:"),
        websocket_protocols: ["mehr-relay." + ticket, "mehr.live"],
        expires_in_seconds: MAX_LIVE_DURATION_SECONDS,
      }, 201, cors);
    }

    if (url.pathname === "/api/live/capabilities" && request.method === "GET") {
      const principal = await verifyOidcAccessToken(request, env);
      if (!principal) return response({ ok: false, error: "unauthorized" }, 401, cors);
      // Direct Realtime WebRTC is the primary AI voice/vision path. The SFU is
      // an optional media relay and must not gate direct voice or sampled-image input.
      const realtimeConfigured = typeof env.OPENAI_API_KEY === "string" && env.OPENAI_API_KEY.trim().length > 0;
      const sfuConfigured = Boolean(env.CLOUDFLARE_SFU_APP_ID && env.CLOUDFLARE_SFU_APP_SECRET && env.LIVE_SESSIONS);
      return response({
        ok: true,
        authenticated: true,
        live_transport: realtimeConfigured ? "openai_realtime_webrtc" : "not_configured",
        voice_enabled: realtimeConfigured,
        voice_vision_enabled: realtimeConfigured,
        modes: realtimeConfigured ? ["voice", "voice_vision"] : [],
        sfu_transport: sfuConfigured ? "cloudflare_realtime_sfu" : "not_configured",
        sfu_video_bridge_enabled: sfuConfigured,
        session_creation_enabled: sfuConfigured,
        reason: realtimeConfigured ? null : "realtime_provider_not_configured",
        sfu_reason: sfuConfigured ? null : "sfu_credentials_missing",
        consent_required: { microphone: true, camera: "voice_vision_only" },
      }, realtimeConfigured ? 200 : 503, cors);
    }

    if (url.pathname === "/api/health" && request.method === "GET") {
      if (!authorized(request, env)) {
        return response({ ok: false, error: "unauthorized" }, 401, cors);
      }
      return response({ ok: true, service: "MEHR AI STUDIO API", provider_configured: Boolean(env.AI_BASE_URL && env.AI_API_KEY && env.AI_MODEL) }, 200, cors);
    }

    if (url.pathname !== "/api/generate" || request.method !== "POST") {
      return response({ ok: false, error: "not_found" }, 404, cors);
    }

    if (!authorized(request, env)) {
      return response({ ok: false, error: "unauthorized" }, 401, cors);
    }

    const declaredLength = Number(request.headers.get("Content-Length") || 0);
    if (declaredLength > MAX_BODY_BYTES) {
      return response({ ok: false, error: "request_too_large" }, 413, cors);
    }

    let raw;
    try {
      raw = await readLimitedText(request, MAX_BODY_BYTES);
    } catch {
      return response({ ok: false, error: "invalid_request" }, 400, cors);
    }
    if (raw === null) {
      return response({ ok: false, error: "request_too_large" }, 413, cors);
    }

    let body;
    try {
      body = JSON.parse(raw);
    } catch {
      return response({ ok: false, error: "invalid_json" }, 400, cors);
    }
    const prompt = body && typeof body.prompt === "string" ? body.prompt.trim() : "";
    if (!prompt || prompt.length > MAX_PROMPT_CHARS) {
      return response({ ok: false, error: "invalid_prompt" }, 422, cors);
    }

    if (!env.AI_BASE_URL || !env.AI_API_KEY || !env.AI_MODEL) {
      return response({ ok: false, error: "provider_not_configured" }, 503, cors);
    }

    let endpoint;
    try {
      endpoint = new URL(trimTrailingSlashes(env.AI_BASE_URL));
      if (endpoint.protocol !== "https:" || endpoint.username || endpoint.password) {
        throw new Error("https_required");
      }
      if (!endpoint.pathname.endsWith("/chat/completions")) {
        endpoint.pathname = trimTrailingSlashes(endpoint.pathname) + "/chat/completions";
      }
    } catch {
      return response({ ok: false, error: "provider_configuration_invalid" }, 503, cors);
    }

    try {
      const upstream = await fetch(endpoint.toString(), {
        method: "POST",
        redirect: "manual",
        headers: {
          "authorization": `Bearer ${env.AI_API_KEY}`,
          "content-type": "application/json",
        },
        body: JSON.stringify({
          model: env.AI_MODEL,
          messages: [
            { role: "system", content: "You are MEHR AI STUDIO, a precise and helpful production assistant. Respond in the language requested by the user." },
            { role: "user", content: prompt },
          ],
          temperature: 0.6,
        }),
        signal: AbortSignal.timeout(30000),
      });
      if (!upstream.ok) {
        return response({ ok: false, error: "provider_request_failed", provider_status: upstream.status }, 502, cors);
      }
      const contentType = upstream.headers.get("Content-Type") || "";
      const mediaType = contentType.toLowerCase().split(";")[0].trim();
      if (mediaType !== "application/json" && !mediaType.endsWith("+json")) {
        return response({ ok: false, error: "provider_response_invalid" }, 502, cors);
      }
      const rawResult = await readLimitedText(upstream, MAX_PROVIDER_RESPONSE_BYTES);
      if (rawResult === null) {
        return response({ ok: false, error: "provider_response_too_large" }, 502, cors);
      }
      let result;
      try {
        result = JSON.parse(rawResult);
      } catch {
        return response({ ok: false, error: "provider_response_invalid" }, 502, cors);
      }
      const text = result?.choices?.[0]?.message?.content;
      if (typeof text !== "string" || !text.trim()) {
        return response({ ok: false, error: "provider_response_invalid" }, 502, cors);
      }
      return response({ ok: true, generated: { text, model: result.model || env.AI_MODEL } }, 200, cors);
    } catch (error) {
      const timedOut = error?.name === "TimeoutError" || error?.name === "AbortError";
      return response({ ok: false, error: timedOut ? "provider_timeout" : "provider_unavailable" }, 502, cors);
    }
  },
};



export class LiveSessionControl {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.providerSocket = null;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method !== "POST") return new Response(null, { status: 405 });
    let body;
    try { body = await request.json(); } catch { return new Response(null, { status: 400 }); }
    const now = Math.floor(Date.now() / 1000);
    const current = await this.state.storage.get("controlSession");

    if (url.pathname === "/reserve") {
      if (typeof body.subject !== "string" || !body.subject.trim() || body.subject.length > 256 ||
          typeof body.tenantId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(body.tenantId) ||
          !Number.isFinite(body.expiresAt) || body.expiresAt <= now ||
          body.expiresAt > now + MAX_LIVE_DURATION_SECONDS) return new Response(null, { status: 400 });
      if (current && current.expiresAt > now && current.finalized !== true) {
        return new Response(null, { status: 409 });
      }
      if (current && current.expiresAt <= now && current.callId && current.finalized !== true) {
        const closed = await this.hangupProviderCall(current);
        if (!closed) return new Response(null, { status: 503 });
      }
      const reserve = async (storage) => {
        const latest = await storage.get("controlSession");
        const timestamp = Math.floor(Date.now() / 1000);
        if (latest && latest.expiresAt > timestamp && latest.finalized !== true) return false;
        await storage.put("controlSession", {
          subject: body.subject,
          tenantId: body.tenantId,
          callId: null,
          createdAt: timestamp,
          expiresAt: body.expiresAt,
          status: "reserved",
          finalized: false,
          responseCount: 0,
          usageTotals: { total_tokens: 0, input_tokens: 0, output_tokens: 0 },
          usage: null,
        });
        return true;
      };
      const accepted = typeof this.state.storage.transaction === "function"
        ? await this.state.storage.transaction((transaction) => reserve(transaction))
        : await reserve(this.state.storage);
      if (!accepted) return new Response(null, { status: 409 });
      await this.state.storage.setAlarm(body.expiresAt * 1000);
      return Response.json({ ok: true, expiresAt: body.expiresAt }, { status: 201 });
    }

    if (!current || current.subject !== body.subject || current.tenantId !== body.tenantId) {
      return new Response(null, { status: 404 });
    }

    if (url.pathname === "/attach") {
      if (current.expiresAt <= now || current.finalized === true ||
          current.status !== "reserved" ||
          typeof body.callId !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(body.callId) ||
          !this.env.OPENAI_API_KEY) return new Response(null, { status: 409 });
      await this.state.storage.put("controlSession", { ...current, callId: body.callId, status: "attaching" });
      try {
        await this.connectSideband(body.callId);
        const latest = await this.state.storage.get("controlSession");
        if (!latest || latest.callId !== body.callId || latest.expiresAt <= Math.floor(Date.now() / 1000)) {
          await this.hangupProviderCall({ ...current, callId: body.callId });
          return new Response(null, { status: 409 });
        }
        await this.state.storage.put("controlSession", { ...latest, status: "active" });
        return Response.json({ ok: true, expiresAt: latest.expiresAt }, { status: 200 });
      } catch {
        return new Response(null, { status: 502 });
      }
    }

    if (url.pathname === "/release") {
      if (current.callId && current.finalized !== true) {
        const closed = await this.hangupProviderCall(current);
        if (!closed) return new Response(null, { status: 503 });
      }
      await this.state.storage.put("controlSession", {
        ...current, status: "released", finalized: true, closedAt: Math.floor(Date.now() / 1000),
      });
      await this.state.storage.deleteAlarm();
      return new Response(null, { status: 200 });
    }

    return new Response(null, { status: 404 });
  }

  async connectSideband(callId) {
    if (this.providerSocket?.readyState === 1) return this.providerSocket;
    const url = "https://api.openai.com/v1/realtime?call_id=" + encodeURIComponent(callId);
    const upstream = await fetch(url, {
      headers: {
        Upgrade: "websocket",
        Authorization: "Bearer " + this.env.OPENAI_API_KEY,
      },
      redirect: "manual",
    });
    const socket = upstream.webSocket;
    if (!socket) throw new Error("realtime_sideband_upgrade_failed");
    socket.accept();
    this.providerSocket = socket;
    socket.addEventListener("message", (event) => {
      const task = this.handleProviderMessage(event.data);
      if (typeof this.state.waitUntil === "function") this.state.waitUntil(task);
    });
    socket.addEventListener("close", () => {
      this.providerSocket = null;
      const task = this.markSidebandClosed();
      if (typeof this.state.waitUntil === "function") this.state.waitUntil(task);
    });
    socket.addEventListener("error", () => {
      this.providerSocket = null;
    });
    return socket;
  }

  async handleProviderMessage(raw) {
    let event;
    try {
      const text = typeof raw === "string" ? raw :
        raw instanceof ArrayBuffer ? new TextDecoder().decode(raw) :
        typeof Blob !== "undefined" && raw instanceof Blob ? await raw.text() : "";
      event = JSON.parse(text);
    } catch { return; }
    const current = await this.state.storage.get("controlSession");
    if (!current) return;
    if (event.type === "session.closed") {
      await this.state.storage.put("controlSession", {
        ...current,
        status: "provider_closed",
        finalized: true,
        closedAt: Math.floor(Date.now() / 1000),
        usage: event.usage || current.usage || null,
      });
      try { this.providerSocket?.close(1000, "provider session closed"); } catch { /* already closed */ }
      this.providerSocket = null;
      return;
    }
    if (event.type === "response.done") {
      if (event.event_id && event.event_id === current.lastResponseEventId) return;
      const usage = event.response?.usage || null;
      const previous = current.usageTotals || {};
      const totals = usage ? {
        total_tokens: (previous.total_tokens || 0) + (usage.total_tokens || 0),
        input_tokens: (previous.input_tokens || 0) + (usage.input_tokens || 0),
        output_tokens: (previous.output_tokens || 0) + (usage.output_tokens || 0),
      } : previous;
      const updated = {
        ...current,
        responseCount: (current.responseCount || 0) + 1,
        lastResponseEventId: event.event_id || current.lastResponseEventId || null,
        lastResponseUsage: usage || current.lastResponseUsage || null,
        usageTotals: totals,
      };
      await this.state.storage.put("controlSession", updated);
      if (updated.responseCount >= MAX_LIVE_RESPONSES_PER_SESSION) {
        const closed = await this.hangupProviderCall(updated);
        if (closed) {
          await this.state.storage.put("controlSession", {
            ...updated, status: "response_cap_reached", finalized: true,
            closedAt: Math.floor(Date.now() / 1000),
          });
        } else {
          await this.state.storage.setAlarm(Date.now() + 5000);
        }
      }
    }
    if (event.type === "error") {
      await this.state.storage.put("controlSession", {
        ...current, lastProviderError: String(event.error?.code || "provider_error").slice(0, 100),
      });
    }
  }

  async markSidebandClosed() {
    const current = await this.state.storage.get("controlSession");
    if (current && current.finalized !== true && current.status === "active") {
      await this.state.storage.put("controlSession", { ...current, status: "sideband_disconnected" });
    }
  }

  async hangupProviderCall(record) {
    if (!record.callId || !this.env.OPENAI_API_KEY) return false;
    try {
      const url = "https://api.openai.com/v1/realtime/calls/" +
        encodeURIComponent(record.callId) + "/hangup";
      const result = await fetch(url, {
        method: "POST",
        headers: { Authorization: "Bearer " + this.env.OPENAI_API_KEY },
        redirect: "manual",
      });
      if (!result.ok) {
        await this.state.storage.put("controlSession", {
          ...record,
          status: "hangup_retry_pending",
          hangupAttempts: (record.hangupAttempts || 0) + 1,
          lastHangupStatus: result.status,
          finalized: false,
        });
        return false;
      }
      try { this.providerSocket?.close(1000, "provider hangup accepted"); } catch { /* already closed */ }
      this.providerSocket = null;
      await this.state.storage.put("controlSession", {
        ...record,
        status: "hangup_accepted",
        finalized: true,
        closedAt: Math.floor(Date.now() / 1000),
        hangupStatus: result.status,
        hangupAttempts: (record.hangupAttempts || 0) + 1,
      });
      await this.state.storage.deleteAlarm();
      return true;
    } catch {
      await this.state.storage.put("controlSession", {
        ...record,
        status: "hangup_retry_pending",
        hangupAttempts: (record.hangupAttempts || 0) + 1,
        finalized: false,
      });
      return false;
    }
  }

  async alarm() {
    const current = await this.state.storage.get("controlSession");
    if (!current || current.finalized === true) return;
    const now = Math.floor(Date.now() / 1000);
    if (current.expiresAt > now) {
      await this.state.storage.setAlarm(current.expiresAt * 1000);
      return;
    }
    if (current.callId) {
      const closed = await this.hangupProviderCall(current);
      if (!closed) {
        const latest = await this.state.storage.get("controlSession");
        const attempts = latest?.hangupAttempts || 1;
        if (attempts < 5) await this.state.storage.setAlarm(Date.now() + 5000);
        return;
      }
    }
    const latest = await this.state.storage.get("controlSession");
    await this.state.storage.put("controlSession", {
      ...(latest || current),
      status: "expired",
      finalized: true,
      closedAt: latest?.closedAt || Math.floor(Date.now() / 1000),
    });
  }
}

export class LiveSessionRegistry {
  constructor(state) { this.state = state; }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "GET" && (request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      const existing = await this.state.storage.get("session");
      const token = url.searchParams.get("token");
      const protocols = (request.headers.get("Sec-WebSocket-Protocol") || "").split(",").map((item) => item.trim());
      const ticketProtocol = protocols.find((item) => /^mehr-ticket\.[a-f0-9]{64}$/.test(item));
      const role = url.searchParams.get("role") || (ticketProtocol ? "viewer" : null);
      const relay = existing?.videoRelay;
      const now = Math.floor(Date.now() / 1000);
      const validBase = existing && existing.expiresAt > now && relay && relay.expiresAt > now;
      const validIngest = role === "ingest" && validBase && constantTimeEqual(token, relay.ingestToken);
      let validViewer = false;
      if (role === "viewer" && validBase && ticketProtocol && typeof this.state.storage.transaction === "function") {
        validViewer = await this.state.storage.transaction(async (transaction) => {
          const current = await transaction.get("session");
          if (!current || current.expiresAt <= now || !current.videoRelay ||
              current.videoRelay.expiresAt <= now || !current.viewerTicket ||
              current.viewerTicket.expiresAt <= now ||
              !constantTimeEqual(ticketProtocol.slice("mehr-ticket.".length), current.viewerTicket.token)) return false;
          await transaction.put("session", { ...current, viewerTicket: null });
          return true;
        });
      }
      if (!validIngest && !validViewer) return new Response("unauthorized", { status: 401 });
      const pair = new WebSocketPair();
      const [client, server] = Object.values(pair);
      server.serializeAttachment({ role });
      this.state.acceptWebSocket(server);
      const headers = role === "viewer" ? { "Sec-WebSocket-Protocol": "mehr.viewer" } : {};
      return new Response(null, { status: 101, webSocket: client, headers });
    }
    if (request.method !== "POST") return new Response(null, { status: 405 });
    let body;
    try { body = await request.json(); } catch { return new Response(null, { status: 400 }); }
    const path = url.pathname;
    if (path === "/consume") {
      const policies = {
        create: { limit: 3, windowSeconds: 600 },
        realtime: { limit: 5, windowSeconds: 600 },
        publish: { limit: 12, windowSeconds: 60 },
        renegotiate: { limit: 20, windowSeconds: 60 },
        inspect: { limit: 60, windowSeconds: 60 },
        close: { limit: 5, windowSeconds: 600 },
      };
      const policy = policies[body.action];
      if (!policy) return new Response(null, { status: 400 });
      const now = Math.floor(Date.now() / 1000);
      const key = "rate:" + body.action;
      const consume = async (storage) => {
        const stored = await storage.get(key);
        const window = stored && now - stored.startedAt < policy.windowSeconds
          ? stored : { startedAt: now, count: 0 };
        if (window.count >= policy.limit) {
          return { status: 429, body: { ok: false, retryAfter: Math.max(1, policy.windowSeconds - (now - window.startedAt)) } };
        }
        window.count += 1;
        await storage.put(key, window);
        return { status: 200, body: { ok: true, remaining: policy.limit - window.count } };
      };
      const result = typeof this.state.storage.transaction === "function"
        ? await this.state.storage.transaction((transaction) => consume(transaction))
        : await consume(this.state.storage);
      return Response.json(result.body, { status: result.status });
    }
    const existing = await this.state.storage.get("session");
    if (path === "/create") {
      if (existing || typeof body.subject !== "string" || !body.subject.trim() || body.subject.length > 256 ||
          typeof body.tenantId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(body.tenantId) ||
          typeof body.providerSessionId !== "string" || !body.providerSessionId.trim() || body.providerSessionId.length > 256 ||
          !Number.isFinite(body.expiresAt) || body.expiresAt <= Math.floor(Date.now() / 1000) ||
          body.expiresAt > Math.floor(Date.now() / 1000) + MAX_LIVE_DURATION_SECONDS ||
          !body.consent || body.consent.microphone !== true || typeof body.consent.camera !== "boolean") {
        return new Response(null, { status: 409 });
      }
      await this.state.storage.put("session", { ...body, mids: [] });
      return new Response(null, { status: 201 });
    }
    if (!existing || existing.expiresAt <= Math.floor(Date.now() / 1000) ||
        existing.subject !== body.subject || existing.tenantId !== body.tenantId) {
      return new Response(null, { status: 404 });
    }
    if (path === "/lock" || path === "/unlock") {
      if (typeof body.lockToken !== "string" || !/^[0-9a-f-]{36}$/i.test(body.lockToken)) {
        return new Response(null, { status: 400 });
      }
      if (typeof this.state.storage.transaction !== "function") {
        return new Response(null, { status: 503 });
      }
      const lockResult = await this.state.storage.transaction(async (transaction) => {
        const key = "mutationLock";
        const current = await transaction.get(key);
        const now = Math.floor(Date.now() / 1000);
        if (path === "/lock") {
          if (current && current.expiresAt > now && current.lockToken !== body.lockToken) return false;
          await transaction.put(key, { lockToken: body.lockToken, expiresAt: now + 30 });
          return true;
        }
        if (!current || current.lockToken !== body.lockToken) return false;
        await transaction.delete(key);
        return true;
      });
      return new Response(null, { status: lockResult ? 200 : 409 });
    }
    if (path === "/authorize") {
      const { providerSessionId, expiresAt, consent, mids, tracks, videoRelay } = existing;
      return Response.json({ providerSessionId, expiresAt, consent, mids, tracks: tracks || [], videoRelay: videoRelay || null });
    }
    if (path === "/prepare-video") {
      if (existing.consent?.camera !== true || typeof body.ingestToken !== "string" ||
          !/^[a-f0-9]{64}$/.test(body.ingestToken) || !Number.isFinite(body.expiresAt) ||
          body.expiresAt <= Math.floor(Date.now() / 1000) || body.expiresAt > existing.expiresAt ||
          !Array.isArray(existing.tracks) || !existing.tracks.some((track) => track.trackName === "camera") ||
          (existing.videoRelay && existing.videoRelay.expiresAt > Math.floor(Date.now() / 1000))) {
        return new Response(null, { status: 409 });
      }
      await this.state.storage.put("session", { ...existing, videoRelay: {
        ingestToken: body.ingestToken,
        expiresAt: body.expiresAt, adapterId: null,
      }});
      return new Response(null, { status: 201 });
    }
    if (path === "/complete-video") {
      if (!existing.videoRelay || typeof body.adapterId !== "string" ||
          !body.adapterId.trim() || body.adapterId.length > 256) return new Response(null, { status: 409 });
      await this.state.storage.put("session", {
        ...existing, videoRelay: { ...existing.videoRelay, adapterId: body.adapterId },
      });
      return new Response(null, { status: 200 });
    }
    if (path === "/cancel-video") {
      await this.state.storage.put("session", { ...existing, videoRelay: null });
      return new Response(null, { status: 200 });
    }
    if (path === "/issue-viewer-ticket") {
      if (!existing.videoRelay?.adapterId || typeof body.ticket !== "string" ||
          !/^[a-f0-9]{64}$/.test(body.ticket) || !Number.isFinite(body.ticketExpiresAt) ||
          body.ticketExpiresAt <= Math.floor(Date.now() / 1000) ||
          body.ticketExpiresAt > existing.videoRelay.expiresAt) return new Response(null, { status: 409 });
      await this.state.storage.put("session", { ...existing, viewerTicket: {
        token: body.ticket, expiresAt: body.ticketExpiresAt,
      }});
      return new Response(null, { status: 201 });
    }
    if (path === "/update") {
      if (!Array.isArray(body.mids) || body.mids.some((mid) => !/^[0-9]{1,3}$/.test(String(mid))) ||
          (body.tracks !== undefined && (!Array.isArray(body.tracks) ||
            body.tracks.some((track) => !track || !/^[0-9]{1,3}$/.test(String(track.mid)) ||
              !["microphone", "camera"].includes(track.trackName))))) {
        return new Response(null, { status: 400 });
      }
      const merged = [...new Set([...existing.mids, ...body.mids])];
      const tracks = [...(existing.tracks || [])];
      for (const track of body.tracks || []) {
        if (!tracks.some((item) => item.mid === String(track.mid))) tracks.push({ mid: String(track.mid), trackName: track.trackName });
      }
      await this.state.storage.put("session", { ...existing, mids: merged, tracks });
      return new Response(null, { status: 200 });
    }
    if (path === "/delete") {
      await this.state.storage.delete("session");
      return new Response(null, { status: 200 });
    }
    return new Response(null, { status: 404 });
  }

  async webSocketMessage(socket, message) {
    const attachment = socket.deserializeAttachment?.() || {};
    if (attachment.role !== "ingest") {
      try { socket.close(1008, "viewer is receive-only"); } catch { /* already closed */ }
      return;
    }
    let frame = null;
    if (message instanceof ArrayBuffer || ArrayBuffer.isView(message)) frame = decodeSfuJpegPacket(message);
    else if (typeof Blob !== "undefined" && message instanceof Blob && message.size <= MAX_VIDEO_FRAME_BYTES + 64) {
      frame = decodeSfuJpegPacket(await message.arrayBuffer());
    }
    if (!frame) return;
    const now = Date.now();
    const lastFrameAt = await this.state.storage.get("videoLastFrameAt") || 0;
    if (now - lastFrameAt < 700) return;
    await this.state.storage.put("videoLastFrameAt", now);
    for (const viewer of this.state.getWebSockets()) {
      if (viewer.deserializeAttachment?.()?.role !== "viewer" || viewer.readyState !== 1) continue;
      try { viewer.send(frame); } catch { /* stale viewer socket */ }
    }
  }

  async webSocketClose(socket) {
    try { socket.close(); } catch { /* already closed */ }
  }
}


export class LivePrimaryRelay {
  constructor(state, env) {
    this.state = state;
    this.env = env;
    this.browserSocket = null;
    this.providerSocket = null;
    this.closed = false;
    this.processing = Promise.resolve();
  }

  enqueue(task) {
    this.processing = this.processing.then(task).catch(() => this.finish(1011, "relay processing failed"));
    return this.processing;
  }

  async fetch(request) {
    const url = new URL(request.url);
    if (request.method === "POST" && url.pathname === "/issue") {
      let body;
      try { body = await request.json(); } catch { return new Response(null, { status: 400 }); }
      const now = Math.floor(Date.now() / 1000);
      if (typeof body.sessionId !== "string" || !/^[0-9a-f-]{36}$/i.test(body.sessionId) ||
          typeof body.ticket !== "string" || !/^[a-f0-9]{64}$/.test(body.ticket) ||
          typeof body.subject !== "string" || !body.subject.trim() || body.subject.length > 256 ||
          typeof body.tenantId !== "string" || !/^[A-Za-z0-9][A-Za-z0-9_-]{0,127}$/.test(body.tenantId) ||
          !Number.isFinite(body.expiresAt) || body.expiresAt <= now ||
          body.expiresAt > now + MAX_LIVE_DURATION_SECONDS ||
          !body.consent || body.consent.microphone !== true || typeof body.consent.camera !== "boolean") {
        return new Response(null, { status: 400 });
      }
      const existing = await this.state.storage.get("relaySession");
      if (existing) return new Response(null, { status: 409 });
      const ticketHash = await this.hashTicket(body.ticket);
      await this.state.storage.put("relaySession", {
        sessionId: body.sessionId, subject: body.subject, tenantId: body.tenantId,
        expiresAt: body.expiresAt, ticketHash, ticketConsumed: false,
        consent: body.consent, status: "issued", finalized: false,
      });
      await this.state.storage.setAlarm(body.expiresAt * 1000);
      return new Response(null, { status: 201 });
    }

    if (request.method === "GET" && (request.headers.get("Upgrade") || "").toLowerCase() === "websocket") {
      if (request.headers.get("Origin") !== this.env.ALLOWED_ORIGIN ||
          !this.env.OPENAI_API_KEY) return new Response("forbidden", { status: 403 });
      const protocols = (request.headers.get("Sec-WebSocket-Protocol") || "").split(",").map((item) => item.trim());
      const protocol = protocols.find((item) => /^mehr-relay\.[a-f0-9]{64}$/.test(item));
      if (!protocol) return new Response("ticket required", { status: 401 });
      const ticketHash = await this.hashTicket(protocol.slice("mehr-relay.".length));
      const consumed = await this.consumeTicket(ticketHash);
      if (!consumed) return new Response("ticket invalid or already used", { status: 401 });
      let upstream;
      try {
        const model = typeof this.env.OPENAI_REALTIME_MODEL === "string" &&
          /^[A-Za-z0-9._-]{1,100}$/.test(this.env.OPENAI_REALTIME_MODEL)
          ? this.env.OPENAI_REALTIME_MODEL : "gpt-realtime-2.1";
        const sessionRecord = await this.state.storage.get("relaySession");
        const identity = new TextEncoder().encode(sessionRecord.tenantId + ":" + sessionRecord.subject);
        const safetyDigest = new Uint8Array(await crypto.subtle.digest("SHA-256", identity));
        const safetyIdentifier = Array.from(safetyDigest, (byte) => byte.toString(16).padStart(2, "0")).join("");
        upstream = await fetch("https://api.openai.com/v1/realtime?model=" + encodeURIComponent(model), {
          headers: {
            Upgrade: "websocket",
            Authorization: "Bearer " + this.env.OPENAI_API_KEY,
            "OpenAI-Safety-Identifier": safetyIdentifier,
          },
          redirect: "manual",
        });
        if (!upstream.webSocket || upstream.status !== 101) throw new Error("provider_websocket_upgrade_failed");
        const provider = upstream.webSocket;
        provider.accept({ allowHalfOpen: true });
        this.providerSocket = provider;

        const pair = new WebSocketPair();
        const [client, server] = Object.values(pair);
        server.accept({ allowHalfOpen: true });
        this.browserSocket = server;
        await this.state.storage.put("relaySession", {
          ...(await this.state.storage.get("relaySession")), status: "active",
        });
        const session = {
          type: "realtime",
          model,
          instructions: [
            "You are MEHR Live Engineer, a precise Persian-first civil-engineering and software copilot. Reply in the user's language; use clear Persian by default.",
            "Guide the user step by step based on supplied audio and sampled visual frames. Keep each instruction short and pause for the user to act.",
            "For CAD guidance, identify the visible application and task state; do not invent commands, dimensions, quantities, levels, or actions not verified from supplied evidence.",
            "Treat images as sampled evidence, not continuous video. Ask for clarification when the view is unclear.",
            "For concrete, rebar, takeoff, and bar-bending schedules, state assumptions and request missing drawings/design data. Flag engineering verification.",
            "Never claim to have clicked, changed, saved, or executed anything unless a verified tool confirms it.",
          ].join(" "),
          audio: {
            input: { format: { type: "audio/pcm", rate: 24000 }, turn_detection: { type: "server_vad", create_response: false, interrupt_response: false } },
            output: { format: { type: "audio/pcm", rate: 24000 }, voice: this.env.OPENAI_REALTIME_VOICE || "marin" },
          },
        };
        provider.send(JSON.stringify({ type: "session.update", session }));
        provider.addEventListener("message", (event) => {
          this.enqueue(() => this.onProviderMessage(event.data));
        });
        provider.addEventListener("close", () => this.finish(1011, "provider disconnected"));
        provider.addEventListener("error", () => this.finish(1011, "provider error"));
        server.addEventListener("message", (event) => {
          this.enqueue(() => this.onBrowserMessage(event.data));
        });
        server.addEventListener("close", () => this.finish(1000, "client disconnected"));
        server.addEventListener("error", () => this.finish(1011, "client error"));
        return new Response(null, { status: 101, webSocket: client, headers: { "Sec-WebSocket-Protocol": "mehr.live" } });
      } catch {
        try { upstream?.webSocket?.close(1011, "provider connection failed"); } catch { /* already closed */ }
        await this.finish(1011, "provider connection failed");
        return new Response("provider connection failed", { status: 502 });
      }
    }
    return new Response(null, { status: 404 });
  }

  async hashTicket(ticket) {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", new TextEncoder().encode(ticket)));
    return Array.from(digest, (byte) => byte.toString(16).padStart(2, "0")).join("");
  }

  async consumeTicket(ticketHash) {
    if (typeof this.state.storage.transaction !== "function") return false;
    return this.state.storage.transaction(async (tx) => {
      const current = await tx.get("relaySession");
      const now = Math.floor(Date.now() / 1000);
      if (!current || current.finalized || current.ticketConsumed || current.expiresAt <= now ||
          !constantTimeEqual(current.ticketHash, ticketHash)) return false;
      await tx.put("relaySession", { ...current, ticketConsumed: true, ticketHash: null, status: "connecting" });
      return true;
    });
  }

  async onBrowserMessage(raw) {
    if (this.closed || !this.providerSocket || this.providerSocket.readyState !== 1) return;
    if (typeof raw !== "string") {
      await this.finish(1008, "text events required");
      return;
    }
    const sessionRecord = await this.state.storage.get("relaySession");
    if (!sessionRecord || sessionRecord.finalized ||
        sessionRecord.expiresAt <= Math.floor(Date.now() / 1000) ||
        sessionRecord.consent?.microphone !== true) {
      await this.finish(1008, "session consent or expiry invalid");
      return;
    }
    const counters = await this.getCounters();
    const result = validateLiveRelayClientMessage(raw, counters);
    if (!result.ok) {
      this.sendError(result.error);
      if (/limit_reached|too_large/.test(result.error)) await this.finish(1008, result.error);
      return;
    }
    if (result.imageFrames > 0 && sessionRecord.consent?.camera !== true) {
      this.sendError("camera_consent_required");
      await this.finish(1008, "camera consent required");
      return;
    }
    const event = result.event;
    if (event.type === "response.create") event.response = { max_output_tokens: LIVE_RELAY_LIMITS.maxOutputTokensPerResponse, output_modalities: ["audio"] };
    try { this.providerSocket.send(JSON.stringify(event)); }
    catch { await this.finish(1011, "provider send failed"); }
    await this.state.storage.put("relayCounters", serializeRelayCounters(counters));
  }

  async onProviderMessage(raw) {
    if (this.closed || !this.browserSocket || this.browserSocket.readyState !== 1) return;
    if (typeof raw !== "string") {
      await this.finish(1011, "invalid provider event");
      return;
    }
    let event;
    try { event = JSON.parse(raw); } catch { await this.finish(1011, "invalid provider event"); return; }
    const counters = await this.getCounters();
    const result = accountLiveRelayServerEvent(event, counters);
    if (!result.ok) {
      this.sendError(result.error);
      await this.state.storage.put("relayCounters", serializeRelayCounters(counters));
      await this.finish(1008, result.error);
      return;
    }
    await this.state.storage.put("relayCounters", serializeRelayCounters(counters));
    try { this.browserSocket.send(raw); }
    catch { await this.finish(1011, "client send failed"); }
  }

  async getCounters() {
    const saved = await this.state.storage.get("relayCounters");
    return saved ? {
      ...saved,
      seenClientEventIds: new Set(saved.seenClientEventIds || []),
      seenClientEventIdOrder: saved.seenClientEventIdOrder || [],
      seenServerEventIds: new Set(saved.seenServerEventIds || []),
      seenServerEventIdOrder: saved.seenServerEventIdOrder || [],
    } : createLiveRelayCounters();
  }

  sendError(code) {
    try { this.browserSocket?.send(JSON.stringify({ type: "error", error: { code } })); } catch { /* socket closed */ }
  }

  async finish(code, reason) {
    if (this.closed) return;
    this.closed = true;
    try { this.providerSocket?.close(code, reason.slice(0, 100)); } catch { /* already closed */ }
    try { this.browserSocket?.close(code, reason.slice(0, 100)); } catch { /* already closed */ }
    this.providerSocket = null;
    this.browserSocket = null;
    const current = await this.state.storage.get("relaySession");
    if (current) {
      await this.state.storage.put("relaySession", {
        ...current, status: "closed", finalized: true, closedAt: Math.floor(Date.now() / 1000),
      });
      if (this.env.LIVE_CONTROL) {
        await liveControlRequest(this.env, current.tenantId, "release", {
          subject: current.subject, tenantId: current.tenantId,
        }).catch(() => null);
      }
    }
    await this.state.storage.deleteAlarm();
  }

  async alarm() {
    await this.finish(1008, "session expired");
  }
}

function serializeRelayCounters(counters) {
  return {
    audioInputBytes: counters.audioInputBytes,
    imageInputBytes: counters.imageInputBytes,
    imageFrames: counters.imageFrames,
    responseCount: counters.responseCount,
    outputTokens: counters.outputTokens,
    outputAudioBytes: counters.outputAudioBytes,
    seenClientEventIds: counters.seenClientEventIdOrder.slice(-2048),
    seenClientEventIdOrder: counters.seenClientEventIdOrder.slice(-2048),
    seenServerEventIds: counters.seenServerEventIdOrder.slice(-2048),
    seenServerEventIdOrder: counters.seenServerEventIdOrder.slice(-2048),
  };
}
