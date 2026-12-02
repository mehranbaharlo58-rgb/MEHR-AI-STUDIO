"""Tests for authenticated MCP and image REST API entry points."""

import asyncio
from types import SimpleNamespace

import httpx
import pytest

from mehr_ai_studio import http_server


async def fake_mcp_asgi(scope, receive, send):
    await send({"type": "http.response.start", "status": 204, "headers": []})
    await send({"type": "http.response.body", "body": b""})


class FakeVerifier:
    async def verify_token(self, token):
        if token != "valid-token":
            return None
        return SimpleNamespace(
            subject="user-a",
            claims={"tenant_id": "tenant-a"},
        )


class FakeServer:
    def streamable_http_app(self):
        return fake_mcp_asgi


class FakeRateLimiter:
    def __init__(self, denied_actions=()):
        self.denied_actions = set(denied_actions)
        self.calls = []

    def consume(self, tenant_id, action, limits):
        self.calls.append((tenant_id, action, limits))
        return action not in self.denied_actions, 17 if action in self.denied_actions else 0


def configure_app(monkeypatch, verifier=None, rate_limiter=None):
    verifier = verifier or FakeVerifier()
    monkeypatch.setattr(
        http_server,
        "build_oidc_auth_components_from_env",
        lambda: (verifier, SimpleNamespace()),
    )
    monkeypatch.setattr(
        http_server,
        "build_authenticated_server",
        lambda **kwargs: FakeServer(),
    )
    return http_server.create_app(rate_limiter=rate_limiter or FakeRateLimiter())


def request(app, method, path, **kwargs):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://testserver",
        ) as client:
            return await client.request(method, path, **kwargs)
    return asyncio.run(run())


def test_create_app_registers_mcp_and_image_api_routes(monkeypatch):
    app = configure_app(monkeypatch)
    paths = {route.path for route in app.routes}
    assert {
        "/api/image/models",
        "/api/image/credits",
        "/api/image/jobs",
        "/api/image/jobs/{job_id:str}",
        "/api/image/assets",
        "/api/image/assets/{asset_id:str}",
        "",
    }.issubset(paths)


def test_image_api_rejects_missing_or_invalid_bearer_token(monkeypatch):
    app = configure_app(monkeypatch)
    assert request(app, "GET", "/api/image/credits").status_code == 401
    assert request(
        app, "GET", "/api/image/credits",
        headers={"Authorization": "Bearer invalid-token"},
    ).status_code == 401


