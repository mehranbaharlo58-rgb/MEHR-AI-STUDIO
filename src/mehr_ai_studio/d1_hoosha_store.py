"""Async adapter from the Hoosha durable-job protocol to the typed D1 gateway.

D1 owns the atomic job + USD reservation transaction. This adapter deliberately
does not fall back to SQLite and does not retry ambiguous gateway outcomes.
"""
from __future__ import annotations

import asyncio
from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .d1_gateway_client import D1GatewayError

if TYPE_CHECKING:
    from .d1_gateway_client import D1GatewayClient
    from .hoosha_mcp import MediaJob
    from .hoosha_spend import TrustedUsdQuote


@dataclass(frozen=True)
class D1HooshaMediaJob:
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
    result: Any = None
    failure_code: str | None = None


class D1HooshaStoreError(RuntimeError):
    """D1 response could not be safely interpreted as a Hoosha job."""


class D1HooshaJobStore:
    """Tenant-scoped async DurableJobStore backed by the D1 v2 gateway.

    Pass this object as both `job_store` and `spend_budget` to the Hoosha
    connector. The latter is a capability marker: D1 performs the USD
    reservation atomically with the job insert, so a second local budget
    reservation would be incorrect.
    """

    manages_usd_spend = True

    def __init__(self, client: D1GatewayClient) -> None:
        required = (
            "tenant_id", "reserve_hoosha_job", "update_hoosha_job_status",
            "get_hoosha_job", "list_hoosha_reconciliation_candidates",
        )
        if any(not hasattr(client, name) for name in required):
            raise TypeError("client must implement the typed D1 Hoosha gateway methods")
        self._client = client

    async def reserve(
        self,
        job: MediaJob,
        *,
        usd_quote: TrustedUsdQuote | None = None,
        spend_budget: Any | None = None,
    ) -> bool:
        if usd_quote is None or spend_budget is not self:
            raise D1HooshaStoreError("d1_store_requires_trusted_quote_and_self_budget_marker")
        model_id = usd_quote.model_id
        if usd_quote.tool_name != job.tool_name:
            raise D1HooshaStoreError("quote_tool_does_not_match_job")
        result = await asyncio.to_thread(
            self._client.reserve_hoosha_job,
            idempotency_key=job.idempotency_key,
            approval_id=job.approval_id,
            user_id=job.user_id,
            tool_name=job.tool_name,
            request_sha256=job.request_sha256,
            expected_credits=job.expected_credits,
            quote_id=usd_quote.quote_id,
            quote_usd_micros=usd_quote.max_usd_micros,
            provider_id=usd_quote.provider_id,
            model_id=model_id,
            pricing_version=usd_quote.pricing_version,
            pricing_source=usd_quote.pricing_source,
        )
        if not isinstance(result, Mapping) or result.get("ok") is not True:
            raise D1HooshaStoreError("d1_reservation_response_invalid")
        if result.get("reused") is True:
            return False
        if result.get("status") != "prepared":
            raise D1HooshaStoreError("d1_reservation_not_prepared")
        return True

    async def update(self, job: MediaJob) -> None:
        if job.status not in {"submitting", "unknown", "submitted", "failed"}:
            raise D1HooshaStoreError("unsupported_d1_hoosha_job_transition")
        kwargs: dict[str, Any] = {
            "idempotency_key": job.idempotency_key,
            "status": job.status,
        }
        if job.provider_generation_id is not None:
            kwargs["provider_generation_id"] = job.provider_generation_id
        if job.credits_charged is not None:
            kwargs["credits_charged"] = job.credits_charged
        if job.result is not None:
            kwargs["result"] = job.result
        if job.failure_code is not None:
            kwargs["failure_code"] = job.failure_code
        if job.status == "failed":
            kwargs.update(failure_confirmed=True, failure_stage="pre_provider")
        result = await asyncio.to_thread(self._client.update_hoosha_job_status, **kwargs)
        if not isinstance(result, Mapping) or result.get("ok") is not True:
            raise D1HooshaStoreError("d1_status_update_response_invalid")

    async def get(self, tenant_id: str, idempotency_key: str) -> MediaJob | None:
        if tenant_id != self._client.tenant_id:
            raise D1HooshaStoreError("tenant_scope_mismatch")
        try:
            result = await asyncio.to_thread(
                self._client.get_hoosha_job, idempotency_key=idempotency_key
            )
        except D1GatewayError as exc:
            if exc.status_code == 404:
                return None
            raise
        job_data = result.get("job") if isinstance(result, Mapping) else None
        if not isinstance(job_data, Mapping):
            raise D1HooshaStoreError("d1_job_read_response_invalid")
        return self._to_job(tenant_id, job_data)

    async def list_reconciliation_candidates(self, limit: int = 100) -> list[MediaJob]:
        result = await asyncio.to_thread(
            self._client.list_hoosha_reconciliation_candidates, limit=limit
        )
        items = result.get("items") if isinstance(result, Mapping) else None
        if not isinstance(items, list):
            raise D1HooshaStoreError("d1_reconciliation_response_invalid")
        return [self._to_job(self._client.tenant_id, item) for item in items]

    @staticmethod
    def _to_job(tenant_id: str, data: Mapping[str, Any]) -> MediaJob:
        required = (
            "idempotency_key", "user_id", "tool_name", "request_sha256",
            "expected_credits", "approval_id", "quote_id", "status",
        )
        if any(key not in data for key in required):
            raise D1HooshaStoreError("d1_job_record_missing_required_fields")
        try:
            return D1HooshaMediaJob(
                tenant_id=tenant_id,
                user_id=str(data["user_id"]),
                idempotency_key=str(data["idempotency_key"]),
                tool_name=str(data["tool_name"]),
                request_sha256=str(data["request_sha256"]),
                expected_credits=int(data["expected_credits"]),
                approval_id=str(data["approval_id"]),
                quote_id=str(data["quote_id"]),
                status=str(data["status"]),
                provider_generation_id=data.get("provider_generation_id"),
                credits_charged=data.get("credits_charged"),
                result=data.get("result"),
                failure_code=data.get("failure_code"),
            )
        except (TypeError, ValueError) as exc:
            raise D1HooshaStoreError("d1_job_record_invalid") from exc
