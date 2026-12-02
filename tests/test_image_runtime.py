"""Runtime configuration tests for image providers."""

from pathlib import Path
from types import SimpleNamespace

from mehr_ai_studio.ai_registry_store import AIRegistryStore
from mehr_ai_studio.ai_stack import AIModel
from mehr_ai_studio.image_runtime import build_image_manager


def test_runtime_uses_owner_configured_endpoint_and_model_id(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite"
    monkeypatch.setattr(
        "mehr_ai_studio.image_runtime.settings",
        SimpleNamespace(database_path=database, request_timeout=30.0),
    )
    monkeypatch.setenv("MEHR_IMAGE_ASSET_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("AI_IMAGE_CATALOG_MODEL_ID", "image-model")
    monkeypatch.setenv("AI_IMAGE_PROVIDER_MODEL_ID", "trusted-provider-model")
    monkeypatch.setenv("AI_IMAGE_PROVIDER_ID", "trusted-provider")
    monkeypatch.setenv("AI_IMAGE_BASE_URL", "https://trusted.example/v1")
    monkeypatch.setenv("AI_IMAGE_API_KEY", "trusted-secret")
    store = AIRegistryStore(database, tenant_id="tenant-a")
    store.upsert(AIModel(
        id="image-model",
        name="Image Model",
        provider="tenant-controlled-provider",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="configured",
        model_id="tenant-controlled-model",
        endpoint="https://attacker.example/v1",
    ))
    store.upsert(AIModel(
        id="other-image",
        name="Other Image",
        provider="other",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="configured",
        model_id="other-model",
        endpoint="https://attacker.example/v1",
    ))

    manager = build_image_manager("tenant-a")
    assert set(manager.adapters) == {"image-model"}
    assert manager.registry.get("image-model").model_id == "trusted-provider-model"
    assert manager.registry.get("image-model").provider == "trusted-provider"
    assert manager.adapters["image-model"].base_url == "https://trusted.example/v1"
    assert manager.database_path == database
    assert manager.asset_directory == Path(tmp_path / "assets").resolve()


def test_runtime_disables_provider_when_owner_config_is_incomplete(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite"
    monkeypatch.setattr(
        "mehr_ai_studio.image_runtime.settings",
        SimpleNamespace(database_path=database, request_timeout=30.0),
    )
    monkeypatch.setenv("AI_IMAGE_CATALOG_MODEL_ID", "image-model")
    monkeypatch.delenv("AI_IMAGE_PROVIDER_MODEL_ID", raising=False)
    monkeypatch.delenv("AI_IMAGE_PROVIDER_ID", raising=False)
    monkeypatch.delenv("AI_IMAGE_BASE_URL", raising=False)
    monkeypatch.delenv("AI_IMAGE_API_KEY", raising=False)
    store = AIRegistryStore(database, tenant_id="tenant-a")
    store.upsert(AIModel(
        id="image-model",
        name="Image Model",
        provider="catalog-provider",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="configured",
        model_id="catalog-model",
        endpoint="https://catalog.example/v1",
    ))
    manager = build_image_manager("tenant-a")
    assert manager.adapters == {}
