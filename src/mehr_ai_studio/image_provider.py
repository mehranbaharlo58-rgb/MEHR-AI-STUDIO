"""Single-attempt OpenAI-compatible image generation adapter."""

import base64
import binascii
import math
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class ImageProviderError(RuntimeError):
    """Raised with explicit billing certainty for one provider request."""

    def __init__(
        self,
        message: str,
        *,
        outcome_unknown: bool = False,
        provider_accepted: bool = False,
    ) -> None:
        super().__init__(message)
        self.outcome_unknown = outcome_unknown
        self.provider_accepted = provider_accepted


class ImageOutputContract(BaseModel):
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
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider_id: str
    model_id: str
    outputs: tuple[ImageOutputContract, ...] = Field(min_length=1, max_length=100)


class OpenAICompatibleImageAdapter:
    """OpenAI-compatible /images/generations adapter; never retries paid calls."""

    def __init__(
        self,
        *,
        provider_id: str,
        base_url: str,
        api_key: str,
        timeout_seconds: float = 60.0,
        max_outputs: int = 1,
        client: httpx.Client | None = None,
    ) -> None:
        parsed = urlparse(base_url.strip().rstrip("/"))
        if (
            parsed.scheme != "https"
            or not parsed.netloc
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("base_url must be an absolute HTTPS URL without credentials, query, or fragment")
        if not provider_id.strip() or not api_key.strip():
            raise ValueError("provider_id and api_key are required")
        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0 or max_outputs < 1:
            raise ValueError("timeout_seconds and max_outputs must be positive")
        self.provider_id = provider_id.strip().lower()
        self.base_url = base_url.strip().rstrip("/")
        self.api_key = api_key.strip()
        self.timeout_seconds = timeout_seconds
        self.max_outputs = max_outputs
        self._client = client or httpx.Client(timeout=timeout_seconds)
        self._owns_client = client is None

    def generate_image(
        self,
        *,
        model_id: str,
        prompt: str,
        parameters: dict[str, Any] | None = None,
        n: int = 1,
        response_format: Literal["b64_json", "url"] = "b64_json",
    ) -> ImageGenerationResult:
        if not model_id.strip() or not prompt.strip():
            raise ValueError("model_id and prompt are required")
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= self.max_outputs:
            raise ValueError("n exceeds the configured maximum")
        if response_format not in ("b64_json", "url"):
            raise ValueError("unsupported response_format")
        safe = dict(parameters or {})
        reserved = {"model", "prompt", "n", "response_format"}
        if reserved.intersection(safe):
            raise ValueError("parameters cannot override reserved fields")
        payload = {
            "model": model_id,
            "prompt": prompt.strip(),
            "n": n,
            "response_format": response_format,
            **safe,
        }
        url = self.base_url
        if not url.endswith("/images/generations"):
            url += "/images/generations"
        try:
            response = self._client.post(
                url, json=payload, headers={"Authorization": f"Bearer {self.api_key}"}
            )
            response.raise_for_status()
            body = response.json()
        except httpx.HTTPStatusError as exc:
            raise ImageProviderError(f"provider image request failed: http_{exc.response.status_code}") from exc
        except httpx.TimeoutException as exc:
            raise ImageProviderError(
                "provider image request timed out; outcome is unknown and must be reconciled",
                outcome_unknown=True,
            ) from exc
        except httpx.HTTPError as exc:
            raise ImageProviderError(
                f"provider image request failed: {type(exc).__name__}",
                outcome_unknown=True,
            ) from exc
        except ValueError as exc:
            raise ImageProviderError(
                "provider accepted the request but returned invalid JSON",
                provider_accepted=True,
            ) from exc
        if not isinstance(body, dict) or not isinstance(body.get("data"), list):
            raise ImageProviderError("provider returned an invalid image response", provider_accepted=True)
        if not 1 <= len(body["data"]) <= n:
            raise ImageProviderError("provider returned an unexpected number of images", provider_accepted=True)
        try:
            outputs = tuple(ImageOutputContract.model_validate(item) for item in body["data"])
        except Exception as exc:
            raise ImageProviderError("provider returned an invalid image output", provider_accepted=True) from exc
        return ImageGenerationResult(provider_id=self.provider_id, model_id=model_id, outputs=outputs)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()
