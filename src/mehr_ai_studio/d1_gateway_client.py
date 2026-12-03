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


    @staticmethod
    def _require_name(name: str, value: str) -> None:
        if not isinstance(value, str) or not _NAME_RE.fullmatch(value):
            raise ValueError(f"invalid {name}")

    @staticmethod
    def _require_id(name: str, value: str) -> None:
        if not isinstance(value, str) or not _ID_RE.fullmatch(value):
            raise ValueError(f"invalid {name}")

    @staticmethod
    def _require_positive_int(name: str, value: int) -> None:
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
            raise ValueError(f"{name} must be a positive integer")

    def reserve_image_job(
        self,
        *,
        job_id: str,
        idempotency_key: str,
        request_hash: str,
        catalog_model_id: str,
        provider_model_id: str,
        provider_id: str,
        prompt: str,
        credits_to_reserve: int,
        quote_id: str,
        quote_usd_micros: int,
        pricing_version: str,
        pricing_source: str,
    ) -> dict[str, Any]:
        for name, value in (
            ("job_id", job_id), ("idempotency_key", idempotency_key),
            ("request_hash", request_hash), ("quote_id", quote_id),
        ):
            self._require_id(name, value)
        for name, value in (
            ("catalog_model_id", catalog_model_id),
            ("provider_model_id", provider_model_id),
            ("provider_id", provider_id),
            ("pricing_version", pricing_version),
        ):
            self._require_name(name, value)
        self._require_positive_int("credits_to_reserve", credits_to_reserve)
        if credits_to_reserve > 1_000_000_000:
            raise ValueError("credits_to_reserve exceeds the allowed bound")
        self._require_positive_int("quote_usd_micros", quote_usd_micros)
        if not isinstance(prompt, str) or not 1 <= len(prompt) <= 8000:
            raise ValueError("prompt must contain between 1 and 8000 characters")
        if not isinstance(pricing_source, str) or not 1 <= len(pricing_source) <= 256:
            raise ValueError("invalid pricing_source")
        return self._post_tenant("/internal/v2/image/jobs/reserve", {
            "job_id": job_id,
            "idempotency_key": idempotency_key,
            "request_hash": request_hash,
            "catalog_model_id": catalog_model_id,
            "provider_model_id": provider_model_id,
            "provider_id": provider_id,
            "prompt": prompt,
            "credits_to_reserve": credits_to_reserve,
            "quote_id": quote_id,
            "quote_usd_micros": quote_usd_micros,
            "pricing_version": pricing_version,
            "pricing_source": pricing_source,
        })

    def update_image_job_status(
        self,
        *,
        job_id: str,
        status: str,
        error_code: str | None = None,
        failure_confirmed: bool = False,
        failure_stage: str | None = None,
    ) -> dict[str, Any]:
        self._require_id("job_id", job_id)
        if status not in {"running", "failed", "reconcile_required"}:
            raise ValueError("invalid image job status")
        if status == "failed" and (
            failure_confirmed is not True or failure_stage != "pre_provider"
        ):
            raise ValueError("failed status requires confirmed pre-provider failure")
        payload: dict[str, Any] = {"job_id": job_id, "status": status}
        if error_code is not None:
            self._require_id("error_code", error_code)
            payload["error_code"] = error_code
        if status == "failed":
            payload["failure_confirmed"] = True
            payload["failure_stage"] = "pre_provider"
        return self._post_tenant("/internal/v2/image/jobs/status", payload)

    def record_image_asset(
        self,
        *,
        asset_id: str,
        job_id: str,
        storage_key: str,
        mime_type: str,
        byte_size: int,
    ) -> dict[str, Any]:
        self._require_id("asset_id", asset_id)
        self._require_id("job_id", job_id)
        parts = storage_key.split("/") if isinstance(storage_key, str) else []
        if (
            not isinstance(storage_key, str)
            or len(storage_key) > 512
            or len(parts) < 2
            or parts[0] != self.tenant_id
            or any(part in {"", ".", ".."} for part in parts[1:])
            or "\\" in storage_key
            or "\x00" in storage_key
        ):
            raise ValueError("storage_key must be a safe tenant-prefixed object key")
        if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
            raise ValueError("unsupported image asset MIME type")
        if isinstance(byte_size, bool) or not isinstance(byte_size, int) or not 0 < byte_size <= 25 * 1024 * 1024:
            raise ValueError("byte_size is outside the allowed range")
        return self._post_tenant("/internal/v2/image/assets/record", {
            "asset_id": asset_id,
            "job_id": job_id,
            "storage_key": storage_key,
            "mime_type": mime_type,
            "byte_size": byte_size,
        })

    def record_image_assets(
        self, *, job_id: str, assets: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Atomically persist all outputs from one image-generation job."""
        self._require_id("job_id", job_id)
        if not isinstance(assets, list) or not 1 <= len(assets) <= 8:
            raise ValueError("assets must contain between 1 and 8 image records")
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for asset in assets:
            if not isinstance(asset, dict):
                raise ValueError("each image asset must be an object")
            asset_id = asset.get("asset_id")
            storage_key = asset.get("storage_key")
            mime_type = asset.get("mime_type")
            byte_size = asset.get("byte_size")
            self._require_id("asset_id", asset_id)
            if asset_id in seen:
                raise ValueError("asset_id values must be unique")
            seen.add(asset_id)
            parts = storage_key.split("/") if isinstance(storage_key, str) else []
            if (
                not isinstance(storage_key, str)
                or len(storage_key) > 512
                or len(parts) < 2
                or parts[0] != self.tenant_id
                or any(part in {"", ".", ".."} for part in parts[1:])
                or "\\\\" in storage_key
                or "\\x00" in storage_key
            ):
                raise ValueError("storage_key must be a safe tenant-prefixed object key")
            if mime_type not in {"image/png", "image/jpeg", "image/webp"}:
                raise ValueError("unsupported asset MIME type")
            if isinstance(byte_size, bool) or not isinstance(byte_size, int) or not 0 < byte_size <= 25 * 1024 * 1024:
                raise ValueError("byte_size is outside the allowed range")
            normalized.append({
                "asset_id": asset_id,
                "storage_key": storage_key,
                "mime_type": mime_type,
                "byte_size": byte_size,
            })
        return self._post_tenant("/internal/v2/image/assets/record", {
            "job_id": job_id,
            "assets": normalized,
        })

    def reserve_hoosha_job(
        self,
        *,
        idempotency_key: str,
        approval_id: str,
        user_id: str,
        tool_name: str,
        request_sha256: str,
        expected_credits: int,
        quote_id: str,
        quote_usd_micros: int,
        provider_id: str,
        model_id: str,
        pricing_version: str,
        pricing_source: str,
    ) -> dict[str, Any]:
        for name, value in (
            ("idempotency_key", idempotency_key), ("approval_id", approval_id),
            ("user_id", user_id), ("quote_id", quote_id),
        ):
            self._require_id(name, value)
        for name, value in (
            ("tool_name", tool_name), ("provider_id", provider_id),
            ("model_id", model_id), ("pricing_version", pricing_version),
        ):
            self._require_name(name, value)
        if not isinstance(request_sha256, str) or not re.fullmatch(r"[a-f0-9]{64}", request_sha256):
            raise ValueError("request_sha256 must be a lowercase SHA-256 hex digest")
        self._require_positive_int("expected_credits", expected_credits)
        if expected_credits > 1_000_000_000:
            raise ValueError("expected_credits exceeds the allowed bound")
        self._require_positive_int("quote_usd_micros", quote_usd_micros)
        if not isinstance(pricing_source, str) or not 1 <= len(pricing_source) <= 256:
            raise ValueError("invalid pricing_source")
        return self._post_tenant("/internal/v2/hoosha/jobs/reserve", {
            "idempotency_key": idempotency_key,
            "approval_id": approval_id,
            "user_id": user_id,
            "tool_name": tool_name,
            "request_sha256": request_sha256,
            "expected_credits": expected_credits,
            "quote_id": quote_id,
            "quote_usd_micros": quote_usd_micros,
            "provider_id": provider_id,
            "model_id": model_id,
            "pricing_version": pricing_version,
            "pricing_source": pricing_source,
        })

    def update_hoosha_job_status(
        self,
        *,
        idempotency_key: str,
        status: str,
        provider_generation_id: str | None = None,
        credits_charged: int | None = None,
        result: Any = None,
        failure_code: str | None = None,
        failure_confirmed: bool = False,
        failure_stage: str | None = None,
    ) -> dict[str, Any]:
        self._require_id("idempotency_key", idempotency_key)
        if status not in {"submitting", "unknown", "submitted", "failed"}:
            raise ValueError("invalid Hoosha job status")
        payload: dict[str, Any] = {"idempotency_key": idempotency_key, "status": status}
        if provider_generation_id is not None:
            self._require_id("provider_generation_id", provider_generation_id)
            payload["provider_generation_id"] = provider_generation_id
        if credits_charged is not None:
            if isinstance(credits_charged, bool) or not isinstance(credits_charged, int) or credits_charged < 0:
                raise ValueError("credits_charged must be a non-negative integer")
            payload["credits_charged"] = credits_charged
        if result is not None:
            try:
                encoded_result = json.dumps(result, ensure_ascii=False, separators=(",", ":"))
            except (TypeError, ValueError) as exc:
                raise ValueError("result must be JSON-serializable") from exc
            if len(encoded_result) > 8192:
                raise ValueError("result exceeds 8192 characters")
            payload["result"] = result
        if failure_code is not None:
            self._require_id("failure_code", failure_code)
            payload["failure_code"] = failure_code
        if status == "failed":
            if failure_confirmed is not True or failure_stage != "pre_provider":
                raise ValueError("failed status requires confirmed pre-provider failure")
            payload["failure_confirmed"] = True
            payload["failure_stage"] = "pre_provider"
        return self._post_tenant("/internal/v2/hoosha/jobs/status", payload)

    def list_spend_reconciliation(
        self, *, state: str | None = None, limit: int = 50
    ) -> dict[str, Any]:
        if state is not None and state not in {"reserved", "unknown", "settled", "released"}:
            raise ValueError("invalid spend reconciliation state")
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        payload: dict[str, Any] = {"limit": limit}
        if state is not None:
            payload["state"] = state
        return self._post_tenant("/internal/v2/reconciliation/spend", payload)


    def get_image_job(self, *, job_id: str) -> dict[str, Any]:
        self._require_id("job_id", job_id)
        return self._post_tenant("/internal/v2/image/jobs/get", {"job_id": job_id})

    def get_hoosha_job(self, *, idempotency_key: str) -> dict[str, Any]:
        self._require_id("idempotency_key", idempotency_key)
        return self._post_tenant(
            "/internal/v2/hoosha/jobs/get",
            {"idempotency_key": idempotency_key},
        )

    def list_image_assets(self, *, limit: int = 50) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        return self._post_tenant("/internal/v2/image/assets/list", {"limit": limit})

    def get_image_asset(self, *, asset_id: str) -> dict[str, Any]:
        self._require_id("asset_id", asset_id)
        return self._post_tenant("/internal/v2/image/assets/get", {"asset_id": asset_id})

    def get_image_credit_balance(self) -> dict[str, Any]:
        return self._post_tenant("/internal/v2/image/credits/balance", {})

    def list_hoosha_reconciliation_candidates(
        self, *, limit: int = 50, statuses: tuple[str, ...] = ("prepared", "submitting", "unknown")
    ) -> dict[str, Any]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        allowed = {"prepared", "submitting", "unknown"}
        if (
            not isinstance(statuses, tuple)
            or not 1 <= len(statuses) <= 3
            or len(set(statuses)) != len(statuses)
            or any(status not in allowed for status in statuses)
        ):
            raise ValueError("statuses must be a unique tuple of reconciliation states")
        return self._post_tenant(
            "/internal/v2/hoosha/jobs/reconcile",
            {"limit": limit, "statuses": list(statuses)},
        )
