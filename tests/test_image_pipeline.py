"""Persistence, billing, and job lifecycle tests for image generation."""

import base64
from pathlib import Path

import pytest

from mehr_ai_studio.image_pipeline import ImageGenerationManager, ImagePipelineError
from mehr_ai_studio.image_provider import ImageGenerationResult, ImageOutputContract
from mehr_ai_studio.provider_registry import ModelCapabilityContract, ProviderRegistry


class FakeImageAdapter:
    provider_id = "fake-images"

    def __init__(self, *, timeout=False, fail=False):
        self.calls = 0
        self.timeout = timeout
        self.fail = fail

    def list_capabilities(self):
        return (
            ModelCapabilityContract(
                provider_id=self.provider_id,
                model_id="fake-image-v1",
                display_name="Fake Image",
                modality="image",
                operations=("generate",),
                max_outputs=1,
            ),
        )

    def generate_image(self, *, model_id, prompt, response_format="b64_json"):
        self.calls += 1
        if self.timeout:
            from mehr_ai_studio.image_provider import ImageProviderError
            raise ImageProviderError("provider image request timed out; outcome is unknown")
        if self.fail:
            from mehr_ai_studio.image_provider import ImageProviderError
            raise ImageProviderError("provider image request failed: http_400")
        png = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
        return ImageGenerationResult(
            provider_id=self.provider_id,
            model_id=model_id,
            outputs=(ImageOutputContract(b64_json=base64.b64encode(png).decode()),),
        )


def setup_manager(tmp_path: Path, adapter=None):
    provider = adapter or FakeImageAdapter()
    registry = ProviderRegistry()
    registry.register(provider)
    manager = ImageGenerationManager(
        registry=registry,
        database_path=tmp_path / "studio.sqlite",
        asset_directory=tmp_path / "assets",
        credits_per_image=2,
    )
    return manager, provider


def test_credit_grant_is_idempotent(tmp_path):
    manager, _ = setup_manager(tmp_path)
    assert manager.grant_credits("tenant-a", 5, "grant-1")["available"] == 5
    assert manager.grant_credits("tenant-a", 5, "grant-1")["available"] == 5
    with pytest.raises(ImagePipelineError, match="already used"):
        manager.grant_credits("tenant-a", 7, "grant-1")


def test_create_job_reserves_credits_and_idempotency_returns_same_job(tmp_path):
    manager, _ = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 4, "grant-1")
    first = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
        idempotency_key="request-1",
    )
    second = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="different prompt",
        idempotency_key="request-1",
    )
    assert first["job_id"] == second["job_id"]
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 2}


def test_insufficient_credit_prevents_job_creation(tmp_path):
    manager, _ = setup_manager(tmp_path)
    with pytest.raises(ImagePipelineError, match="insufficient"):
        manager.create_job(
            tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
            idempotency_key="request-1",
        )


def test_success_settles_credits_and_persists_asset(tmp_path):
    manager, adapter = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 4, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
        idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "succeeded"
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 0}
    assets = manager.list_assets("tenant-a")
    assert len(assets) == 1 and assets[0]["mime_type"] == "image/png"
    assert manager.read_asset("tenant-a", assets[0]["asset_id"])["data"].startswith(b"\x89PNG")
    assert adapter.calls == 1


def test_provider_failure_releases_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeImageAdapter(fail=True))
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
        idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "failed"
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 0}


def test_unknown_provider_outcome_keeps_reserved_credit_for_reconciliation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeImageAdapter(timeout=True))
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
        idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "reconcile_required"
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 2}


def test_tenant_isolation_applies_to_jobs_and_assets(tmp_path):
    manager, _ = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 2, "grant-a")
    job = manager.create_job(
        tenant_id="tenant-a", model_id="fake-image-v1", prompt="house",
        idempotency_key="request-a",
    )
    manager.execute_job("tenant-a", job["job_id"])
    asset = manager.list_assets("tenant-a")[0]
    with pytest.raises(ImagePipelineError, match="not found"):
        manager.get_job("tenant-b", job["job_id"])
    with pytest.raises(ImagePipelineError, match="not found"):
        manager.read_asset("tenant-b", asset["asset_id"])


def test_invalid_image_magic_bytes_are_rejected():
    with pytest.raises(ImagePipelineError, match="not a supported"):
        ImageGenerationManager._decode_image(base64.b64encode(b"not-an-image").decode(), 4096)
