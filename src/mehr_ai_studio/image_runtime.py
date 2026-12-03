"""Build the image runtime only from owner-controlled provider configuration."""

import os
from pathlib import Path

from .ai_registry_store import AIRegistryStore
from .ai_stack import AIRegistry
from .config import settings
from .image_pipeline import ImageGenerationManager
from .image_provider import OpenAICompatibleImageAdapter
from .image_storage import R2AssetStorage


def build_image_manager(tenant_id: str = "default") -> ImageGenerationManager:
    """Create a tenant-scoped manager using one explicitly allowlisted model.

    Provider endpoint, provider model identifier, provider identity, and API key
    are owner-controlled environment settings, never tenant-editable catalogue
    fields. This prevents a tenant from redirecting the shared secret to an
    arbitrary endpoint or selecting an unpriced provider model.
    """
    registry_store = AIRegistryStore(settings.database_path, tenant_id=tenant_id)
    models = registry_store.list()
    adapters = {}
    catalog_model_id = os.getenv("AI_IMAGE_CATALOG_MODEL_ID", "").strip()
    provider_model_id = os.getenv("AI_IMAGE_PROVIDER_MODEL_ID", "").strip()
    provider_id = os.getenv("AI_IMAGE_PROVIDER_ID", "").strip()
    base_url = os.getenv("AI_IMAGE_BASE_URL", "").strip()
    api_key = os.getenv("AI_IMAGE_API_KEY", "").strip()
    selected = next((model for model in models if model.id == catalog_model_id), None)
    if (
        selected is not None
        and "image" in selected.output_modalities
        and selected.status in {"configured", "tested"}
        and provider_model_id
        and provider_id
        and base_url
        and api_key
    ):
        trusted_model = selected.model_copy(update={
            "provider": provider_id,
            "model_id": provider_model_id,
            "endpoint": base_url,
        })
        models = [
            trusted_model if model.id == catalog_model_id else model
            for model in models
        ]
        adapters[catalog_model_id] = OpenAICompatibleImageAdapter(
            provider_id=provider_id,
            base_url=base_url,
            api_key=api_key,
            timeout_seconds=settings.request_timeout,
        )
    storage_backend = os.getenv("MEHR_IMAGE_STORAGE_BACKEND", "local").strip().lower()
    asset_directory = Path(os.getenv("MEHR_IMAGE_ASSET_DIR", "mehr_image_assets"))
    asset_storage = None
    if storage_backend == "r2":
        asset_storage = R2AssetStorage.from_env()
    elif storage_backend != "local":
        raise RuntimeError("MEHR_IMAGE_STORAGE_BACKEND must be 'local' or 'r2'")
    credits_per_image = int(os.getenv("MEHR_IMAGE_CREDITS_PER_IMAGE", "1"))
    paid_generation_raw = os.getenv("MEHR_IMAGE_PAID_GENERATION_ENABLED", "false").strip().lower()
    if paid_generation_raw not in {"true", "false"}:
        raise RuntimeError("MEHR_IMAGE_PAID_GENERATION_ENABLED must be 'true' or 'false'")
    return ImageGenerationManager(
        registry=AIRegistry(models),
        adapters=adapters,
        database_path=settings.database_path,
        asset_directory=asset_directory,
        credits_per_image=credits_per_image,
        asset_storage=asset_storage,
        paid_generation_enabled=paid_generation_raw == "true",
    )
