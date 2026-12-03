from __future__ import annotations

import hmac
import json

import httpx
import pytest

from mehr_ai_studio.d1_gateway_client import D1GatewayClient, D1GatewayError
from mehr_ai_studio.d1_signing import build_tenant_signature_headers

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
        expected = build_tenant_signature_headers(
            "POST", "/internal/v1/jobs/reserve", "tenant-a", raw, SECRET,
            timestamp=int(request.headers["X-Mehr-Timestamp"]),
            nonce=request.headers["X-Mehr-Nonce"],
        )
        assert hmac.compare_digest(
            request.headers["X-Mehr-Signature"], expected["X-Mehr-Signature"]
        )
        assert request.headers["X-Mehr-Tenant"] == "tenant-a"
        assert len(request.headers["X-Mehr-Nonce"]) == 32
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


def test_v2_image_reservation_and_asset_metadata_use_typed_signed_routes():
    paths = []
    def handler(request):
        paths.append(request.url.path)
        body = json.loads(request.content)
        assert request.headers["X-Mehr-Signature"]
        if request.url.path.endswith("/reserve"):
            assert body["credits_to_reserve"] == 3
            assert body["quote_usd_micros"] == 125000
            return httpx.Response(201, json={"ok": True, "job_id": "image-job-1"})
        assert body["storage_key"] == "tenant-a/assets/image-1.webp"
        return httpx.Response(201, json={"ok": True, "asset_id": "asset-1"})
    api = client(handler)
    api.reserve_image_job(
        job_id="image-job-1", idempotency_key="image-idem-1",
        request_hash="image-request-hash", catalog_model_id="image-model",
        provider_model_id="provider-image-model", provider_id="provider-a",
        prompt="A landscape", credits_to_reserve=3, quote_id="quote-1",
        quote_usd_micros=125000, pricing_version="2026-12-03",
        pricing_source="verified-price-table",
    )
    api.record_image_asset(
        asset_id="asset-1", job_id="image-job-1",
        storage_key="tenant-a/assets/image-1.webp",
        mime_type="image/webp", byte_size=2048,
    )
    assert paths == [
        "/internal/v2/image/jobs/reserve",
        "/internal/v2/image/assets/record",
    ]


def test_v2_hoosha_reservation_and_reconciliation_are_typed():
    paths = []
    def handler(request):
        paths.append(request.url.path)
        body = json.loads(request.content)
        assert request.headers["X-Mehr-Signature"]
        if request.url.path.endswith("/reserve"):
            assert body["request_sha256"] == "a" * 64
            assert body["approval_id"] == "approval-1"
            return httpx.Response(201, json={"ok": True, "job_id": "hoosha-job-1"})
        assert body == {"state": "unknown", "limit": 10}
        return httpx.Response(200, json={"ok": True, "items": []})
    api = client(handler)
    api.reserve_hoosha_job(
        idempotency_key="hoosha-job-1", approval_id="approval-1",
        user_id="user-1", tool_name="media.generate",
        request_sha256="a" * 64, expected_credits=4, quote_id="quote-2",
        quote_usd_micros=250000, provider_id="provider-b",
        model_id="media-model", pricing_version="2026-12-03",
        pricing_source="verified-price-table",
    )
    api.list_spend_reconciliation(state="unknown", limit=10)
    assert paths == [
        "/internal/v2/hoosha/jobs/reserve",
        "/internal/v2/reconciliation/spend",
    ]


def test_v2_client_rejects_unsafe_asset_keys_and_unconfirmed_failure():
    api = client(lambda request: httpx.Response(200, json={"ok": True}))
    with pytest.raises(ValueError, match="tenant-prefixed"):
        api.record_image_asset(
            asset_id="asset-1", job_id="job-1",
            storage_key="tenant-b/assets/asset.webp",
            mime_type="image/webp", byte_size=1024,
        )
    with pytest.raises(ValueError, match="pre-provider"):
        api.update_image_job_status(job_id="job-1", status="failed", failure_confirmed=True)
    with pytest.raises(ValueError, match="invalid image job status"):
        api.update_image_job_status(job_id="job-1", status="succeeded")
    with pytest.raises(ValueError, match="SHA-256"):
        api.reserve_hoosha_job(
            idempotency_key="job-1", approval_id="approval-1",
            user_id="user-1", tool_name="media.generate",
            request_sha256="bad", expected_credits=1, quote_id="quote-1",
            quote_usd_micros=100, provider_id="provider-a",
            model_id="model-a", pricing_version="v1",
            pricing_source="verified",
        )


def test_v2_hoosha_status_persists_provider_result_and_charged_credits():
    def handler(request):
        assert request.url.path == "/internal/v2/hoosha/jobs/status"
        body = json.loads(request.content)
        assert body["credits_charged"] == 4
        assert body["result"] == {"output_asset_id": "result-1"}
        assert request.headers["X-Mehr-Signature"]
        return httpx.Response(200, json={"ok": True, "status": "submitted"})
    result = client(handler).update_hoosha_job_status(
        idempotency_key="hoosha-job-1", status="submitted",
        provider_generation_id="generation-1", credits_charged=4,
        result={"output_asset_id": "result-1"},
    )
    assert result["status"] == "submitted"


def test_v2_hoosha_status_rejects_invalid_credit_amount_and_large_result():
    api = client(lambda request: httpx.Response(200, json={"ok": True}))
    with pytest.raises(ValueError, match="non-negative integer"):
        api.update_hoosha_job_status(
            idempotency_key="job-1", status="submitted", credits_charged=True,
        )
    with pytest.raises(ValueError, match="8192"):
        api.update_hoosha_job_status(
            idempotency_key="job-1", status="submitted",
            result={"text": "x" * 9000},
        )


