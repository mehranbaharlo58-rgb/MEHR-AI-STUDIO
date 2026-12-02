"""Single-attempt OpenAI-compatible image generation adapter.

Construction and capability discovery are offline. A paid provider request
occurs only when generate_image is explicitly called.
"""

import base64
import binascii
import math
from collections.abc import Sequence
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .provider_registry import ModelCapabilityContract


class ImageProviderError(RuntimeError):
    """Raised when image generation fails or returns an invalid response."""


class ImageOutputContract(BaseModel):
    """One provider image output; URLs are temporary until copied to durable storage."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    b64_json: str | None = None
    url: str | None = None
    revised_prompt: str | None = Field(default=None, max_length=8000)

    @field_validator("b64_json")
    @classmethod
    def validate_base64_payload(cls, value: str | None) -> str | None:
        if value is not None:
            try:
                decoded = base64.b64decode(value, validate=True)
            except (ValueError, binascii.Error) as exc:
                raise ValueError("b64_json must contain valid base64") from exc
            if not decoded:
                raise ValueError("b64_json cannot decode to an empty image")
        return value

    @model_validator(mode="after")
    def validate_output_source(self):
        if bool(self.b64_json) == bool(self.url):
            raise ValueError("exactly one of b64_json or url must be present")
        if self.url:
            parsed = urlparse(self.url)
            if parsed.scheme != "https" or not parsed.netloc:
                raise ValueError("provider image URL must use HTTPS")
        return self


class ImageGenerationResult(BaseModel):
    """Normalized result returned after one provider submission."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str
    model_id: str
    outputs: tuple[ImageOutputContract, ...] = Field(min_length=1, max_length=100)


class OpenAICompatibleImageAdapter:
    """Adapter for providers implementing POST /images/generations.

    No retry is performed: after a timeout the provider may have accepted and
    charged the request, so callers must reconcile rather than resubmit blindly.
    """

    def __init__(
        self,
        *,
        provider_id: str,
        base_url: str,
        api_key: str,
        capabilities: Sequence[ModelCapabilityContract],
        timeout_seconds: float = 60.0,
        client: httpx.Client | None = None,
    ) -> None:
        if not isinstance(provider_id, str) or not provider_id.strip():
            raise ValueError("provider_id is required")
        if not isinstance(base_url, str) or not base_url.strip():
            raise ValueError("base_url is required")
        if not isinstance(api_key, str) or not api_key.strip():
            raise ValueError("api_key is required")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be a positive finite number")
        normalized_url = base_url.strip().rstrip("/")
        parsed_url = urlparse(normalized_url)
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            raise ValueError("base_url must be an absolute HTTPS URL")
        self.provider_id = provider_id.strip().lower()
        self.base_url = normalized_url
        self.api_key = api_key.strip()
        self.timeout_seconds = timeout_seconds
        self._capabilities = tuple(item.model_copy(deep=True) for item in capabilities)
        if not self._capabilities:
            raise ValueError("at least one image capability is required")
        if any(
            item.provider_id != self.provider_id or item.modality != "image"
            for item in self._capabilities
        ):
            raise ValueError("all capabilities must belong to this image provider")
        model_ids = [item.model_id for item in self._capabilities]
        if len(set(model_ids)) != len(model_ids):
            raise ValueError("image capability model IDs must be unique")
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def list_capabilities(self) -> tuple[ModelCapabilityContract, ...]:
        """Return the configured model catalog without making a network request."""
        return tuple(item.model_copy(deep=True) for item in self._capabilities)

    def generate_image(
        self,
        *,
        model_id: str,
        prompt: str,
        parameters: dict[str, Any] | None = None,
        n: int = 1,
        response_format: Literal["b64_json", "url"] = "b64_json",
    ) -> ImageGenerationResult:
        """Submit exactly one image-generation request; never retry automatically."""
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("prompt is required")
        if isinstance(n, bool) or not isinstance(n, int) or n < 1:
            raise ValueError("n must be a positive integer")
        if response_format not in ("b64_json", "url"):
            raise ValueError("unsupported response_format")
        capability = next(
            (item for item in self._capabilities if item.model_id == model_id), None
        )
        if capability is None or "generate" not in capability.operations:
            raise ImageProviderError("model does not support image generation")
        if n > capability.max_outputs:
            raise ValueError("n exceeds the selected model's max_outputs")
        safe_parameters = dict(parameters or {})
        reserved = {"model", "prompt", "n", "response_format"}
        if reserved.intersection(safe_parameters):
            raise ValueError("parameters cannot override reserved request fields")
        properties = capability.parameter_schema.get("properties", {})
        if safe_parameters and (
            not isinstance(properties, dict)
            or not set(safe_parameters).issubset(properties)
        ):
            raise ValueError("parameters are not declared by the selected model")
        if (
            "size" in safe_parameters
            and capability.resolutions
            and safe_parameters["size"] not in capability.resolutions
        ):
            raise ValueError("size is not supported by the selected model")
        if (
            "aspect_ratio" in safe_parameters
            and capability.aspect_ratios
            and safe_parameters["aspect_ratio"] not in capability.aspect_ratios
        ):
            raise ValueError("aspect_ratio is not supported by the selected model")

        payload = {
            "model": model_id,
            "prompt": prompt.strip(),
            "n": n,
            "response_format": response_format,
            **safe_parameters,
        }
        url = self.base_url
        if not url.endswith("/images/generations"):
            url += "/images/generations"
        try:
            response = self._client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {self.api_key}"},
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            raise ImageProviderError(
                f"provider image request failed: http_{exc.response.status_code}"
            ) from exc
        except httpx.TimeoutException as exc:
            raise ImageProviderError(
                "provider image request timed out; outcome is unknown and must be reconciled"
            ) from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise ImageProviderError(
                f"provider image request failed: {type(exc).__name__}"
            ) from exc

        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ImageProviderError("provider returned an invalid image response")
        if not 1 <= len(body["data"]) <= n:
            raise ImageProviderError("provider returned an unexpected number of images")
        try:
            outputs = tuple(ImageOutputContract.model_validate(item) for item in body["data"])
        except Exception as exc:
            raise ImageProviderError("provider returned an invalid image output") from exc
        return ImageGenerationResult(
            provider_id=self.provider_id,
            model_id=model_id,
            outputs=outputs,
        )

    def close(self) -> None:
        """Close only the HTTP client owned by this adapter."""
        if self._owns_client:
            self._client.close()
