from __future__ import annotations

import asyncio
import json
import threading
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from mehr_ai_studio.d1_gateway_client import D1GatewayClient
from mehr_ai_studio.d1_hoosha_store import D1HooshaJobStore, D1HooshaStoreError


@dataclass(frozen=True)
class MediaJob:
    tenant_id: str
    user_id: str
    idempotency_key: str
    tool_name: str
    request_sha256: str
    expected_credits: int
    approval_id: str
    quote_id: str
    status: str = "prepared"
    provider_generation_id: str | None = None
    credits_charged: int | None = None
    result: object | None = None
    failure_code: str | None = None


@dataclass(frozen=True)
class TrustedUsdQuote:
    quote_id: str
    tool_name: str
    provider_id: str
    model_id: str
    pricing_version: str
    pricing_source: str
    max_usd_micros: int
    expires_at: datetime


class FakeD1Client:
    tenant_id = "tenant-a"

    def __init__(self):
        self.reservation = {"ok": True, "job_id": "idem-1", "status": "prepared", "reused": False}
        self.job = {
            "idempotency_key": "idem-1",
            "user_id": "user-1",
            "tool_name": "generate_image",
            "request_sha256": "a" * 64,
            "expected_credits": 12,
            "approval_id": "approval-1",
            "quote_id": "quote-1",
            "status": "prepared",
            "provider_generation_id": None,
            "credits_charged": None,
            "result": None,
            "failure_code": None,
        }
        self.calls = []
        self.update_response = None

    def reserve_hoosha_job(self, **kwargs):
        self.calls.append(("reserve", kwargs))
        return self.reservation

    def update_hoosha_job_status(self, **kwargs):
        self.calls.append(("update", kwargs))
        self.job.update(kwargs)
        return self.update_response or {
            "ok": True,
            "job_id": kwargs["idempotency_key"],
            "status": kwargs["status"],
        }

    def get_hoosha_job(self, **kwargs):
        self.calls.append(("get", kwargs))
        return {"ok": True, "job": self.job}

    def list_hoosha_reconciliation_candidates(self, **kwargs):
        self.calls.append(("list", kwargs))
        return {"ok": True, "items": [self.job]}


def sample_job():
    return MediaJob(
        tenant_id="tenant-a",
        user_id="user-1",
        idempotency_key="idem-1",
        tool_name="generate_image",
        request_sha256="a" * 64,
        expected_credits=12,
        approval_id="approval-1",
        quote_id="quote-1",
    )


def sample_quote():
    return TrustedUsdQuote(
        quote_id="quote-1",
        tool_name="generate_image",
        provider_id="hoosha",
        model_id="hoosha-v1",
        pricing_version="2026-12",
        pricing_source="owner-verified-contract",
        max_usd_micros=25000,
        expires_at=datetime.now(UTC) + timedelta(minutes=2),
    )


def test_reserve_delegates_usd_and_job_atomically_to_d1():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    assert asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store))
    kind, payload = client.calls[0]
    assert kind == "reserve"
    assert payload["quote_usd_micros"] == 25000
    assert payload["approval_id"] == "approval-1"


def test_reserve_rejects_response_for_a_different_job_identity():
    client = FakeD1Client()
    client.reservation = {
        "ok": True,
        "job_id": "another-job",
        "status": "prepared",
        "reused": False,
    }
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="d1_reservation_response_invalid"):
        asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store))


def test_reused_reservation_requires_a_known_persisted_state():
    client = FakeD1Client()
    client.reservation = {
        "ok": True,
        "job_id": "idem-1",
        "status": "blocked",
        "reused": True,
    }
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="d1_reservation_response_invalid"):
        asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store))


def test_reserve_rejects_job_from_another_tenant_before_gateway_call():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = MediaJob(**{**sample_job().__dict__, "tenant_id": "tenant-b"})
    with pytest.raises(D1HooshaStoreError, match="tenant_scope_mismatch"):
        asyncio.run(store.reserve(job, usd_quote=sample_quote(), spend_budget=store))
    assert client.calls == []


def test_update_rejects_job_from_another_tenant_before_gateway_call():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = MediaJob(**{**sample_job().__dict__, "tenant_id": "tenant-b", "status": "submitting"})
    with pytest.raises(D1HooshaStoreError, match="tenant_scope_mismatch"):
        asyncio.run(store.update(job))
    assert client.calls == []


def test_duplicate_reservation_is_not_reported_as_new():
    client = FakeD1Client()
    client.reservation = {"ok": True, "job_id": "idem-1", "status": "prepared", "reused": True}
    store = D1HooshaJobStore(client)
    assert not asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store))


def test_reserve_fails_closed_without_quote_or_d1_budget_marker():
    store = D1HooshaJobStore(FakeD1Client())
    with pytest.raises(D1HooshaStoreError):
        asyncio.run(store.reserve(sample_job(), usd_quote=None, spend_budget=store))
    with pytest.raises(D1HooshaStoreError):
        asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=object()))


