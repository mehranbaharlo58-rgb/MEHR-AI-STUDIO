"""Approval-gated Hoosha MCP tool boundary.

This module deliberately does not implement OAuth or assume provider schemas.
The caller supplies an authenticated MCP session and a tenant-scoped durable
job store. OAuth discovery and the live provider handshake remain staging gates.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
import re
import secrets
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol

from .hoosha_spend import (
    HooshaSpendError,
    HooshaSpendLimits,
    SQLiteHooshaSpendBudget,
    TrustedUsdQuote,
)

READ_ONLY_TOOLS = frozenset({
    "list_models", "get_credits", "list_generations", "get_generation",
})
PAID_TOOLS = frozenset({
    "generate_image", "generate_video", "generate_music", "generate_speech",
})
EXPECTED_TOOLS = READ_ONLY_TOOLS | PAID_TOOLS


class HooshaMCPError(RuntimeError):
    """Base error for the Hoosha MCP boundary."""


class ToolContractError(HooshaMCPError):
    """The remote MCP tool catalogue does not match the supported contract."""


class ApprovalRequiredError(HooshaMCPError):
    """A paid operation lacks a current, matching user approval."""


class DuplicateOrAmbiguousJobError(HooshaMCPError):
    """An idempotency key already exists; callers must reconcile, not resubmit."""


class MCPToolSession(Protocol):
    async def list_tools(self) -> Any: ...
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any: ...


class DurableJobStore(Protocol):
    """Atomic store with unique (tenant_id,idempotency_key) and approval_id constraints."""

    async def reserve(self, job: MediaJob, *, usd_quote: TrustedUsdQuote | None = None, spend_budget: Any | None = None) -> bool:
        """Atomically consume approval_id and reserve the tenant idempotency key."""
        ...

    async def update(self, job: MediaJob) -> None: ...

    async def get(self, tenant_id: str, idempotency_key: str) -> MediaJob | None: ...


@dataclass(frozen=True)
class TrustedCostQuote:
    """Internal credit quote only; credits are not USD and do not cap provider spend.

    Paid operations require a separate authoritative USD quote and budget guard.
    """

    tool_name: str
    credits: int
    quote_id: str
    expires_at: datetime


@dataclass(frozen=True)
class ApprovalReceipt:
    """Opaque signed approval token. Callers cannot manufacture a valid receipt."""

    token: str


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
    result: Any = None
    failure_code: str | None = None


def _canonical_hash(value: Mapping[str, Any]) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _tools_from_result(result: Any) -> list[Any]:
    tools = result.get("tools") if isinstance(result, dict) else getattr(result, "tools", None)
    if not isinstance(tools, list):
        raise ToolContractError("mcp_list_tools_response_invalid")
    return tools


_SCHEMA_ANNOTATIONS = frozenset({
    "$schema", "$id", "title", "description", "default", "examples",
    "deprecated", "readOnly", "writeOnly",
})
_SCHEMA_KEYWORDS = _SCHEMA_ANNOTATIONS | frozenset({
    "type", "properties", "required", "additionalProperties", "enum", "const",
    "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf",
    "minLength", "maxLength", "pattern", "minItems", "maxItems", "uniqueItems",
    "items", "minProperties", "maxProperties",
})
_JSON_TYPES = frozenset({"object", "array", "string", "integer", "number", "boolean", "null"})


def _validate_schema_node(schema: Any, path: str) -> None:
    if not isinstance(schema, Mapping):
        raise ToolContractError(f"invalid_input_schema:{path}")
    unsupported = set(schema) - _SCHEMA_KEYWORDS
    if unsupported:
        raise ToolContractError(f"unsupported_schema_keyword:{path}:{min(unsupported)}")
    value_type = schema.get("type")
    if not isinstance(value_type, str) or value_type not in _JSON_TYPES:
        raise ToolContractError(f"unsupported_schema_type:{path}")
    if "enum" in schema and (
        not isinstance(schema["enum"], list) or not schema["enum"]
    ):
        raise ToolContractError(f"invalid_schema_enum:{path}")
    if value_type == "object":
        properties = schema.get("properties", {})
        required = schema.get("required", [])
        if not isinstance(properties, Mapping) or not isinstance(required, list):
            raise ToolContractError(f"invalid_object_schema:{path}")
        if any(not isinstance(key, str) for key in properties):
            raise ToolContractError(f"invalid_property_name:{path}")
        if any(not isinstance(key, str) or key not in properties for key in required):
            raise ToolContractError(f"invalid_required_fields:{path}")
        additional = schema.get("additionalProperties", True)
        if not isinstance(additional, bool) and not isinstance(additional, Mapping):
            raise ToolContractError(f"invalid_additional_properties:{path}")
        for key, child in properties.items():
            _validate_schema_node(child, f"{path}.{key}")
        if isinstance(additional, Mapping):
            _validate_schema_node(additional, f"{path}.*")
    if value_type == "array":
        if "items" not in schema:
            raise ToolContractError(f"array_items_schema_required:{path}")
        _validate_schema_node(schema["items"], f"{path}[]")
    for key in ("minLength", "maxLength", "minItems", "maxItems",
                "minProperties", "maxProperties"):
        if key in schema and (
            isinstance(schema[key], bool) or not isinstance(schema[key], int) or schema[key] < 0
        ):
            raise ToolContractError(f"invalid_schema_bound:{path}:{key}")
    for key in ("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "multipleOf"):
        if key in schema and (
            isinstance(schema[key], bool)
            or not isinstance(schema[key], (int, float))
            or not math.isfinite(schema[key])
        ):
            raise ToolContractError(f"invalid_schema_bound:{path}:{key}")
    if schema.get("multipleOf", 1) <= 0:
        raise ToolContractError(f"invalid_schema_bound:{path}:multipleOf")
    if "minLength" in schema and "maxLength" in schema and schema["minLength"] > schema["maxLength"]:
        raise ToolContractError(f"invalid_schema_bound:{path}:length")
    if "minItems" in schema and "maxItems" in schema and schema["minItems"] > schema["maxItems"]:
        raise ToolContractError(f"invalid_schema_bound:{path}:items")
    if "minProperties" in schema and "maxProperties" in schema and schema["minProperties"] > schema["maxProperties"]:
        raise ToolContractError(f"invalid_schema_bound:{path}:properties")
    if "uniqueItems" in schema and not isinstance(schema["uniqueItems"], bool):
        raise ToolContractError(f"invalid_schema_bound:{path}:uniqueItems")
    if "pattern" in schema:
        if not isinstance(schema["pattern"], str):
            raise ToolContractError(f"invalid_schema_pattern:{path}")
        try:
            re.compile(schema["pattern"])
        except re.error as exc:
            raise ToolContractError(f"invalid_schema_pattern:{path}") from exc


def _matches_json_type(value: Any, value_type: str) -> bool:
    if value_type == "object":
        return isinstance(value, Mapping)
    if value_type == "array":
        return isinstance(value, list)
    if value_type == "string":
        return isinstance(value, str)
    if value_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if value_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    if value_type == "boolean":
        return isinstance(value, bool)
    if value_type == "null":
        return value is None
    return False


def _validate_json_value(value: Any, schema: Mapping[str, Any], path: str = "$") -> None:
    value_type = schema["type"]
    if not _matches_json_type(value, value_type):
        raise ToolContractError(f"argument_type_invalid:{path}:{value_type}")
    if "enum" in schema and not any(
        type(value) is type(candidate) and value == candidate for candidate in schema["enum"]
    ):
        raise ToolContractError(f"argument_enum_invalid:{path}")
    if "const" in schema and not (
        type(value) is type(schema["const"]) and value == schema["const"]
    ):
        raise ToolContractError(f"argument_const_invalid:{path}")
    if value_type == "object":
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", []) if key not in value]
        if missing:
            raise ToolContractError(f"missing_required_arguments:{path}")
        if "minProperties" in schema and len(value) < schema["minProperties"]:
            raise ToolContractError(f"too_few_properties:{path}")
        if "maxProperties" in schema and len(value) > schema["maxProperties"]:
            raise ToolContractError(f"too_many_properties:{path}")
        additional = schema.get("additionalProperties", True)
        for key, item in value.items():
            if key in properties:
                _validate_json_value(item, properties[key], f"{path}.{key}")
            elif additional is False:
                raise ToolContractError(f"unknown_arguments:{path}.{key}")
            elif isinstance(additional, Mapping):
                _validate_json_value(item, additional, f"{path}.{key}")
    elif value_type == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            raise ToolContractError(f"too_few_items:{path}")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            raise ToolContractError(f"too_many_items:{path}")
        if schema.get("uniqueItems") is True:
            encoded = [json.dumps(item, sort_keys=True, separators=(",", ":"), ensure_ascii=False) for item in value]
            if len(encoded) != len(set(encoded)):
                raise ToolContractError(f"duplicate_array_items:{path}")
        for index, item in enumerate(value):
            _validate_json_value(item, schema["items"], f"{path}[{index}]")
    elif value_type == "string":
        if "minLength" in schema and len(value) < schema["minLength"]:
            raise ToolContractError(f"string_too_short:{path}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            raise ToolContractError(f"string_too_long:{path}")
        if "pattern" in schema and re.search(schema["pattern"], value) is None:
            raise ToolContractError(f"string_pattern_invalid:{path}")
    elif value_type in {"integer", "number"}:
        for key, predicate in (
            ("minimum", lambda v, b: v >= b),
            ("maximum", lambda v, b: v <= b),
            ("exclusiveMinimum", lambda v, b: v > b),
            ("exclusiveMaximum", lambda v, b: v < b),
        ):
            if key in schema and not predicate(value, schema[key]):
                raise ToolContractError(f"numeric_bound_exceeded:{path}:{key}")
        if "multipleOf" in schema and not math.isclose(value / schema["multipleOf"], round(value / schema["multipleOf"]), rel_tol=1e-9, abs_tol=1e-9):
            raise ToolContractError(f"numeric_multiple_invalid:{path}")


def _validate_tool_schema(tool: Any) -> None:
    name = tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
    schema = tool.get("inputSchema") if isinstance(tool, dict) else getattr(tool, "inputSchema", None)
    if not isinstance(name, str) or not isinstance(schema, Mapping):
        raise ToolContractError("mcp_tool_definition_invalid")
    if schema.get("type") != "object":
        raise ToolContractError(f"unsupported_input_schema:{name}")
    _validate_schema_node(schema, name)


def _validate_arguments(tool: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
    _validate_tool_schema(tool)
    if not isinstance(arguments, Mapping):
        raise ToolContractError("arguments_must_be_object")
    schema = tool.get("inputSchema") if isinstance(tool, dict) else tool.inputSchema
    _validate_json_value(arguments, schema)
    return dict(arguments)




class SQLiteDurableJobStore:
    """Single-instance durable job store with atomic idempotency and receipt consumption."""

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS hoosha_media_jobs (
                    tenant_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    approval_id TEXT NOT NULL UNIQUE,
                    user_id TEXT NOT NULL,
                    tool_name TEXT NOT NULL,
                    request_sha256 TEXT NOT NULL,
                    expected_credits INTEGER NOT NULL CHECK(expected_credits > 0),
                    quote_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    provider_generation_id TEXT,
                    credits_charged INTEGER,
                    result_json TEXT,
                    failure_code TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, idempotency_key)
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_hoosha_jobs_recovery "
                "ON hoosha_media_jobs(status, updated_at)"
            )

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    async def reserve(
        self, job: MediaJob, *, usd_quote: TrustedUsdQuote | None = None,
        spend_budget: Any | None = None,
    ) -> bool:
        if (usd_quote is None) != (spend_budget is None):
            raise HooshaSpendError("quote_and_spend_budget_must_be_configured_together")
        now = datetime.now(UTC).isoformat()
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            if spend_budget is not None and usd_quote is not None:
                spend_budget.ensure_schema(db)
                spend_budget.reserve_on(
                    db, tenant_id=job.tenant_id, job_id=job.idempotency_key,
                    quote=usd_quote,
                )
            db.execute(
                """
                INSERT INTO hoosha_media_jobs (
                    tenant_id, idempotency_key, approval_id, user_id, tool_name,
                    request_sha256, expected_credits, quote_id, status,
                    provider_generation_id, credits_charged, result_json,
                    failure_code, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, NULL, NULL, ?, ?)
                """,
                (
                    job.tenant_id, job.idempotency_key, job.approval_id,
                    job.user_id, job.tool_name, job.request_sha256,
                    job.expected_credits, job.quote_id, job.status, now, now,
                ),
            )
            db.commit()
            return True
        except sqlite3.IntegrityError:
            db.rollback()
            return False
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    async def update(self, job: MediaJob) -> None:
        try:
            result_json = (
                json.dumps(job.result, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
                if job.result is not None else None
            )
        except (TypeError, ValueError) as exc:
            raise HooshaMCPError("job_result_not_json_serializable") from exc
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            cursor = db.execute(
                """
                UPDATE hoosha_media_jobs
                SET status=?, provider_generation_id=?, credits_charged=?,
                    result_json=?, failure_code=?, updated_at=?
                WHERE tenant_id=? AND idempotency_key=? AND approval_id=?
                """,
                (
                    job.status, job.provider_generation_id, job.credits_charged,
                    result_json, job.failure_code, datetime.now(UTC).isoformat(),
                    job.tenant_id, job.idempotency_key, job.approval_id,
                ),
            )
            if cursor.rowcount != 1:
                raise HooshaMCPError("durable_job_not_found_for_update")
            if job.status in {"unknown", "submitted"}:
                db.execute(
                    "UPDATE hoosha_usd_reservations SET state='unknown' "
                    "WHERE tenant_id=? AND job_id=? AND state='reserved'",
                    (job.tenant_id, job.idempotency_key),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    async def get(self, tenant_id: str, idempotency_key: str) -> MediaJob | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM hoosha_media_jobs WHERE tenant_id=? AND idempotency_key=?",
                (tenant_id, idempotency_key),
            ).fetchone()
        if row is None:
            return None
        return MediaJob(
            tenant_id=row["tenant_id"],
            user_id=row["user_id"],
            idempotency_key=row["idempotency_key"],
            tool_name=row["tool_name"],
            request_sha256=row["request_sha256"],
            expected_credits=row["expected_credits"],
            approval_id=row["approval_id"],
            quote_id=row["quote_id"],
            status=row["status"],
            provider_generation_id=row["provider_generation_id"],
            credits_charged=row["credits_charged"],
            result=json.loads(row["result_json"]) if row["result_json"] else None,
            failure_code=row["failure_code"],
        )

    def list_spend_reconciliation(self, limit: int = 50) -> list[dict[str, Any]]:
        with closing(self._connect()) as db:
            budget = SQLiteHooshaSpendBudget(HooshaSpendLimits(1, 1, 1, 1, 1))
            budget.ensure_schema(db)
            return budget.list_pending(db, limit)

    def settle_spend(
        self, *, tenant_id: str, job_id: str, actual_usd_micros: int,
        evidence_reference: str, actor_id: str,
    ) -> dict[str, Any]:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            budget = SQLiteHooshaSpendBudget(HooshaSpendLimits(1, 1, 1, 1, 1))
            budget.ensure_schema(db)
            result = budget.settle_on(
                db, tenant_id=tenant_id, job_id=job_id,
                actual_usd_micros=actual_usd_micros,
                evidence_reference=evidence_reference, actor_id=actor_id,
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    async def list_reconciliation_candidates(self, limit: int = 100) -> list[MediaJob]:
        if isinstance(limit, bool) or not isinstance(limit, int):
            raise TypeError("limit must be an integer")
        if not 1 <= limit <= 500:
            raise ValueError("limit must be between 1 and 500")
        with closing(self._connect()) as db:
            rows = db.execute(
                """
                SELECT tenant_id, idempotency_key FROM hoosha_media_jobs
                WHERE status IN ('prepared', 'submitting', 'unknown')
                ORDER BY updated_at ASC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        candidates = []
        for row in rows:
            job = await self.get(row["tenant_id"], row["idempotency_key"])
            if job is not None:
                candidates.append(job)
        return candidates