def test_v2_job_reads_use_tenant_signed_post_routes():
    paths = []
    def handler(request):
        paths.append(request.url.path)
        assert request.headers["X-Mehr-Signature"]
        return httpx.Response(200, json={"ok": True, "job": {"status": "unknown"}})
    api = client(handler)
    assert api.get_image_job(job_id="image-job-1")["job"]["status"] == "unknown"
    assert api.get_hoosha_job(idempotency_key="hoosha-job-1")["job"]["status"] == "unknown"
    assert paths == [
        "/internal/v2/image/jobs/get",
        "/internal/v2/hoosha/jobs/get",
    ]


def test_v2_image_asset_and_credit_reads_use_signed_tenant_routes():
    paths = []
    def handler(request):
        paths.append(request.url.path)
        assert request.headers["X-Mehr-Signature"]
        if request.url.path.endswith("/assets/list"):
            return httpx.Response(200, json={"ok": True, "items": []})
        if request.url.path.endswith("/assets/get"):
            return httpx.Response(200, json={"ok": True, "asset": {"asset_id": "asset-1"}})
        return httpx.Response(200, json={"ok": True, "balance": {"available": 8, "reserved": 2}})
    api = client(handler)
    assert api.list_image_assets(limit=25)["items"] == []
    assert api.get_image_asset(asset_id="asset-1")["asset"]["asset_id"] == "asset-1"
    assert api.get_image_credit_balance()["balance"]["available"] == 8
    assert paths == [
        "/internal/v2/image/assets/list",
        "/internal/v2/image/assets/get",
        "/internal/v2/image/credits/balance",
    ]


def test_v2_image_asset_list_rejects_unbounded_limit():
    api = client(lambda request: httpx.Response(200, json={"ok": True}))
    with pytest.raises(ValueError, match="between 1 and 100"):
        api.list_image_assets(limit=101)


def test_v2_hoosha_reconciliation_candidates_use_signed_tenant_route():
    seen = []
    def handler(request):
        seen.append((request.url.path, json.loads(request.content)))
        assert request.headers["X-Mehr-Signature"]
        return httpx.Response(200, json={"ok": True, "items": [{"status": "unknown"}]})
    result = client(handler).list_hoosha_reconciliation_candidates(
        limit=20, statuses=("submitting", "unknown"),
    )
    assert result["items"][0]["status"] == "unknown"
    assert seen == [(
        "/internal/v2/hoosha/jobs/reconcile",
        {"limit": 20, "statuses": ["submitting", "unknown"]},
    )]


def test_v2_hoosha_reconciliation_client_rejects_invalid_statuses():
    api = client(lambda request: httpx.Response(200, json={"ok": True}))
    with pytest.raises(ValueError, match="unique tuple"):
        api.list_hoosha_reconciliation_candidates(statuses=("submitted",))


def test_v2_client_records_multiple_image_outputs_in_one_tenant_signed_request():
    paths = []

    def handler(request):
        paths.append(request.url.path)
        body = json.loads(request.content)
        assert request.headers["X-Mehr-Signature"]
        assert body["job_id"] == "image-job-2"
        assert len(body["assets"]) == 2
        assert body["assets"][0]["asset_id"] == "asset-1"
        assert body["assets"][1]["asset_id"] == "asset-2"
        return httpx.Response(201, json={"ok": True, "job_status": "succeeded"})

    api = client(handler)
    result = api.record_image_assets(
        job_id="image-job-2",
        assets=[
            {
                "asset_id": "asset-1",
                "storage_key": "tenant-a/assets/asset-1.webp",
                "mime_type": "image/webp",
                "byte_size": 1024,
            },
            {
                "asset_id": "asset-2",
                "storage_key": "tenant-a/assets/asset-2.png",
                "mime_type": "image/png",
                "byte_size": 2048,
            },
        ],
    )
    assert result["job_status"] == "succeeded"
    assert paths == ["/internal/v2/image/assets/record"]


def test_v2_client_rejects_invalid_image_asset_batches_before_network():
    api = client(lambda request: pytest.fail("invalid asset batch must not call gateway"))
    asset = {
        "asset_id": "asset-1",
        "storage_key": "tenant-a/assets/asset-1.webp",
        "mime_type": "image/webp",
        "byte_size": 1024,
    }
    with pytest.raises(ValueError, match="unique"):
        api.record_image_assets(job_id="job-1", assets=[asset, asset])
    with pytest.raises(ValueError, match="1 and 8"):
        api.record_image_assets(job_id="job-1", assets=[])
    with pytest.raises(ValueError, match="tenant-prefixed"):
        api.record_image_assets(
            job_id="job-1",
            assets=[{**asset, "storage_key": "tenant-b/assets/asset-1.webp"}],
        )
    with pytest.raises(ValueError, match="tenant-prefixed"):
        api.record_image_assets(
            job_id="job-1",
            assets=[{**asset, "storage_key": "tenant-a/assets/../asset-1.webp"}],
        )
    with pytest.raises(ValueError, match="tenant-prefixed"):
        api.record_image_assets(
            job_id="job-1",
            assets=[{**asset, "storage_key": "tenant-a/assets\\\\asset-1.webp"}],
        )
    with pytest.raises(ValueError, match="tenant-prefixed"):
        api.record_image_assets(
            job_id="job-1",
            assets=[{**asset, "storage_key": "tenant-a/assets/asset-1\\x00.webp"}],
        )