def test_update_rejects_response_for_a_different_job_or_state():
    client = FakeD1Client()
    client.update_response = {"ok": True, "job_id": "other-job", "status": "submitting"}
    store = D1HooshaJobStore(client)
    job = MediaJob(**{**sample_job().__dict__, "status": "submitting"})
    with pytest.raises(D1HooshaStoreError, match="d1_status_update_response_invalid"):
        asyncio.run(store.update(job))


def test_get_rejects_response_for_a_different_job_identity():
    client = FakeD1Client()
    client.job["idempotency_key"] = "other-job"
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="d1_job_read_response_invalid"):
        asyncio.run(store.get("tenant-a", "idem-1"))


def test_update_persists_submitting_and_unknown_states():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = sample_job()
    submitting = MediaJob(**{**job.__dict__, "status": "submitting"})
    unknown = MediaJob(**{
        **job.__dict__,
        "status": "unknown",
        "failure_code": "provider_response_unknown",
    })
    asyncio.run(store.update(submitting))
    asyncio.run(store.update(unknown))
    assert [call[1]["status"] for call in client.calls] == ["submitting", "unknown"]


def test_d1_media_job_record_matches_the_runtime_protocol_field_contract():
    from dataclasses import fields

    from mehr_ai_studio.d1_hoosha_store import D1HooshaMediaJob

    assert [field.name for field in fields(D1HooshaMediaJob)] == [
        "tenant_id",
        "user_id",
        "idempotency_key",
        "tool_name",
        "request_sha256",
        "expected_credits",
        "approval_id",
        "quote_id",
        "status",
        "provider_generation_id",
        "credits_charged",
        "result",
        "failure_code",
    ]


def test_get_and_reconciliation_restore_tenant_scoped_media_jobs():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = asyncio.run(store.get("tenant-a", "idem-1"))
    assert job is not None and job.approval_id == "approval-1"
    candidates = asyncio.run(store.list_reconciliation_candidates(25))
    assert candidates[0].idempotency_key == "idem-1"
    with pytest.raises(D1HooshaStoreError, match="tenant_scope_mismatch"):
        asyncio.run(store.get("tenant-b", "idem-1"))



def test_reconciliation_requires_explicit_success_response():
    client = FakeD1Client()
    client.list_hoosha_reconciliation_candidates = lambda **kwargs: {
        "ok": False,
        "items": [client.job],
    }
    store = D1HooshaJobStore(client)

    with pytest.raises(D1HooshaStoreError, match="d1_reconciliation_response_invalid"):
        asyncio.run(store.list_reconciliation_candidates())

@pytest.mark.parametrize("limit", [0, 101, True, "25", None])
def test_reconciliation_rejects_limits_outside_worker_contract_without_gateway_call(limit):
    client = FakeD1Client()
    store = D1HooshaJobStore(client)

    with pytest.raises(D1HooshaStoreError, match="invalid_reconciliation_limit"):
        asyncio.run(store.list_reconciliation_candidates(limit))

    assert client.calls == []


def test_job_read_requires_complete_identity_fields():
    client = FakeD1Client()
    del client.job["approval_id"]
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="missing_required_fields"):
        asyncio.run(store.get("tenant-a", "idem-1"))



def test_update_omits_non_json_sdk_result_instead_of_failing_after_provider_acceptance():
    class SDKResult:
        def __init__(self):
            self.content = [object()]

    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = sample_job()
    submitted = MediaJob(**{
        **job.__dict__,
        "status": "submitted",
        "provider_generation_id": "generation-123",
        "result": SDKResult(),
    })
    asyncio.run(store.update(submitted))
    _, payload = client.calls[0]
    assert payload["status"] == "submitted"
    assert payload["provider_generation_id"] == "generation-123"
    assert "result" not in payload


def test_update_persists_bounded_structured_content_only():
    class SDKResult:
        def __init__(self):
            self.structuredContent = {"generation_id": "generation-123", "state": "done"}

    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = sample_job()
    submitted = MediaJob(**{**job.__dict__, "status": "submitted", "result": SDKResult()})
    asyncio.run(store.update(submitted))
    assert client.calls[0][1]["result"] == {
        "generation_id": "generation-123", "state": "done"
    }


@pytest.mark.parametrize(
    "field,value",
    [
        ("expected_credits", True),
        ("expected_credits", "12"),
        ("credits_charged", True),
        ("credits_charged", -1),
        ("status", "complete"),
        ("approval_id", ""),
        ("request_sha256", "not-a-sha256-digest"),
    ],
)
def test_job_read_rejects_malformed_typed_fields(field, value):
    client = FakeD1Client()
    client.job[field] = value
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="d1_job_record_invalid"):
        asyncio.run(store.get("tenant-a", "idem-1"))



