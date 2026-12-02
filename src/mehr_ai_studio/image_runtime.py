"""Build the image-generation runtime from the tenant's configured AI catalogue."""

import os
import re
from pathlib import Path

from .ai_registry_store import AIRegistryStore
from .ai_stack import AIRegistry
from .config import settings
from .image_pipeline import ImageGenerationManager
from .image_provider import OpenAICompatibleImageAdapter


def build_image_manager(tenant_id: str = "default") -> ImageGenerationManager:
    """Create a tenant-scoped image manager without exposing provider credentials."""
    registry_store = AIRegistryStore(settings.database_path, tenant_id=tenant_id)
    models = registry_store.list()
    adapters = {}
    fallback_key = os.getenv("AI_IMAGE_API_KEY", "").strip()
    for model in models:
        if (
            "image" not in model.output_modalities
            or model.status not in {"configured", "tested"}
            or not model.model_id
            or not model.endpoint
        ):
            continue
        provider_key = re.sub(r"[^A-Z0-9]+", "_", model.provider.upper()).strip("_")
        api_key = os.getenv(f"AI_IMAGE_API_KEY_{provider_key}", fallback_key).strip()
        if not api_key:
            continue
        adapters[model.id] = OpenAICompatibleImageAdapter(
            provider_id=model.provider,
            base_url=model.endpoint,
            api_key=api_key,
            timeout_seconds=settings.request_timeout,
        )
    asset_directory = Path(
        os.getenv("MEHR_IMAGE_ASSET_DIR", "mehr_image_assets")
    )
    credits_per_image = int(os.getenv("MEHR_IMAGE_CREDITS_PER_IMAGE", "1"))
    return ImageGenerationManager(
        registry=AIRegistry(models),
        adapters=adapters,
        database_path=settings.database_path,
        asset_directory=asset_directory,
        credits_per_image=credits_per_image,
    )
