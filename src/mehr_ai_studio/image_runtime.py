"""Build the image runtime only from owner-controlled provider configuration."""

import os
from pathlib import Path

from .ai_registry_store import AIRegistryStore
from .ai_stack import AIRegistry
from .config import settings
from .image_pipeline import ImageGenerationManager
from .image_provider import OpenAICompatibleImageAdapter
from .image_storage import R2AssetStorage
from .spend_control import (
    EnvironmentImageCostQuoteProvider,
    SpendBudgetLimits,
    SQLiteSpendBudget,
)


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
    spend_budget = None
    cost_quote_provider = None
    if paid_generation_raw == "true":
        def required_int(name: str, *, minimum: int = 1) -> int:
            raw = os.getenv(name, "").strip()
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise RuntimeError(f"{name} must be configured as an integer") from exc
            if value < minimum:
                raise RuntimeError(f"{name} must be at least {minimum}")
            return value

        price_provider_id = os.getenv("MEHR_IMAGE_PRICE_PROVIDER_ID", "").strip()
        price_model_id = os.getenv("MEHR_IMAGE_PRICE_MODEL_ID", "").strip()
        price_version = os.getenv("MEHR_IMAGE_PRICE_VERSION", "").strip()
        price_source = os.getenv("MEHR_IMAGE_PRICE_SOURCE", "").strip()
        if not all((price_provider_id, price_model_id, price_version, price_source)):
            raise RuntimeError("server-owned image price source configuration is incomplete")
        spend_budget = SQLiteSpendBudget(
            settings.database_path,
            SpendBudgetLimits(
                max_request_usd_micros=required_int("MEHR_IMAGE_MAX_REQUEST_USD_MICROS"),
                tenant_daily_usd_micros=required_int("MEHR_IMAGE_TENANT_DAILY_USD_MICROS"),
                tenant_monthly_usd_micros=required_int("MEHR_IMAGE_TENANT_MONTHLY_USD_MICROS"),
                global_daily_usd_micros=required_int("MEHR_IMAGE_GLOBAL_DAILY_USD_MICROS"),
                global_monthly_usd_micros=required_int("MEHR_IMAGE_GLOBAL_MONTHLY_USD_MICROS"),
            ),
        )
        cost_quote_provider = EnvironmentImageCostQuoteProvider(
            provider_id=price_provider_id,
            model_id=price_model_id,
            pricing_version=price_version,
            source=price_source,
            max_cost_usd_micros=required_int("MEHR_IMAGE_MAX_COST_USD_MICROS"),
            ttl_seconds=required_int("MEHR_IMAGE_QUOTE_TTL_SECONDS") if os.getenv("MEHR_IMAGE_QUOTE_TTL_SECONDS") else 120,
        )
    return ImageGenerationManager(
        registry=AIRegistry(models),
        adapters=adapters,
        database_path=settings.database_path,
        asset_directory=asset_directory,
        credits_per_image=credits_per_image,
        asset_storage=asset_storage,
        paid_generation_enabled=paid_generation_raw == "true",
        spend_budget=spend_budget,
        cost_quote_provider=cost_quote_provider,
    )