def test_image_api_uses_verified_tenant_claim(monkeypatch):
    class Manager:
        def credit_balance(self, tenant_id):
            return {"tenant": tenant_id, "available": 7, "reserved": 0}

    seen = []
    monkeypatch.setattr(
        http_server, "build_image_manager",
        lambda tenant_id: seen.append(tenant_id) or Manager(),
    )
    app = configure_app(monkeypatch)
    response = request(
        app, "GET", "/api/image/credits",
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 200
    assert response.json()["tenant"] == "tenant-a"
    assert seen == ["tenant-a"]


def test_image_job_endpoint_uses_verified_tenant_and_executes_one_job(monkeypatch):
    class Manager:
        def create_job(self, **kwargs):
            assert kwargs["tenant_id"] == "tenant-a"
            return {"job_id": "job-1"}

        def execute_job(self, tenant_id, job_id):
            assert (tenant_id, job_id) == ("tenant-a", "job-1")
            return {"job_id": job_id, "status": "succeeded"}

        def list_assets(self, tenant_id):
            return [{"asset_id": "asset-1", "tenant_id": tenant_id}]

        def credit_balance(self, tenant_id):
            return {"available": 4, "reserved": 0}

    monkeypatch.setattr(http_server, "build_image_manager", lambda tenant_id: Manager())
    app = configure_app(monkeypatch)
    response = request(
        app, "POST", "/api/image/jobs",
        headers={"Authorization": "Bearer valid-token"},
        json={
            "catalog_model_id": "image-model",
            "prompt": "architectural sketch",
            "idempotency_key": "request-1",
        },
    )
    assert response.status_code == 200
    assert response.json()["job"]["status"] == "succeeded"
    assert response.json()["assets"][0]["tenant_id"] == "tenant-a"


def test_image_job_rejects_oversized_content_length_before_parsing(monkeypatch):
    app = configure_app(monkeypatch)
    response = request(
        app, "POST", "/api/image/jobs",
        headers={
            "Authorization": "Bearer valid-token",
            "Content-Type": "application/json",
            "Content-Length": str(http_server.MAX_IMAGE_REQUEST_BYTES + 1),
        },
        content=b"",
    )
    assert response.status_code == 413
    assert response.json()["error"] == "request_too_large"


def test_image_job_rejects_oversized_streamed_body(monkeypatch):
    app = configure_app(monkeypatch)
    response = request(
        app, "POST", "/api/image/jobs",
        headers={
            "Authorization": "Bearer valid-token",
            "Content-Type": "application/json",
        },
        content=b"x" * (http_server.MAX_IMAGE_REQUEST_BYTES + 1),
    )
    assert response.status_code == 413
    assert response.json()["error"] == "request_too_large"


def test_http_main_defaults_to_loopback_and_disables_proxy_header_trust(monkeypatch):
    import uvicorn

    calls = {}
    monkeypatch.setattr(http_server, "create_app", lambda: "asgi-app")
    monkeypatch.setattr(
        uvicorn, "run", lambda app, **kwargs: calls.update({"app": app, **kwargs})
    )
    monkeypatch.delenv("MEHR_HTTP_HOST", raising=False)
    monkeypatch.delenv("MEHR_HTTP_PORT", raising=False)
    http_server.main()
    assert calls == {
        "app": "asgi-app",
        "host": "127.0.0.1",
        "port": 8000,
        "proxy_headers": False,
    }


def test_http_main_rejects_invalid_port_before_starting_server(monkeypatch):
    monkeypatch.setenv("MEHR_HTTP_PORT", "not-a-port")
    with pytest.raises(ValueError, match="MEHR_HTTP_PORT"):
        http_server.main()


def test_create_app_wraps_routes_with_exact_cors_allowlist(monkeypatch):
    from starlette.middleware.cors import CORSMiddleware

    monkeypatch.setenv(
        "MEHR_ALLOWED_ORIGINS",
        "https://studio.example.test, https://preview.example.test",
    )
    app = configure_app(monkeypatch)
    assert isinstance(app, CORSMiddleware)
    assert app.allow_origins == [
        "https://studio.example.test",
        "https://preview.example.test",
    ]
    assert app.allow_credentials is False
    assert "authorization" in app.allow_headers


def test_create_app_rejects_wildcard_cors_origin(monkeypatch):
    monkeypatch.setenv("MEHR_ALLOWED_ORIGINS", "*")
    with pytest.raises(ValueError, match="wildcards are forbidden"):
        configure_app(monkeypatch)


def test_create_app_rejects_insecure_or_non_origin_cors_entries(monkeypatch):
    for value in (
        "http://studio.example.test",
        "https://user:pass@studio.example.test",
        "https://studio.example.test/dashboard",
        "https://studio.example.test?debug=1",
    ):
        monkeypatch.setenv("MEHR_ALLOWED_ORIGINS", value)
        with pytest.raises(ValueError, match="HTTPS origins"):
            configure_app(monkeypatch)


def test_create_app_normalizes_trailing_slash_and_deduplicates_origins(monkeypatch):
    from starlette.middleware.cors import CORSMiddleware

    monkeypatch.setenv(
        "MEHR_ALLOWED_ORIGINS",
        "https://studio.example.test/,https://studio.example.test",
    )
    app = configure_app(monkeypatch)
    assert isinstance(app, CORSMiddleware)
    assert app.allow_origins == ["https://studio.example.test"]


def test_mcp_endpoint_remains_mounted_alongside_image_rest_routes(monkeypatch):
    app = configure_app(monkeypatch)
    response = request(app, "GET", "/mcp")
    assert response.status_code == 204


def test_image_generation_rate_limit_returns_429_before_creating_job(monkeypatch):
    called = []
    monkeypatch.setattr(
        http_server, "build_image_manager",
        lambda tenant_id: called.append(tenant_id),
    )
    limiter = FakeRateLimiter(denied_actions={"image.generate"})
    app = configure_app(monkeypatch, rate_limiter=limiter)
    response = request(
        app, "POST", "/api/image/jobs",
        headers={"Authorization": "Bearer valid-token"},
        json={
            "catalog_model_id": "image-model",
            "prompt": "must not run",
            "idempotency_key": "limited",
        },
    )
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "17"
    assert response.json()["error"] == "rate_limited"
    assert called == []
    assert limiter.calls == [
        ("tenant-a", "image.generate", ((60, 3), (86400, 20)))
    ]


def test_image_read_rate_limit_is_tenant_scoped(monkeypatch):
    limiter = FakeRateLimiter(denied_actions={"image.read"})
    app = configure_app(monkeypatch, rate_limiter=limiter)
    response = request(
        app, "GET", "/api/image/credits",
        headers={"Authorization": "Bearer valid-token"},
    )
    assert response.status_code == 429
    assert limiter.calls[0][0:2] == ("tenant-a", "image.read")
