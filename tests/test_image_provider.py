"""Tests for the single-attempt OpenAI-compatible image adapter."""

import base64

import httpx
import pytest

from mehr_ai_studio.image_provider import (
    ImageProviderError,
    OpenAICompatibleImageAdapter,
)
from mehr_ai_studio.provider_registry import ModelCapabilityContract


def capability():
    return ModelCapabilityContract(
        provider_id="test-images",
        model_id="image-model-v1",
        display_name="Image Model",
        modality="image",
        operations=("generate",),
        resolutions=("1024x1024", "1536x1024"),
        aspect_ratios=("1:1", "3:2"),
        max_outputs=2,
        parameter_schema={
            "properties": {
                "size": {"type": "string"},
                "aspect_ratio": {"type": "string"},
            }
        },
    )


def adapter(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler))
    return OpenAICompatibleImageAdapter(
        provider_id="test-images",
        base_url="https://images.example/v1",
        api_key="test-secret",
        capabilities=[capability()],
        client=client,
    )


def test_successful_generation_uses_server_side_key_and_single_request():
    calls = []

    def handler(request):
        calls.append(request)
        assert request.headers["Authorization"] == "Bearer test-secret"
        assert request.url.path == "/v1/images/generations"
        assert request.read()
        return httpx.Response(
            200,
            json={"data": [{"b64_json": base64.b64encode(b"image").decode()}]},
        )

    client = adapter(handler)
    result = client.generate_image(
        model_id="image-model-v1",
        prompt="test",
        parameters={"size": "1024x1024"},
    )
    assert result.provider_id == "test-images"
    assert len(result.outputs) == 1
    assert len(calls) == 1
    client.close()


def test_unknown_model_and_unsupported_parameters_do_not_call_provider():
    calls = []
    client = adapter(
        lambda request: calls.append(request) or httpx.Response(200, json={"data": []})
    )
    with pytest.raises(ImageProviderError, match="does not support"):
        client.generate_image(model_id="unknown", prompt="test")
    with pytest.raises(ValueError, match="not supported"):
        client.generate_image(
            model_id="image-model-v1", prompt="test", parameters={"size": "bad"}
        )
    assert calls == []
    client.close()


def test_reserved_fields_and_undeclared_parameters_are_rejected():
    client = adapter(lambda request: httpx.Response(200, json={"data": []}))
    with pytest.raises(ValueError, match="reserved"):
        client.generate_image(
            model_id="image-model-v1", prompt="test", parameters={"model": "override"}
        )
    with pytest.raises(ValueError, match="not declared"):
        client.generate_image(
            model_id="image-model-v1", prompt="test", parameters={"unknown": True}
        )
    client.close()


def test_provider_error_is_sanitized_and_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": "private provider details"})

    client = adapter(handler)
    with pytest.raises(ImageProviderError, match="http_429") as error:
        client.generate_image(model_id="image-model-v1", prompt="test")
    assert "private provider details" not in str(error.value)
    assert len(calls) == 1
    client.close()


def test_timeout_is_unknown_outcome_and_not_retried():
    calls = []

    def handler(request):
        calls.append(request)
        raise httpx.ReadTimeout("late response")

    client = adapter(handler)
    with pytest.raises(ImageProviderError, match="outcome is unknown"):
        client.generate_image(model_id="image-model-v1", prompt="test")
    assert len(calls) == 1
    client.close()


def test_invalid_provider_url_is_rejected():
    client = adapter(
        lambda request: httpx.Response(
            200, json={"data": [{"url": "http://unsafe.example/image.png"}]}
        )
    )
    with pytest.raises(ImageProviderError, match="invalid image output"):
        client.generate_image(
            model_id="image-model-v1", prompt="test", response_format="url"
        )
    client.close()


def test_invalid_base64_output_is_rejected():
    client = adapter(
        lambda request: httpx.Response(200, json={"data": [{"b64_json": "not-base64!"}]})
    )
    with pytest.raises(ImageProviderError, match="invalid image output"):
        client.generate_image(model_id="image-model-v1", prompt="test")
    client.close()


def test_insecure_base_url_is_rejected():
    with pytest.raises(ValueError, match="HTTPS"):
        OpenAICompatibleImageAdapter(
            provider_id="test-images",
            base_url="http://images.example/v1",
            api_key="test-secret",
            capabilities=[capability()],
        )
