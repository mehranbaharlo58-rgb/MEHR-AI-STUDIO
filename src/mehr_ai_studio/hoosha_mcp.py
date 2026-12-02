"""Approval-gated Hoosha MCP tool boundary.

This module deliberately does not implement OAuth or assume provider schemas.
The caller supplies an authenticated MCP session and a tenant-scoped durable
job store. OAuth discovery and the live provider handshake remain staging gates.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping, Protocol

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
    """Implement with an atomic unique key on (tenant_id, idempotency_key)."""

    async def reserve(self, job: "MediaJob") -> bool:
        """Insert once; return False if the key already exists."""
        ...

    async def update(self, job: "MediaJob") -> None: ...

    async def get(self, tenant_id: str, idempotency_key: str) -> "MediaJob | None": ...


@dataclass(frozen=True)
class PaidOperationApproval:
    tenant_id: str
    user_id: str
    tool_name: str
    request_sha256: str
    approved_credits: int
    approved_at: datetime
    expires_at: datetime


@dataclass(frozen=True)
class MediaJob:
    tenant_id: str
    user_id: str
    idempotency_key: str
    tool_name: str
    request_sha256: str
    expected_credits: int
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


def _validate_tool_schema(tool: Any) -> None:
    name = tool.get("name") if isinstance(tool, dict) else getattr(tool, "name", None)
    schema = tool.get("inputSchema") if isinstance(tool, dict) else getattr(tool, "inputSchema", None)
    if not isinstance(name, str) or not isinstance(schema, Mapping):
        raise ToolContractError("mcp_tool_definition_invalid")
    if schema.get("type") != "object":
        raise ToolContractError(f"unsupported_input_schema:{name}")
    required = schema.get("required", [])
    properties = schema.get("properties", {})
    if not isinstance(required, list) or not isinstance(properties, Mapping):
        raise ToolContractError(f"invalid_input_schema:{name}")
    if any(not isinstance(item, str) or item not in properties for item in required):
        raise ToolContractError(f"invalid_required_fields:{name}")


def _validate_arguments(tool: Any, arguments: Mapping[str, Any]) -> dict[str, Any]:
    _validate_tool_schema(tool)
    schema = tool.get("inputSchema") if isinstance(tool, dict) else tool.inputSchema
    properties = schema["properties"]
    required = schema.get("required", [])
    missing = [key for key in required if key not in arguments]
    if missing:
        raise ToolContractError("missing_required_arguments")
    if schema.get("additionalProperties") is False:
        if set(arguments) - set(properties):
            raise ToolContractError("unknown_arguments")
    return dict(arguments)


class HooshaMCPConnector:
    """Allowlisted MCP adapter with approval-gated, non-retryable paid jobs."""

    def __init__(self, session: MCPToolSession, job_store: DurableJobStore) -> None:
        self._session = session
        self._job_store = job_store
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
        approval: PaidOperationApproval | None,
    ) -> MediaJob:
        if tool_name not in PAID_TOOLS:
            raise HooshaMCPError("operation_not_a_paid_generation")
        if not tenant_id or not user_id or not idempotency_key:
            raise HooshaMCPError("tenant_user_and_idempotency_key_required")
        if expected_credits <= 0:
            raise HooshaMCPError("positive_expected_credit_cost_required")
        tool = self._tools.get(tool_name)
        if tool is None:
            raise ToolContractError("discover_tools_before_calling")
        payload = _validate_arguments(tool, arguments)
        digest = _canonical_hash(payload)
        now = datetime.now(timezone.utc)
        if (
            approval is None
            or approval.tenant_id != tenant_id
            or approval.user_id != user_id
            or approval.tool_name != tool_name
            or approval.request_sha256 != digest
            or approval.approved_credits != expected_credits
            or approval.approved_at.tzinfo is None
            or approval.expires_at.tzinfo is None
            or approval.approved_at > now
            or approval.expires_at <= now
            or approval.expires_at - approval.approved_at > timedelta(minutes=15)
        ):
            raise ApprovalRequiredError("current_matching_cost_approval_required")

        job = MediaJob(
            tenant_id=tenant_id,
            user_id=user_id,
            idempotency_key=idempotency_key,
            tool_name=tool_name,
            request_sha256=digest,
            expected_credits=expected_credits,
        )
        if not await self._job_store.reserve(job):
            existing = await self._job_store.get(tenant_id, idempotency_key)
            if existing is None:
                raise DuplicateOrAmbiguousJobError("existing_job_requires_reconciliation")
            raise DuplicateOrAmbiguousJobError(
                f"job_already_exists:{existing.status}"
            )

        try:
            result = await self._session.call_tool(tool_name, payload)
        except Exception:
            # The provider may have accepted the request before the connection failed.
            # Persist ambiguity and require list_generations reconciliation.
            await self._job_store.update(replace(job, status="unknown", failure_code="provider_response_unknown"))
            raise

        generation_id = _extract_generation_id(result)
        if not generation_id:
            await self._job_store.update(replace(job, status="unknown", failure_code="provider_id_missing"))
            raise DuplicateOrAmbiguousJobError("provider_result_without_generation_id_reconcile_history")

        charged = _extract_credits_charged(result)
        submitted = replace(
            job,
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
