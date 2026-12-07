"""Image adapter, billing, tenant isolation, and asset persistence tests."""

import base64
from pathlib import Path

import httpx
import pytest

from mehr_ai_studio.ai_stack import AIModel, AIRegistry
from mehr_ai_studio.image_pipeline import ImageGenerationManager, ImagePipelineError
from mehr_ai_studio.image_provider import (
    ImageGenerationResult,
    ImageOutputContract,
    ImageProviderError,
    OpenAICompatibleImageAdapter,
)
from mehr_ai_studio.spend_control import (
    SpendBudgetLimits,
    SQLiteSpendBudget,
    TrustedImageCostQuote,
)


def model():
    return AIModel(
        id="test-image-model",
        name="Test Image Model",
        provider="test-provider",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="configured",
        model_id="provider-image-v1",
    )


class FakeQuoteProvider:
    def quote_for(self, *, provider_id, model_id):
        from datetime import UTC, datetime, timedelta

        return TrustedImageCostQuote(
            quote_id=f"test:{provider_id}:{model_id}",
            provider_id=provider_id,
            model_id=model_id,
            pricing_version="test-v1",
            max_cost_usd_micros=50,
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
            source="unit-test-price-fixture",
        )


class FakeAdapter:
    def __init__(self, *, timeout=False, fail=False):
        self.calls = 0
        self.timeout = timeout
        self.fail = fail

    def generate_image(self, *, model_id, prompt, response_format="b64_json"):
        self.calls += 1
        if self.timeout:
            raise ImageProviderError(
                "provider image request timed out; outcome is unknown",
                outcome_unknown=True,
            )
        if self.fail:
            raise ImageProviderError("provider image request failed: http_400")
        raw = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
        return ImageGenerationResult(
            provider_id="test-provider",
            model_id=model_id,
            outputs=(ImageOutputContract(b64_json=base64.b64encode(raw).decode()),),
        )


class OutputCountAdapter(FakeAdapter):
    def __init__(self, output_count: int):
        super().__init__()
        self.output_count = output_count

    def generate_image(self, *, model_id, prompt, response_format="b64_json"):
        self.calls += 1
        raw = b"\x89PNG\r\n\x1a\n" + b"fake-png-payload"
        encoded = base64.b64encode(raw).decode()
        return ImageGenerationResult(
            provider_id="test-provider",
            model_id=model_id,
            outputs=tuple(
                ImageOutputContract(b64_json=encoded)
                for _ in range(self.output_count)
            ),
        )


def setup_manager(tmp_path: Path, adapter=None):
    provider = adapter or FakeAdapter()
    registry = AIRegistry([model()])
    database_path = tmp_path / "studio.sqlite"
    spend_budget = SQLiteSpendBudget(
        database_path,
        SpendBudgetLimits(
            max_request_usd_micros=100,
            tenant_daily_usd_micros=500,
            tenant_monthly_usd_micros=1000,
            global_daily_usd_micros=1000,
            global_monthly_usd_micros=5000,
        ),
    )
    manager = ImageGenerationManager(
        registry=registry,
        adapters={"test-image-model": provider},
        database_path=database_path,
        asset_directory=tmp_path / "assets",
        credits_per_image=2,
        paid_generation_enabled=True,
        spend_budget=spend_budget,
        cost_quote_provider=FakeQuoteProvider(),
    )
    return manager, provider



def test_paid_generation_is_disabled_by_default_before_credit_reservation(tmp_path):
    provider = FakeAdapter()
    manager = ImageGenerationManager(
        registry=AIRegistry([model()]),
        adapters={"test-image-model": provider},
        database_path=tmp_path / "disabled.sqlite",
        asset_directory=tmp_path / "disabled-assets",
        credits_per_image=2,
    )
    manager.grant_credits("tenant-a", 4, "grant-1")
    with pytest.raises(ImagePipelineError, match="paid_image_generation_disabled"):
        manager.create_job(
            tenant_id="tenant-a", catalog_model_id="test-image-model",
            prompt="house", idempotency_key="blocked-request",
        )
    assert manager.credit_balance("tenant-a") == {"available": 4, "reserved": 0}
    assert provider.calls == 0


