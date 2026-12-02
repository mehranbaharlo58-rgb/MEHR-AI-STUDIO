"""Tests for provider capability discovery and registry isolation."""

import pytest
from pydantic import ValidationError

from mehr_ai_studio.provider_registry import (
    ModelCapabilityContract,
    PricingContract,
    ProviderRegistry,
    ProviderRegistryError,
)


class FakeAdapter:
    provider_id = "demo-provider"

    def __init__(self, capabilities):
        self.capabilities = capabilities

    def list_capabilities(self):
        if isinstance(self.capabilities, Exception):
            raise self.capabilities
        return self.capabilities


def capability(model_id="image-v1", modality="image", provider_id="demo-provider"):
    return ModelCapabilityContract(
        provider_id=provider_id,
        model_id=model_id,
        display_name=model_id,
        modality=modality,
        operations=("generate",),
        pricing=PricingContract(
            currency="usd",
            unit="image",
            amount_minor_units=4,
            price_version="2026-12",
            source="provider catalog",
        ),
    )


def test_register_and_lookup_capability():
    registry = ProviderRegistry()
    registry.register(FakeAdapter([capability()]))
    found = registry.get("DEMO-PROVIDER", "image-v1")
    assert found.modality == "image"
    assert found.pricing.amount_minor_units == 4
    assert registry.provider_ids() == ("demo-provider",)


def test_list_capabilities_is_sorted_and_filterable():
    registry = ProviderRegistry()
    registry.register(FakeAdapter([capability("z-image"), capability("a-text", "text")]))
    assert [item.model_id for item in registry.list_capabilities()] == ["a-text", "z-image"]
    assert [item.model_id for item in registry.list_capabilities("image")] == ["z-image"]


def test_duplicate_provider_and_duplicate_model_are_rejected():
    registry = ProviderRegistry()
    registry.register(FakeAdapter([capability()]))
    with pytest.raises(ProviderRegistryError, match="already registered"):
        registry.register(FakeAdapter([capability()]))
    with pytest.raises(ProviderRegistryError, match="duplicate model_id"):
        ProviderRegistry().register(FakeAdapter([capability(), capability()]))


def test_provider_mismatch_is_rejected_without_partial_registration():
    registry = ProviderRegistry()
    with pytest.raises(ProviderRegistryError, match="does not match"):
        registry.register(FakeAdapter([capability(provider_id="other")]))
    assert registry.provider_ids() == ()
    assert registry.list_capabilities() == ()


def test_failed_refresh_preserves_previous_catalog():
    adapter = FakeAdapter([capability()])
    registry = ProviderRegistry()
    registry.register(adapter)
    adapter.capabilities = RuntimeError("temporary outage")
    with pytest.raises(ProviderRegistryError, match="discovery failed"):
        registry.refresh("demo-provider")
    assert registry.get("demo-provider", "image-v1").model_id == "image-v1"


def test_successful_refresh_replaces_catalog_atomically():
    adapter = FakeAdapter([capability()])
    registry = ProviderRegistry()
    registry.register(adapter)
    adapter.capabilities = [capability("image-v2")]
    registry.refresh("demo-provider")
    with pytest.raises(ProviderRegistryError, match="unknown"):
        registry.get("demo-provider", "image-v1")
    assert registry.get("demo-provider", "image-v2").model_id == "image-v2"


def test_returned_contracts_do_not_mutate_registry_snapshot():
    registry = ProviderRegistry()
    registry.register(FakeAdapter([capability()]))
    returned = registry.get("demo-provider", "image-v1")
    with pytest.raises(ValidationError):
        returned.display_name = "mutated"
    assert registry.get("demo-provider", "image-v1").display_name == "image-v1"


def test_invalid_pricing_rejects_fractional_minor_units():
    with pytest.raises(ValueError):
        PricingContract(
            currency="usd",
            unit="image",
            amount_minor_units=1.5,
            price_version="v1",
            source="catalog",
        )
