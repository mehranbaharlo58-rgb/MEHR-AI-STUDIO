"""Typed, fail-closed approval contract for paid Hoosha media jobs.

This module deliberately performs no network calls and never submits a generation.
"""
from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

MediaType = Literal["image", "video", "music", "speech"]
PaidTool = Literal[
    "generate_image",
    "generate_video",
    "generate_music",
    "generate_speech",
]

_MEDIA_TOOL: dict[str, str] = {
    "image": "generate_image",
    "video": "generate_video",
    "music": "generate_music",
    "speech": "generate_speech",
}


class HooshaApprovalError(ValueError):
    """Raised when a paid media request lacks matching, fresh approval."""


class HooshaGenerationReview(BaseModel):
    """Immutable snapshot of the exact request shown to the user for review."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str = Field(min_length=1, max_length=128)
    requester_id: str = Field(min_length=1, max_length=128)
    media_type: MediaType
    tool_name: PaidTool
    model_id: str = Field(min_length=1, max_length=160)
    prompt: str = Field(min_length=1, max_length=20000)
    settings: dict[str, str | int | float | bool | None] = Field(default_factory=dict)
    input_references: tuple[str, ...] = Field(default_factory=tuple, max_length=30)
    expected_credits: int = Field(gt=0)

    @field_validator("tool_name")
    @classmethod
    def tool_matches_media_type(cls, value: str, info):
        media_type = info.data.get("media_type")
        if media_type and _MEDIA_TOOL[media_type] != value:
            raise ValueError("paid_tool_does_not_match_media_type")
        return value


class HooshaGenerationApproval(BaseModel):
    """Approval evidence bound to one tenant, requester, request hash and price."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    tenant_id: str = Field(min_length=1, max_length=128)
    requester_id: str = Field(min_length=1, max_length=128)
    request_hash: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_credits: int = Field(gt=0)
    approved_by: str = Field(min_length=1, max_length=128)
    approved_at: datetime
    expires_at: datetime

    @field_validator("approved_at", "expires_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("approval_timestamps_must_be_timezone_aware")
        return value


def generation_review_hash(review: HooshaGenerationReview) -> str:
    """Hash the complete reviewed request; any billable change invalidates approval."""
    payload = json.dumps(
        review.model_dump(mode="json"),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def validate_generation_approval(
    review: HooshaGenerationReview,
    approval: HooshaGenerationApproval,
    *,
    now: datetime | None = None,
) -> None:
    """Fail closed unless approval is current and exactly matches the reviewed job."""
    current = now or datetime.now(UTC)
    if current.tzinfo is None or current.utcoffset() is None:
        raise ValueError("now_must_be_timezone_aware")
    if approval.tenant_id != review.tenant_id:
        raise HooshaApprovalError("approval_tenant_mismatch")
    if approval.requester_id != review.requester_id:
        raise HooshaApprovalError("approval_requester_mismatch")
    if approval.request_hash != generation_review_hash(review):
        raise HooshaApprovalError("approval_request_mismatch")
    if approval.expected_credits != review.expected_credits:
        raise HooshaApprovalError("approval_cost_mismatch")
    if approval.approved_at > current:
        raise HooshaApprovalError("approval_not_yet_valid")
    if approval.expires_at <= approval.approved_at:
        raise HooshaApprovalError("invalid_approval_window")
    if approval.expires_at <= current:
        raise HooshaApprovalError("approval_expired")