def test_paid_image_job_requires_spend_controller_even_when_feature_flag_is_enabled(tmp_path):
    provider = FakeAdapter()
    manager = ImageGenerationManager(
        registry=AIRegistry([model()]),
        adapters={"test-image-model": provider},
        database_path=tmp_path / "missing-spend.sqlite",
        asset_directory=tmp_path / "missing-spend-assets",
        paid_generation_enabled=True,
    )
    manager.grant_credits("tenant-a", 4, "grant-1")
    with pytest.raises(ImagePipelineError, match="image_spend_control_not_configured"):
        manager.create_job(
            tenant_id="tenant-a", catalog_model_id="test-image-model",
            prompt="house", idempotency_key="no-spend-control",
        )
    assert manager.credit_balance("tenant-a") == {"available": 4, "reserved": 0}
    assert provider.calls == 0


def test_known_provider_failure_releases_spend_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeAdapter(fail=True))
    manager.grant_credits("tenant-a", 4, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="known-provider-failure",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "failed"
    assert manager.spend_budget.get("tenant-a", job["job_id"])["state"] == "released"


def test_unknown_provider_outcome_keeps_spend_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeAdapter(timeout=True))
    manager.grant_credits("tenant-a", 4, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="unknown-provider-outcome",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "reconcile_required"
    assert manager.spend_budget.get("tenant-a", job["job_id"])["state"] == "unknown"



def test_credit_grants_are_idempotent(tmp_path):
    manager, _ = setup_manager(tmp_path)
    assert manager.grant_credits("tenant-a", 5, "grant-1")["available"] == 5
    assert manager.grant_credits("tenant-a", 5, "grant-1")["available"] == 5
    with pytest.raises(ImagePipelineError, match="already used"):
        manager.grant_credits("tenant-a", 7, "grant-1")


def test_job_reserves_credits_and_idempotency_returns_same_job(tmp_path):
    manager, _ = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 4, "grant-1")
    first = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    second = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    assert first["job_id"] == second["job_id"]
    with pytest.raises(ImagePipelineError, match="different request"):
        manager.create_job(
            tenant_id="tenant-a", catalog_model_id="test-image-model",
            prompt="different prompt", idempotency_key="request-1",
        )
    with pytest.raises(ImagePipelineError, match="different request"):
        manager.create_job(
            tenant_id="tenant-a", catalog_model_id="other-image-model",
            prompt="house", idempotency_key="request-1",
        )
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 2}


def test_insufficient_credit_prevents_job_creation(tmp_path):
    manager, _ = setup_manager(tmp_path)
    with pytest.raises(ImagePipelineError, match="insufficient"):
        manager.create_job(
            tenant_id="tenant-a", catalog_model_id="test-image-model",
            prompt="house", idempotency_key="request-1",
        )


def test_success_settles_credit_and_saves_asset(tmp_path):
    manager, adapter = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 4, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "succeeded"
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 0}
    spend = manager.spend_budget.get("tenant-a", job["job_id"])
    assert spend["state"] == "unknown"
    assert spend["reserved_usd_micros"] == 50
    assets = manager.list_assets("tenant-a")
    assert len(assets) == 1 and assets[0]["mime_type"] == "image/png"
    assert manager.read_asset("tenant-a", assets[0]["asset_id"])["data"].startswith(b"\x89PNG")
    assert adapter.calls == 1


@pytest.mark.parametrize("output_count", [0, 2])
def test_unexpected_provider_output_count_never_settles_under_reserved_credits(
    tmp_path, output_count
):
    adapter = OutputCountAdapter(output_count)
    manager, _ = setup_manager(tmp_path, adapter)
    manager.grant_credits("tenant-a", 2, "grant-output-count")
    job = manager.create_job(
        tenant_id="tenant-a",
        catalog_model_id="test-image-model",
        prompt="house",
        idempotency_key=f"request-output-count-{output_count}",
    )

    result = manager.execute_job("tenant-a", job["job_id"])

    assert result["status"] == "reconcile_required"
    assert result["error_code"] == (
        "provider_output_count_mismatch" if output_count == 2 else "post_request_outcome_unknown"
    )
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 2}
    assert manager.list_assets("tenant-a") == []
    assert manager.spend_budget.get("tenant-a", job["job_id"])["state"] == "unknown"
    assert adapter.calls == 1


def test_provider_failure_releases_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeAdapter(fail=True))
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "failed"
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 0}


def test_missing_adapter_fails_before_provider_call_and_releases_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="missing-adapter",
    )
    manager.adapters.pop("test-image-model")

    result = manager.execute_job("tenant-a", job["job_id"])

    assert result["status"] == "failed"
    assert result["error_code"] == "provider_not_configured"
    assert manager.credit_balance("tenant-a") == {"available": 2, "reserved": 0}


