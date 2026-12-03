"""Typed server-to-server client for the D1 staging gateway.

This client is intentionally not wired into production job flows until the
SQLite-to-D1 transaction and reconciliation design is approved and tested.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

import httpx

from .d1_signing import build_tenant_signature_headers

_ID_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}")
_NAME_RE = re.compile(r"[a-zA-Z0-9@][a-zA-Z0-9._:/@+-]{0,127}")


class D1GatewayError(RuntimeError):
    """Gateway request failed or returned an invalid response."""

    def __init__(self, message: str, *, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class D1GatewayClient:
    """Authenticated typed client; never exposes a generic SQL or arbitrary-path API."""

    def __init__(
        self,
        *,
        base_url: str,
        gateway_token: str,
        tenant_signing_secret: str,
        tenant_id: str,
        timeout_seconds: float = 10.0,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        if not isinstance(base_url, str) or not base_url.startswith("https://"):
            raise ValueError("D1 gateway base_url must use HTTPS")
        if len(gateway_token) < 32:
            raise ValueError("GATEWAY_TOKEN must contain at least 32 characters")
        if len(tenant_signing_secret) < 32:
            raise ValueError("TENANT_SIGNING_SECRET must contain at least 32 characters")
        if not isinstance(tenant_id, str) or not _ID_RE.fullmatch(tenant_id):
            raise ValueError("invalid tenant_id")
        if not 0 < timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be greater than 0 and at most 60")
        self.base_url = base_url.rstrip("/")
        self.gateway_token = gateway_token
        self.tenant_signing_secret = tenant_signing_secret
        self.tenant_id = tenant_id
        self.timeout_seconds = timeout_seconds
        self._transport = transport

    @classmethod
    def from_env(cls, *, tenant_id: str, transport: httpx.BaseTransport | None = None):
        return cls(
            base_url=os.getenv("MEHR_D1_GATEWAY_URL", ""),
            gateway_token=os.getenv("GATEWAY_TOKEN", ""),
            tenant_signing_secret=os.getenv("TENANT_SIGNING_SECRET", ""),
            tenant_id=tenant_id,
            transport=transport,
        )

    def _post_tenant(self, path: str, payload: dict[str, Any]) -> dict[str, Any]:
        raw = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
        headers = {
            "Authorization": f"Bearer {self.gateway_token}",
            "Content-Type": "application/json",
            **build_tenant_signature_headers(
                "POST", path, self.tenant_id, raw, self.tenant_signing_secret
            ),
        }
        try:
            with httpx.Client(
                timeout=self.timeout_seconds, transport=self._transport
            ) as client:
                response = client.post(self.base_url + path, content=raw, headers=headers)
        except httpx.HTTPError as exc:
            # Network errors are ambiguous: callers must reconcile; never retry a paid action here.
            raise D1GatewayError("gateway_transport_outcome_unknown") from exc
        try:
            data = response.json()
        except ValueError as exc:
            raise D1GatewayError(
                "gateway_returned_invalid_json", status_code=response.status_code
            ) from exc
        if not isinstance(data, dict):
            raise D1GatewayError(
                "gateway_returned_invalid_payload", status_code=response.status_code
            )
        if not response.is_success or data.get("ok") is not True:
            code = data.get("error")
            safe_code = code if isinstance(code, str) and _ID_RE.fullmatch(code) else "gateway_request_failed"
            raise D1GatewayError(safe_code, status_code=response.status_code)
        return data

    def reserve_job(
        self,
        *,
        job_id: str,
        idempotency_key: str,
        request_hash: str,
        tool: str,
        provider: str,
        model: str,
        quote_usd_micros: int,
    ) -> dict[str, Any]:
        for name, value in (("job_id", job_id), ("idempotency_key", idempotency_key),
                            ("request_hash", request_hash)):
            if not isinstance(value, str) or not _ID_RE.fullmatch(value):
                raise ValueError(f"invalid {name}")
        for name, value in (("tool", tool), ("provider", provider), ("model", model)):
            if not isinstance(value, str) or not _NAME_RE.fullmatch(value):
                raise ValueError(f"invalid {name}")
        if isinstance(quote_usd_micros, bool) or not isinstance(quote_usd_micros, int) or quote_usd_micros <= 0:
            raise ValueError("quote_usd_micros must be a positive integer")
        return self._post_tenant("/internal/v1/jobs/reserve", {
            "job_id": job_id,
            "idempotency_key": idempotency_key,
            "request_hash": request_hash,
            "tool": tool,
            "provider": provider,
            "model": model,
            "quote_usd_micros": quote_usd_micros,
        })

    def update_job_status(
        self, *, job_id: str, status: str, failure_confirmed: bool = False
    ) -> dict[str, Any]:
        if not isinstance(job_id, str) or not _ID_RE.fullmatch(job_id):
            raise ValueError("invalid job_id")
        if status not in {"submitting", "unknown", "submitted", "failed"}:
            raise ValueError("invalid job status")
        if status == "failed" and failure_confirmed is not True:
            raise ValueError("failed status requires confirmed failure")
        return self._post_tenant("/internal/v1/jobs/status", {
            "job_id": job_id,
            "status": status,
            "failure_confirmed": failure_confirmed,
        })