class ApprovalAuthority:
    """Server-only HMAC issuer for one-time, quote-bound approval receipts."""

    def __init__(self, secret: bytes, *, max_ttl_seconds: int = 900) -> None:
        if not isinstance(secret, bytes) or len(secret) < 32:
            raise ValueError("approval signing secret must contain at least 32 bytes")
        if (
            isinstance(max_ttl_seconds, bool)
            or not isinstance(max_ttl_seconds, int)
            or not 1 <= max_ttl_seconds <= 900
        ):
            raise ValueError("approval max TTL must be between 1 and 900 seconds")
        self._secret = secret
        self._max_ttl_seconds = max_ttl_seconds

    @classmethod
    def from_env(cls) -> ApprovalAuthority:
        import os

        raw = os.getenv("HOOSHA_APPROVAL_SIGNING_SECRET", "")
        if not raw:
            raise RuntimeError("HOOSHA_APPROVAL_SIGNING_SECRET is required")
        return cls(raw.encode("utf-8"))

    def issue(
        self,
        *,
        tenant_id: str,
        user_id: str,
        tool_name: str,
        arguments: Mapping[str, Any],
        quote: TrustedCostQuote,
        usd_quote: TrustedUsdQuote,
    ) -> ApprovalReceipt:
        now = datetime.now(UTC)
        if (
            not tenant_id
            or not user_id
            or tool_name not in PAID_TOOLS
            or quote.tool_name != tool_name
            or isinstance(quote.credits, bool)
            or not isinstance(quote.credits, int)
            or quote.credits <= 0
            or not quote.quote_id
            or quote.expires_at.tzinfo is None
            or quote.expires_at <= now
        ):
            raise ApprovalRequiredError("trusted_current_provider_quote_required")
        model_id = arguments.get("model")
        try:
            usd_quote.validate(tool_name=tool_name, model_id=model_id)
        except (HooshaSpendError, TypeError) as exc:
            raise ApprovalRequiredError("trusted_current_usd_quote_required") from exc
        expires_at = min(
            quote.expires_at,
            usd_quote.expires_at,
            now + timedelta(seconds=self._max_ttl_seconds),
        )
        claims = {
            "v": 1,
            "approval_id": secrets.token_urlsafe(24),
            "tenant_id": tenant_id,
            "user_id": user_id,
            "tool_name": tool_name,
            "request_sha256": _canonical_hash(arguments),
            "quoted_credits": quote.credits,
            "quote_id": quote.quote_id,
            "usd_quote_id": usd_quote.quote_id,
            "usd_provider_id": usd_quote.provider_id,
            "usd_model_id": usd_quote.model_id,
            "usd_pricing_version": usd_quote.pricing_version,
            "usd_pricing_source": usd_quote.pricing_source,
            "usd_max_micros": usd_quote.max_usd_micros,
            "usd_expires_at": usd_quote.expires_at.isoformat(),
            "issued_at": now.isoformat(),
            "expires_at": expires_at.isoformat(),
        }
        payload = base64.urlsafe_b64encode(
            json.dumps(claims, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).rstrip(b"=").decode("ascii")
        signature = hmac.new(
            self._secret, payload.encode("ascii"), hashlib.sha256
        ).digest()
        encoded_signature = base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii")
        return ApprovalReceipt(f"{payload}.{encoded_signature}")

    def verify(
        self,
        receipt: ApprovalReceipt | None,
        *,
        tenant_id: str,
        user_id: str,
        tool_name: str,
        request_sha256: str,
        expected_credits: int,
    ) -> dict[str, Any]:
        if (
            not isinstance(receipt, ApprovalReceipt)
            or not isinstance(receipt.token, str)
            or not 1 <= len(receipt.token) <= 8192
        ):
            raise ApprovalRequiredError("signed_current_matching_approval_required")
        try:
            payload, encoded_signature = receipt.token.split(".", 1)
            signature = base64.urlsafe_b64decode(
                encoded_signature + "=" * (-len(encoded_signature) % 4)
            )
            expected_signature = hmac.new(
                self._secret, payload.encode("ascii"), hashlib.sha256
            ).digest()
            if not hmac.compare_digest(signature, expected_signature):
                raise ValueError("signature")
            raw = base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4))
            claims = json.loads(raw)
            if not isinstance(claims, dict):
                raise TypeError("claims")
            issued_at = datetime.fromisoformat(claims["issued_at"])
            expires_at = datetime.fromisoformat(claims["expires_at"])
        except (ValueError, KeyError, TypeError, UnicodeDecodeError, binascii.Error, json.JSONDecodeError) as exc:
            raise ApprovalRequiredError("invalid_approval_receipt") from exc
        now = datetime.now(UTC)
        if (
            claims.get("v") != 1
            or claims.get("tenant_id") != tenant_id
            or claims.get("user_id") != user_id
            or claims.get("tool_name") != tool_name
            or claims.get("request_sha256") != request_sha256
            or claims.get("quoted_credits") != expected_credits
            or isinstance(claims.get("quoted_credits"), bool)
            or not isinstance(claims.get("quoted_credits"), int)
            or issued_at.tzinfo is None
            or expires_at.tzinfo is None
            or issued_at > now
            or expires_at <= now
            or expires_at - issued_at > timedelta(seconds=self._max_ttl_seconds)
            or not isinstance(claims.get("approval_id"), str)
            or not isinstance(claims.get("quote_id"), str)
            or not isinstance(claims.get("usd_quote_id"), str)
            or not isinstance(claims.get("usd_provider_id"), str)
            or not isinstance(claims.get("usd_model_id"), str)
            or not isinstance(claims.get("usd_pricing_version"), str)
            or not isinstance(claims.get("usd_pricing_source"), str)
            or isinstance(claims.get("usd_max_micros"), bool)
            or not isinstance(claims.get("usd_max_micros"), int)
            or claims.get("usd_max_micros", 0) <= 0
        ):
            raise ApprovalRequiredError("current_matching_cost_approval_required")
        return claims


