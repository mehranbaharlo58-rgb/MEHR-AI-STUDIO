from datetime import datetime, timedelta, timezone

import pytest

from mehr_ai_studio.hoosha_contract import (
    HooshaApprovalError,
    HooshaGenerationApproval,
    HooshaGenerationReview,
    generation_review_hash,
    validate_generation_approval,
)


NOW = datetime(2026, 12, 2, 14, 0, tzinfo=timezone.utc)


def make_review(**overrides):
    values = {
        "tenant_id": "tenant-a",
        "requester_id": "user-a",
        "media_type": "image",
        "tool_name": "generate_image",
        "model_id": "hoosha-image-model",
        "prompt": "A simple architectural concept image",
        "settings": {"quality": "1K", "aspect_ratio": "1:1"},
        "input_references": (),
        "expected_credits": 12,
    }
    values.update(overrides)
    return HooshaGenerationReview(**values)


def make_approval(review, **overrides):
    values = {
        "tenant_id": review.tenant_id,
        "requester_id": review.requester_id,
        "request_hash": generation_review_hash(review),
        "expected_credits": review.expected_credits,
        "approved_by": review.requester_id,
        "approved_at": NOW - timedelta(seconds=5),
        "expires_at": NOW + timedelta(minutes=5),
    }
    values.update(overrides)
    return HooshaGenerationApproval(**values)


def test_review_hash_is_stable_and_settings_sensitive():
    review = make_review()
    assert generation_review_hash(review) == generation_review_hash(make_review())
    changed = make_review(settings={"quality": "2K", "aspect_ratio": "1:1"})
    assert generation_review_hash(review) != generation_review_hash(changed)


def test_matching_fresh_approval_is_accepted():
    review = make_review()
    validate_generation_approval(review, make_approval(review), now=NOW)


@pytest.mark.parametrize(
    ("review_changes", "error"),
    [
        ({"tenant_id": "tenant-b"}, "approval_tenant_mismatch"),
        ({"requester_id": "user-b"}, "approval_requester_mismatch"),
        ({"settings": {"quality": "2K", "aspect_ratio": "1:1"}}, "approval_request_mismatch"),
        ({"expected_credits": 13}, "approval_request_mismatch"),
    ],
)
def test_changed_request_or_identity_rejects_approval(review_changes, error):
    reviewed = make_review()
    approval = make_approval(reviewed)
    with pytest.raises(HooshaApprovalError, match=error):
        validate_generation_approval(
            make_review(**review_changes), approval, now=NOW
        )


def test_expired_approval_is_rejected():
    review = make_review()
    approval = make_approval(review, expires_at=NOW)
    with pytest.raises(HooshaApprovalError, match="approval_expired"):
        validate_generation_approval(review, approval, now=NOW)


def test_future_approval_is_rejected():
    review = make_review()
    approval = make_approval(review, approved_at=NOW + timedelta(seconds=1))
    with pytest.raises(HooshaApprovalError, match="approval_not_yet_valid"):
        validate_generation_approval(review, approval, now=NOW)


def test_tool_must_match_media_type():
    with pytest.raises(ValueError, match="paid_tool_does_not_match_media_type"):
        make_review(media_type="video")


def test_naive_approval_timestamps_are_rejected():
    review = make_review()
    with pytest.raises(ValueError, match="timezone_aware"):
        make_approval(review, approved_at=datetime(2026, 12, 2, 14, 0))
