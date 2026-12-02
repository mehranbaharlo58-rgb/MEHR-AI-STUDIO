"""Runtime configuration tests for image providers."""

from pathlib import Path
from types import SimpleNamespace

from mehr_ai_studio.ai_registry_store import AIRegistryStore
from mehr_ai_studio.ai_stack import AIModel
from mehr_ai_studio.image_runtime import build_image_manager


def test_runtime_builds_only_configured_image_adapters(tmp_path, monkeypatch):
    database = tmp_path / "registry.sqlite"
    monkeypatch.setattr("mehr_ai_studio.image_runtime.settings", SimpleNamespace(database_path=database, request_timeout=30.0))
    monkeypatch.setenv("MEHR_IMAGE_ASSET_DIR", str(tmp_path / "assets"))
    monkeypatch.setenv("AI_IMAGE_API_KEY_TEST_PROVIDER", "test-secret")
    store = AIRegistryStore(database, tenant_id="tenant-a")
    store.upsert(AIModel(
        id="image-model",
        name="Image Model",
        provider="test-provider",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="configured",
        model_id="provider-model-v1",
        endpoint="https://images.example/v1",
    ))
    store.upsert(AIModel(
        id="catalog-only-image",
        name="Catalog Image",
        provider="test-provider",
        category="image",
        capabilities=["image-generation"],
        task_tags=["image-generation"],
        input_modalities=["text"],
        output_modalities=["image"],
        access_mode="openai_compatible",
        availability="paid",
        status="catalog_only",
        model_id="catalog-model",
        endpoint="https://images.example/v1",
    ))

    manager = build_image_manager("tenant-a")
    assert set(manager.adapters) == {"image-model"}
    assert manager.database_path == database
    assert manager.asset_directory == Path(tmp_path / "assets").resolve()