def test_update_cannot_assume_a_failed_provider_job_was_pre_provider():
    store = D1HooshaJobStore(FakeD1Client())
    job = sample_job()
    failed = MediaJob(**{**job.__dict__, "status": "failed"})
    with pytest.raises(D1HooshaStoreError, match="unsupported_d1_hoosha_job_transition"):
        asyncio.run(store.update(failed))



def test_cancelling_async_reservation_does_not_cancel_worker_thread_and_is_reconcilable():
    started = threading.Event()
    release = threading.Event()
    committed = threading.Event()

    class BlockingClient(FakeD1Client):
        def reserve_hoosha_job(self, **kwargs):
            started.set()
            if not release.wait(timeout=5):
                raise TimeoutError("test release was not signalled")
            result = super().reserve_hoosha_job(**kwargs)
            committed.set()
            return result

    async def scenario():
        client = BlockingClient()
        store = D1HooshaJobStore(client)
        task = asyncio.create_task(
            store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store)
        )
        assert await asyncio.to_thread(started.wait, 2)

        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        # Cancelling the coroutine does not stop the synchronous HTTP call
        # already running in asyncio's worker thread.
        release.set()
        assert await asyncio.to_thread(committed.wait, 2)
        assert [call[0] for call in client.calls].count("reserve") == 1

        # The committed prepared job is discoverable; it must be reconciled,
        # not resubmitted with a new idempotency key.
        candidates = await store.list_reconciliation_candidates()
        assert len(candidates) == 1
        assert candidates[0].status == "prepared"

    try:
        asyncio.run(scenario())
    finally:
        release.set()

def test_real_gateway_client_and_d1_store_share_the_hoosha_http_contract():
    calls = []
    persisted = {
        "idempotency_key": "idem-1",
        "user_id": "user-1",
        "tool_name": "generate_image",
        "request_sha256": "a" * 64,
        "expected_credits": 12,
        "approval_id": "approval-1",
        "quote_id": "quote-1",
        "status": "prepared",
        "provider_generation_id": None,
        "credits_charged": None,
        "result": None,
        "failure_code": None,
    }

    def handler(request):
        body = json.loads(request.content)
        calls.append((request.url.path, body, request.headers))
        assert request.headers["Authorization"] == f"Bearer {'g' * 40}"
        assert request.headers["X-Mehr-Tenant"] == "tenant-a"
        assert len(request.headers["X-Mehr-Signature"]) == 64
        assert len(request.headers["X-Mehr-Nonce"]) == 32

        if request.url.path == "/internal/v2/hoosha/jobs/reserve":
            assert body["idempotency_key"] == "idem-1"
            return httpx.Response(201, json={
                "ok": True, "job_id": "idem-1", "status": "prepared"
            })
        if request.url.path == "/internal/v2/hoosha/jobs/status":
            persisted.update(body)
            return httpx.Response(200, json={
                "ok": True, "job_id": body["idempotency_key"], "status": body["status"]
            })
        if request.url.path == "/internal/v2/hoosha/jobs/get":
            return httpx.Response(200, json={"ok": True, "job": persisted})
        raise AssertionError(f"unexpected gateway route: {request.url.path}")

    client = D1GatewayClient(
        base_url="https://gateway.example",
        gateway_token="g" * 40,
        tenant_signing_secret="s" * 40,
        tenant_id="tenant-a",
        transport=httpx.MockTransport(handler),
    )
    store = D1HooshaJobStore(client)

    async def scenario():
        assert await store.reserve(
            sample_job(), usd_quote=sample_quote(), spend_budget=store
        )
        submitting = MediaJob(**{**sample_job().__dict__, "status": "submitting"})
        await store.update(submitting)
        restored = await store.get("tenant-a", "idem-1")
        assert restored is not None
        assert restored.status == "submitting"
        assert [path for path, _, _ in calls] == [
            "/internal/v2/hoosha/jobs/reserve",
            "/internal/v2/hoosha/jobs/status",
            "/internal/v2/hoosha/jobs/get",
        ]

    asyncio.run(scenario())



def test_connector_factory_shares_one_d1_store_and_keeps_paid_calls_disabled_by_default():
    from mehr_ai_studio.d1_hoosha_store import create_hoosha_d1_connector

    class CapturingConnector:
        def __init__(self, session, job_store, **kwargs):
            self.session = session
            self.job_store = job_store
            self.kwargs = kwargs

    session = object()
    approval_authority = object()
    quote_provider = object()
    connector = create_hoosha_d1_connector(
        session,
        FakeD1Client(),
        approval_authority=approval_authority,
        usd_quote_provider=quote_provider,
        connector_factory=CapturingConnector,
    )

    assert connector.session is session
    assert isinstance(connector.job_store, D1HooshaJobStore)
    assert connector.kwargs["spend_budget"] is connector.job_store
    assert connector.kwargs["approval_authority"] is approval_authority
    assert connector.kwargs["usd_quote_provider"] is quote_provider
    assert connector.kwargs["paid_operations_enabled"] is False
