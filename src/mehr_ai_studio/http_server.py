"""Authenticated MCP and image REST API entry point.

The REST API verifies the same OIDC bearer token as MCP, derives tenant scope
only from verified claims, and never accepts tenant IDs from request bodies.
TLS must terminate at a trusted reverse proxy or hosting platform.
"""

from __future__ import annotations

import json
import os
from urllib.parse import urlparse

from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Mount, Route

from .auth_context import tenant_id_from_access_token
from .config import settings
from .authenticated_server import (
    build_authenticated_server,
    build_oidc_auth_components_from_env,
)
from .image_pipeline import ImagePipelineError
from .image_rate_limit import SQLiteTenantRateLimiter
from .image_runtime import build_image_manager

MAX_IMAGE_REQUEST_BYTES = 64 * 1024


def _bearer(request: Request) -> str | None:
    value = request.headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


async def _tenant(request: Request, verifier) -> str | None:
    token = _bearer(request)
    if token is None:
        return None
    verified = await verifier.verify_token(token)
    if verified is None:
        return None
    try:
        return tenant_id_from_access_token(verified)
    except PermissionError:
        return None


async def _read_limited_json(request: Request, limit: int = MAX_IMAGE_REQUEST_BYTES):
    """Read a JSON body with a hard streaming cap, including chunked requests."""
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        try:
            if int(declared_length) > limit:
                raise OverflowError
        except ValueError as exc:
            raise ValueError("invalid Content-Length header") from exc
        except OverflowError:
            raise

    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > limit:
            raise OverflowError
        chunks.append(chunk)
    try:
        return json.loads(b"".join(chunks))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ValueError("invalid JSON body") from exc


