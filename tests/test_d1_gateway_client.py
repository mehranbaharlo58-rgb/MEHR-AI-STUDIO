from __future__ import annotations

import hashlib
import hmac
import json

import httpx
import pytest

from mehr_ai_studio.d1_gateway_client import D1GatewayClient, D1GatewayError

TOKEN = "gateway-token-that-is-at-least-32-characters"
SECRET = "tenant-signing-secret-that-is-at-least-32-bytes"


def client(handler):
    return D1GatewayClient(
        base_url="https://d1-staging.example.workers.dev",
        gateway_token=TOKEN,
        tenant_signing_secret=SECRET,
        tenant_id="tenant-a",
        transport=httpx.MockTransport(handler),
    )


def test_reserve_posts_typed_payload_and_valid_hmac():
    def handler(request):
        raw = request.content
        body = json.loads(raw)
        digest = hashlib.sha256(raw).hexdigest()
        canonical = "\\n".join((
            "POST", "/internal/v1/jobs/reserve", "tenant-a",
            request.headers["X-Mehr-Timestamp"], digest,
        )).encode()
        expected = hmac.new(SECRET.encode(), canonical, hashlib.sha256).hexdigest()
        assert hmac.compare_digest(request.headers["X-Mehr-Signature"], expected)
        assert request.headers["X-Mehr-Tenant"] == "tenant-a"
        assert request.headers["Authorization"] == f"Bearer {TOKEN}"
        assert body["quote_usd_micros"] == 2500
        return httpx.Response(201, json={"ok": True, "job_id": body["job_id"], "state": "prepared"})
    result = client(handler).reserve_job(
        job_id="job-1", idempotency_key="idem-1", request_hash="hash-1",
        tool="image.generate", provider="provider-a", model="model-a",
        quote_usd_micros=2500,
    )
    assert result["state"] == "prepared"


def test_status_update_uses_signed_endpoint():
    def handler(request):
        assert request.url.path == "/internal/v1/jobs/status"
        assert request.headers["X-Mehr-Signature"]
        assert json.loads(request.content)["status"] == "submitting"
        return httpx.Response(200, json={"ok": True, "status": "submitting"})
    result = client(handler).update_job_status(job_id="job-1", status="submitting")
    assert result["status"] == "submitting"


def test_gateway_errors_are_safe_and_preserve_http_status():
    def handler(request):
        return httpx.Response(429, json={"ok": False, "error": "spend_limit_or_tenant_gate"})
    with pytest.raises(D1GatewayError, match="spend_limit_or_tenant_gate") as exc:
        client(handler).reserve_job(
            job_id="job-1", idempotency_key="idem-1", request_hash="hash-1",
            tool="image.generate", provider="provider-a", model="model-a",
            quote_usd_micros=2500,
        )
    assert exc.value.status_code == 429


def test_rejects_non_https_and_invalid_failed_transition():
    with pytest.raises(ValueError, match="HTTPS"):
        D1GatewayClient(
            base_url="http://insecure.example", gateway_token=TOKEN,
            tenant_signing_secret=SECRET, tenant_id="tenant-a",
        )
    with pytest.raises(ValueError, match="confirmed failure"):
        client(lambda request: httpx.Response(200, json={"ok": True})).update_job_status(
            job_id="job-1", status="failed"
        )


def test_network_failure_is_marked_ambiguous_and_not_retried():
    calls = 0
    def handler(request):
        nonlocal calls
        calls += 1
        raise httpx.ReadTimeout("simulated timeout")
    with pytest.raises(D1GatewayError, match="outcome_unknown"):
        client(handler).reserve_job(
            job_id="job-1", idempotency_key="idem-1", request_hash="hash-1",
            tool="image.generate", provider="provider-a", model="model-a",
            quote_usd_micros=2500,
        )
    assert calls == 1
