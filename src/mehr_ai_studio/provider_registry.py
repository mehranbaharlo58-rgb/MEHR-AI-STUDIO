"""Provider-neutral registry for model capabilities and pricing metadata."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, field_validator


class RegistryContract(BaseModel):
    """Strict immutable registry data."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)


class PricingContract(RegistryContract):
    """Provider quote metadata; amounts use integer minor units, never floats."""

    currency: str = Field(min_length=3, max_length=3)
    unit: str = Field(min_length=1, max_length=64)
    amount_minor_units: int = Field(ge=0)
    price_version: str = Field(min_length=1, max_length=128)
    source: str = Field(min_length=1, max_length=500)
    retrieved_at: datetime | None = None

    @field_validator("currency")
    @classmethod
    def normalize_currency(cls, value: str) -> str:
        value = value.upper()
        if not value.isalpha():
            raise ValueError("currency must be a three-letter code")
        return value


class ModelCapabilityContract(RegistryContract):
    """Normalized capabilities for one provider model."""

    provider_id: str = Field(min_length=1, max_length=64)
    model_id: str = Field(min_length=1, max_length=200)
    display_name: str = Field(min_length=1, max_length=200)
    modality: Literal["text", "image", "video", "audio"]
    operations: tuple[str, ...] = Field(min_length=1, max_length=32)
    input_types: tuple[str, ...] = Field(default_factory=tuple, max_length=32)
    aspect_ratios: tuple[str, ...] = Field(default_factory=tuple, max_length=32)
    resolutions: tuple[str, ...] = Field(default_factory=tuple, max_length=32)
    max_outputs: int = Field(default=1, ge=1, le=100)
    supports_reference_images: bool = False
    parameter_schema: dict[str, Any] = Field(default_factory=dict)
    pricing: PricingContract | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @field_validator("provider_id")
    @classmethod
    def validate_provider_id(cls, value: str) -> str:
        if not value.replace("-", "").replace("_", "").replace(".", "").isalnum():
            raise ValueError("provider_id contains unsupported characters")
        return value.lower()

    @field_validator("operations")
    @classmethod
    def validate_operations(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        normalized = tuple(value.strip().lower() for value in values)
        if any(not value for value in normalized) or len(set(normalized)) != len(normalized):
            raise ValueError("operations must be non-empty and unique")
        return normalized


class ProviderAdapter(Protocol):
    """Minimal adapter contract; network and billing behavior stay provider-owned."""

    provider_id: str

    def list_capabilities(self) -> Sequence[ModelCapabilityContract]:
        """Return the provider's currently supported model capabilities."""


class ProviderRegistryError(RuntimeError):
    """Raised when a provider or its advertised capabilities are inconsistent."""


class ProviderRegistry:
    """In-memory registry with atomic registration and capability refresh."""

    def __init__(self) -> None:
        self._adapters: dict[str, ProviderAdapter] = {}
        self._capabilities: dict[tuple[str, str], ModelCapabilityContract] = {}

    @staticmethod
    def _provider_id(value: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ProviderRegistryError("provider_id is required")
        normalized = value.strip().lower()
        allowed = normalized.replace("-", "").replace("_", "").replace(".", "")
        if len(normalized) > 64 or not allowed.isalnum():
            raise ProviderRegistryError("provider_id contains unsupported characters")
        return normalized

    def _read_capabilities(
        self, adapter: ProviderAdapter
    ) -> tuple[str, list[ModelCapabilityContract]]:
        provider_id = self._provider_id(getattr(adapter, "provider_id", None))
        try:
            raw = adapter.list_capabilities()
        except Exception as exc:
            raise ProviderRegistryError(
                f"provider capability discovery failed: {provider_id} ({type(exc).__name__})"
            ) from exc
        if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
            raise ProviderRegistryError("list_capabilities must return a sequence of capabilities")
        capabilities: list[ModelCapabilityContract] = []
        seen: set[str] = set()
        for item in raw:
            if not isinstance(item, ModelCapabilityContract):
                raise ProviderRegistryError("provider returned an invalid capability contract")
            if item.provider_id != provider_id:
                raise ProviderRegistryError("capability provider_id does not match adapter")
            if item.model_id in seen:
                raise ProviderRegistryError("provider returned duplicate model_id values")
            seen.add(item.model_id)
            capabilities.append(item.model_copy(deep=True))
        return provider_id, capabilities

    def register(self, adapter: ProviderAdapter) -> tuple[ModelCapabilityContract, ...]:
        """Register one adapter only after all of its capabilities validate."""
        provider_id = self._provider_id(getattr(adapter, "provider_id", None))
        if provider_id in self._adapters:
            raise ProviderRegistryError(f"provider already registered: {provider_id}")
        provider_id, capabilities = self._read_capabilities(adapter)
        self._adapters[provider_id] = adapter
        for capability in capabilities:
            self._capabilities[(provider_id, capability.model_id)] = capability
        return tuple(item.model_copy(deep=True) for item in capabilities)

    def refresh(self, provider_id: str) -> tuple[ModelCapabilityContract, ...]:
        """Atomically replace one provider's catalog after successful discovery."""
        normalized = self._provider_id(provider_id)
        adapter = self._adapters.get(normalized)
        if adapter is None:
            raise ProviderRegistryError(f"unknown provider: {normalized}")
        discovered_id, capabilities = self._read_capabilities(adapter)
        if discovered_id != normalized:
            raise ProviderRegistryError("adapter provider_id changed during refresh")
        updated = {
            key: value for key, value in self._capabilities.items() if key[0] != normalized
        }
        updated.update({(normalized, item.model_id): item for item in capabilities})
        self._capabilities = updated
        return tuple(item.model_copy(deep=True) for item in capabilities)

    def get(self, provider_id: str, model_id: str) -> ModelCapabilityContract:
        """Return one registered model or raise a typed registry error."""
        key = (self._provider_id(provider_id), model_id.strip() if isinstance(model_id, str) else "")
        try:
            return self._capabilities[key].model_copy(deep=True)
        except KeyError as exc:
            raise ProviderRegistryError("unknown provider/model combination") from exc

    def list_capabilities(
        self, modality: Literal["text", "image", "video", "audio"] | None = None
    ) -> tuple[ModelCapabilityContract, ...]:
        """Return a stable provider/model-sorted snapshot, optionally filtered."""
        items = sorted(
            self._capabilities.values(), key=lambda item: (item.provider_id, item.model_id)
        )
        if modality is not None:
            items = [item for item in items if item.modality == modality]
        return tuple(item.model_copy(deep=True) for item in items)

    def get_adapter(self, provider_id: str) -> ProviderAdapter:
        """Return a registered adapter for controlled server-side dispatch."""
        normalized = self._provider_id(provider_id)
        try:
            return self._adapters[normalized]
        except KeyError as exc:
            raise ProviderRegistryError(f"unknown provider: {normalized}") from exc

    def provider_ids(self) -> tuple[str, ...]:
        """Return registered provider identifiers in stable order."""
        return tuple(sorted(self._adapters))
