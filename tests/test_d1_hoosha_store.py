from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from mehr_ai_studio.d1_hoosha_store import D1HooshaJobStore, D1HooshaStoreError
from mehr_ai_studio.hoosha_mcp import MediaJob
from mehr_ai_studio.hoosha_spend import TrustedUsdQuote


@dataclass(frozen=True)\nclass MediaJob:\n    tenant_id: str\n    user_id: str\n    idempotency_key: str\n    tool_name: str\n    request_sha256: str\n    expected_credits: int\n    approval_id: str\n    quote_id: str\n    status: str = "prepared"\n    provider_generation_id: str | None = None\n    credits_charged: int | None = None\n    result: object | None = None\n    failure_code: str | None = None\n\n\n@dataclass(frozen=True)\nclass TrustedUsdQuote:\n    quote_id: str\n    tool_name: str\n    provider_id: str\n    model_id: str\n    pricing_version: str\n    pricing_source: str\n    max_usd_micros: int\n    expires_at: datetime\n\n\nclass FakeD1Client:
    tenant_id = "tenant-a"

    def __init__(self):
        self.reservation = {"ok": True, "status": "prepared", "reused": False}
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

    def reserve_hoosha_job(self, **kwargs):
        self.calls.append(("reserve", kwargs))
        return self.reservation

    def update_hoosha_job_status(self, **kwargs):
        self.calls.append(("update", kwargs))
        self.job.update(kwargs)
        return {"ok": True}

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


def test_duplicate_reservation_is_not_reported_as_new():
    client = FakeD1Client()
    client.reservation = {"ok": True, "status": "prepared", "reused": True}
    store = D1HooshaJobStore(client)
    assert not asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=store))


def test_reserve_fails_closed_without_quote_or_d1_budget_marker():
    store = D1HooshaJobStore(FakeD1Client())
    with pytest.raises(D1HooshaStoreError):
        asyncio.run(store.reserve(sample_job(), usd_quote=None, spend_budget=store))
    with pytest.raises(D1HooshaStoreError):
        asyncio.run(store.reserve(sample_job(), usd_quote=sample_quote(), spend_budget=object()))


def test_update_persists_submitting_and_unknown_states():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = sample_job()
    asyncio.run(store.update(job.__class__(**{**job.__dict__, "status": "submitting"})))
    asyncio.run(store.update(job.__class__(**{**job.__dict__, "status": "unknown", "failure_code": "provider_response_unknown"})))
    assert [call[1]["status"] for call in client.calls] == ["submitting", "unknown"]


def test_get_and_reconciliation_restore_tenant_scoped_media_jobs():
    client = FakeD1Client()
    store = D1HooshaJobStore(client)
    job = asyncio.run(store.get("tenant-a", "idem-1"))
    assert job is not None and job.approval_id == "approval-1"
    assert asyncio.run(store.list_reconciliation_candidates(25))[0].idempotency_key == "idem-1"
    with pytest.raises(D1HooshaStoreError, match="tenant_scope_mismatch"):
        asyncio.run(store.get("tenant-b", "idem-1"))


def test_job_read_requires_complete_identity_fields():
    client = FakeD1Client()
    del client.job["approval_id"]
    store = D1HooshaJobStore(client)
    with pytest.raises(D1HooshaStoreError, match="missing_required_fields"):
        asyncio.run(store.get("tenant-a", "idem-1"))