class HooshaMCPConnector:
    """Allowlisted MCP adapter with approval-gated, non-retryable paid jobs."""

    def __init__(
        self,
        session: MCPToolSession,
        job_store: DurableJobStore,
        *,
        approval_authority: ApprovalAuthority | None = None,
        paid_operations_enabled: bool = False,
        usd_quote_provider: Any | None = None,
        # SQLite and shared D1 stores expose different reservation capabilities.
        # Keep the injected capability structural; each store validates its own contract.
        spend_budget: Any | None = None,
    ) -> None:
        if (
            getattr(job_store, "manages_usd_spend", False)
            and spend_budget is not job_store
        ):
            raise ValueError(
                "shared_job_store_must_also_be_spend_budget"
            )
        self._session = session
        self._job_store = job_store
        self._approval_authority = approval_authority
        self._paid_operations_enabled = paid_operations_enabled is True
        self._usd_quote_provider = usd_quote_provider
        self._spend_budget = spend_budget
        self._tools: dict[str, Any] = {}

    async def discover_tools(self) -> dict[str, dict[str, Any]]:
        result = await self._session.list_tools()
        discovered: dict[str, Any] = {}
        for tool in _tools_from_result(result):
            name = tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
            if name in EXPECTED_TOOLS:
                _validate_tool_schema(tool)
                if name in discovered:
                    raise ToolContractError("duplicate_tool_name")
                discovered[name] = tool
        missing = EXPECTED_TOOLS - discovered.keys()
        if missing:
            raise ToolContractError("required_hoosha_tools_missing")
        self._tools = discovered
        return {
            name: dict(
                tool.get("inputSchema") if isinstance(tool, dict) else tool.inputSchema
            )
            for name, tool in discovered.items()
        }

    async def read(self, tool_name: str, arguments: Mapping[str, Any] | None = None) -> Any:
        if tool_name not in READ_ONLY_TOOLS:
            raise HooshaMCPError("operation_not_read_only")
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolContractError("discover_tools_before_calling")
        payload = _validate_arguments(tool, arguments or {})
        return await self._session.call_tool(tool_name, payload)

    async def generate(
        self,
        *,
        tenant_id: str,
        user_id: str,
        tool_name: str,
        arguments: Mapping[str, Any],
        idempotency_key: str,
        expected_credits: int,
        approval: ApprovalReceipt | None,
    ) -> MediaJob:
        if tool_name not in PAID_TOOLS:
            raise HooshaMCPError("operation_not_a_paid_generation")
        if not tenant_id or not user_id or not idempotency_key:
            raise HooshaMCPError("tenant_user_and_idempotency_key_required")
        if (
            isinstance(expected_credits, bool)
            or not isinstance(expected_credits, int)
            or expected_credits <= 0
        ):
            raise HooshaMCPError("positive_expected_credit_cost_required")
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolContractError("discover_tools_before_calling")
        payload = _validate_arguments(tool, arguments)
        digest = _canonical_hash(payload)
        if self._approval_authority is None:
            raise ApprovalRequiredError("server_approval_authority_not_configured")
        claims = self._approval_authority.verify(
            approval,
            tenant_id=tenant_id,
            user_id=user_id,
            tool_name=tool_name,
            request_sha256=digest,
            expected_credits=expected_credits,
        )
        if self._usd_quote_provider is None or self._spend_budget is None:
            raise ApprovalRequiredError("hoosha_usd_spend_control_not_configured")
        model_id = payload.get("model")
        try:
            usd_quote = self._usd_quote_provider.quote(tool_name=tool_name, model_id=model_id)
            usd_quote.validate(tool_name=tool_name, model_id=model_id)
        except (HooshaSpendError, TypeError, ValueError) as exc:
            raise ApprovalRequiredError("trusted_current_usd_quote_unavailable") from exc
        if (
            claims.get("usd_quote_id") != usd_quote.quote_id
            or claims.get("usd_provider_id") != usd_quote.provider_id
            or claims.get("usd_model_id") != usd_quote.model_id
            or claims.get("usd_pricing_version") != usd_quote.pricing_version
            or claims.get("usd_pricing_source") != usd_quote.pricing_source
            or claims.get("usd_max_micros") != usd_quote.max_usd_micros
            or datetime.fromisoformat(claims.get("usd_expires_at", "")) <= datetime.now(UTC)
        ):
            raise ApprovalRequiredError("usd_quote_does_not_match_signed_approval")
        if not self._paid_operations_enabled:
            raise ApprovalRequiredError("paid_hoosha_operations_disabled")

        job = MediaJob(
            tenant_id=tenant_id,
            user_id=user_id,
            idempotency_key=idempotency_key,
            tool_name=tool_name,
            request_sha256=digest,
            expected_credits=claims["quoted_credits"],
            approval_id=claims["approval_id"],
            quote_id=claims["quote_id"],
        )
        if not await self._job_store.reserve(
            job, usd_quote=usd_quote, spend_budget=self._spend_budget
        ):
            existing = await self._job_store.get(tenant_id, idempotency_key)
            if existing is None:
                raise DuplicateOrAmbiguousJobError("existing_job_requires_reconciliation")
            raise DuplicateOrAmbiguousJobError(
                f"job_already_exists:{existing.status}"
            )

        submitting = replace(job, status="submitting")
        await self._job_store.update(submitting)
        try:
            result = await self._session.call_tool(tool_name, payload)
        except Exception:
            # The provider may have accepted the request before the connection failed.
            # Persist ambiguity and require list_generations reconciliation.
            await self._job_store.update(replace(submitting, status="unknown", failure_code="provider_response_unknown"))
            raise

        generation_id = _extract_generation_id(result)
        if not generation_id:
            await self._job_store.update(replace(submitting, status="unknown", failure_code="provider_id_missing"))
            raise DuplicateOrAmbiguousJobError("provider_result_without_generation_id_reconcile_history")

        charged = _extract_credits_charged(result)
        submitted = replace(
            submitting,
            status="submitted",
            provider_generation_id=generation_id,
            credits_charged=charged,
            result=result,
        )
        await self._job_store.update(submitted)
        return submitted


def _extract_generation_id(result: Any) -> str | None:
    if isinstance(result, Mapping):
        value = result.get("generation_id") or result.get("id")
        if isinstance(value, str) and value.strip():
            return value
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, Mapping):
        value = structured.get("generation_id") or structured.get("id")
        if isinstance(value, str) and value.strip():
            return value
    return None


def _extract_credits_charged(result: Any) -> int | None:
    values = [result]
    structured = getattr(result, "structuredContent", None)
    if isinstance(structured, Mapping):
        values.append(structured)
    for value in values:
        if isinstance(value, Mapping):
            charged = value.get("credits_charged")
            if isinstance(charged, int) and not isinstance(charged, bool) and charged >= 0:
                return charged
    return None