def test_unknown_provider_outcome_retains_reservation(tmp_path):
    manager, _ = setup_manager(tmp_path, FakeAdapter(timeout=True))
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "reconcile_required"
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 2}


def test_stale_running_jobs_require_reconciliation_without_releasing_credits(tmp_path):
    manager, adapter = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 4, "grant-1")
    stale = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="stale", idempotency_key="stale-request",
    )
    recent = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="recent", idempotency_key="recent-request",
    )
    with manager._connect() as db:
        db.execute(
            "UPDATE image_jobs SET status='running',updated_at='2000-01-01T00:00:00+00:00' "
            "WHERE tenant_id=? AND job_id=?",
            ("tenant-a", stale["job_id"]),
        )
        db.execute(
            "UPDATE image_jobs SET status='running' WHERE tenant_id=? AND job_id=?",
            ("tenant-a", recent["job_id"]),
        )
    result = manager.reconcile_stale_running_jobs("tenant-a", stale_after_seconds=60)
    assert result == {"count": 1, "job_ids": [stale["job_id"]]}
    assert manager.get_job("tenant-a", stale["job_id"])["status"] == "reconcile_required"
    assert manager.get_job("tenant-a", stale["job_id"])["error_code"] == (
        "worker_interrupted_outcome_unknown"
    )
    assert manager.spend_budget.get("tenant-a", stale["job_id"])["state"] == "unknown"
    assert manager.get_job("tenant-a", recent["job_id"])["status"] == "running"
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 4}
    assert adapter.calls == 0


def test_jobs_and_assets_are_tenant_isolated(tmp_path):
    manager, _ = setup_manager(tmp_path)
    manager.grant_credits("tenant-a", 2, "grant-a")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-a",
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


def test_live_adapter_posts_once_and_uses_server_secret():
    requests = []

    def handler(request):
        requests.append(request)
        assert request.headers["Authorization"] == "Bearer server-secret"
        return httpx.Response(200, json={"data": [{
            "b64_json": base64.b64encode(b"fake").decode()
        }]})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = OpenAICompatibleImageAdapter(
        provider_id="test-provider",
        base_url="https://images.example/v1",
        api_key="server-secret",
        client=client,
    )
    result = adapter.generate_image(model_id="provider-image-v1", prompt="test")
    assert result.model_id == "provider-image-v1"
    assert result.outputs[0].b64_json == base64.b64encode(b"fake").decode()
    assert len(requests) == 1
    assert requests[0].url.path == "/v1/images/generations"
    client.close()


def test_timeout_is_not_retried():
    requests = []

    def handler(request):
        requests.append(request)
        raise httpx.ReadTimeout("late")

    client = httpx.Client(transport=httpx.MockTransport(handler))
    adapter = OpenAICompatibleImageAdapter(
        provider_id="test-provider",
        base_url="https://images.example/v1",
        api_key="server-secret",
        client=client,
    )
    with pytest.raises(ImageProviderError, match="outcome is unknown"):
        adapter.generate_image(model_id="provider-image-v1", prompt="test")
    assert len(requests) == 1
    client.close()


def test_accepted_but_invalid_provider_output_does_not_release_credits(tmp_path):
    class AcceptedBadOutput(FakeAdapter):
        def generate_image(self, *, model_id, prompt, response_format="b64_json"):
            self.calls += 1
            raise ImageProviderError(
                "provider accepted request but returned invalid output",
                provider_accepted=True,
            )

    manager, _ = setup_manager(tmp_path, AcceptedBadOutput())
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "reconcile_required"
    assert result["error_code"] == "provider_accepted_asset_failure"
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 2}


def test_asset_validation_failure_keeps_reserved_credit_after_provider_success(tmp_path):
    class BadImage(FakeAdapter):
        def generate_image(self, *, model_id, prompt, response_format="b64_json"):
            self.calls += 1
            return ImageGenerationResult(
                provider_id="test-provider",
                model_id=model_id,
                outputs=(ImageOutputContract(
                    b64_json=base64.b64encode(b"not-an-image").decode()
                ),),
            )

    manager, _ = setup_manager(tmp_path, BadImage())
    manager.grant_credits("tenant-a", 2, "grant-1")
    job = manager.create_job(
        tenant_id="tenant-a", catalog_model_id="test-image-model",
        prompt="house", idempotency_key="request-1",
    )
    result = manager.execute_job("tenant-a", job["job_id"])
    assert result["status"] == "reconcile_required"
    assert manager.credit_balance("tenant-a") == {"available": 0, "reserved": 2}