def create_app(*, rate_limiter=None):
    """Build authenticated MCP and image endpoints; no public bind is implied."""
    verifier, auth_settings = build_oidc_auth_components_from_env()
    limiter = rate_limiter or SQLiteTenantRateLimiter(settings.database_path)
    read_limit = int(os.getenv("MEHR_IMAGE_READ_PER_MINUTE", "120"))
    generate_per_minute = int(os.getenv("MEHR_IMAGE_GENERATE_PER_MINUTE", "3"))
    generate_per_day = int(os.getenv("MEHR_IMAGE_GENERATE_PER_DAY", "20"))
    if min(read_limit, generate_per_minute, generate_per_day) < 1:
        raise ValueError("image rate limits must be positive integers")

    def rate_limit_response(tenant_id: str, action: str):
        limits = (
            ((60, generate_per_minute), (86400, generate_per_day))
            if action == "generate" else ((60, read_limit),)
        )
        allowed, retry_after = limiter.consume(tenant_id, f"image.{action}", limits)
        if allowed:
            return None
        return JSONResponse(
            {"error": "rate_limited", "retry_after_seconds": retry_after},
            status_code=429,
            headers={"Retry-After": str(retry_after)},
        )
    server = build_authenticated_server(
        token_verifier=verifier,
        auth_settings=auth_settings,
    )
    mcp_app = server.streamable_http_app()

    async def image_models(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "read")
        if limited is not None:
            return limited
        manager = build_image_manager(tenant_id)
        models = [
            {
                "id": model.id,
                "name": model.name,
                "provider": model.provider,
                "status": model.status,
            }
            for model in manager.registry.list()
            if "image" in model.output_modalities
            and model.status in {"configured", "tested"}
            and model.id in manager.adapters
        ]
        return JSONResponse({"models": models})

    async def image_credits(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "read")
        if limited is not None:
            return limited
        manager = build_image_manager(tenant_id)
        return JSONResponse(manager.credit_balance(tenant_id))

    async def create_image_job(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "generate")
        if limited is not None:
            return limited
        try:
            body = await _read_limited_json(request)
            if not isinstance(body, dict):
                raise TypeError("JSON object required")
            manager = build_image_manager(tenant_id)
            job = manager.create_job(
                tenant_id=tenant_id,
                catalog_model_id=body.get("catalog_model_id", ""),
                prompt=body.get("prompt", ""),
                idempotency_key=body.get("idempotency_key", ""),
            )
            import asyncio

            result = await asyncio.to_thread(
                manager.execute_job, tenant_id, job["job_id"]
            )
            return JSONResponse({
                "job": result,
                "assets": manager.list_assets(tenant_id)
                if result["status"] == "succeeded" else [],
                "credit_balance": manager.credit_balance(tenant_id),
            })
        except OverflowError:
            return JSONResponse({"error": "request_too_large"}, status_code=413)
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)
        except ImagePipelineError as exc:
            status = 402 if "insufficient" in str(exc) else 400
            return JSONResponse({"error": str(exc)}, status_code=status)

    async def read_image_job(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "read")
        if limited is not None:
            return limited
        manager = build_image_manager(tenant_id)
        try:
            return JSONResponse({"job": manager.get_job(tenant_id, request.path_params["job_id"])})
        except ImagePipelineError:
            return JSONResponse({"error": "not_found"}, status_code=404)

    async def list_image_assets(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "read")
        if limited is not None:
            return limited
        manager = build_image_manager(tenant_id)
        try:
            limit = int(request.query_params.get("limit", "50"))
            return JSONResponse({"assets": manager.list_assets(tenant_id, limit=limit)})
        except (ValueError, TypeError) as exc:
            return JSONResponse({"error": str(exc)}, status_code=400)

    async def read_image_asset(request: Request):
        tenant_id = await _tenant(request, verifier)
        if tenant_id is None:
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        limited = rate_limit_response(tenant_id, "read")
        if limited is not None:
            return limited
        manager = build_image_manager(tenant_id)
        try:
            asset = manager.read_asset(tenant_id, request.path_params["asset_id"])
        except ImagePipelineError:
            return JSONResponse({"error": "not_found"}, status_code=404)
        return Response(
            content=asset["data"],
            media_type=asset["mime_type"],
            headers={
                "Cache-Control": "private, no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    routes = [
        Route("/api/image/models", image_models, methods=["GET"]),
        Route("/api/image/credits", image_credits, methods=["GET"]),
        Route("/api/image/jobs", create_image_job, methods=["POST"]),
        Route("/api/image/jobs/{job_id:str}", read_image_job, methods=["GET"]),
        Route("/api/image/assets", list_image_assets, methods=["GET"]),
        Route("/api/image/assets/{asset_id:str}", read_image_asset, methods=["GET"]),
        Mount("/", app=mcp_app),
    ]
    app = Starlette(routes=routes)
    raw_origins = os.getenv("MEHR_ALLOWED_ORIGINS", "").strip()
    if not raw_origins:
        return app
    origins = [origin.strip() for origin in raw_origins.split(",") if origin.strip()]
    if not origins or "*" in origins:
        raise ValueError("MEHR_ALLOWED_ORIGINS must contain explicit origins; wildcards are forbidden")
    normalized_origins = []
    for origin in origins:
        parsed = urlparse(origin)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in {"", "/"}
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("MEHR_ALLOWED_ORIGINS entries must be HTTPS origins without credentials, paths, query, or fragments")
        normalized_origins.append(f"https://{parsed.netloc}")
    return CORSMiddleware(
        app,
        allow_origins=list(dict.fromkeys(normalized_origins)),
        allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "Mcp-Session-Id", "Mcp-Protocol-Version", "Last-Event-ID"],
        expose_headers=["Mcp-Session-Id", "Mcp-Protocol-Version"],
        allow_credentials=False,
        max_age=600,
    )


def main() -> None:
    """Run the authenticated HTTP service; public binding is an explicit choice."""
    host = os.getenv("MEHR_HTTP_HOST", "127.0.0.1").strip()
    port_text = os.getenv("MEHR_HTTP_PORT", "8000").strip()
    try:
        port = int(port_text)
    except ValueError as exc:
        raise ValueError("MEHR_HTTP_PORT must be an integer") from exc
    if not host or not 1 <= port <= 65535:
        raise ValueError("MEHR_HTTP_HOST and a valid MEHR_HTTP_PORT are required")
    import uvicorn

    uvicorn.run(create_app(), host=host, port=port, proxy_headers=False)


if __name__ == "__main__":
    main()
