"""Loopback-only local web app for the DWG workspace and Ollama chat.

This entry point is intentionally separate from the authenticated hosted MCP
service. It serves the local UI and talks only to an Ollama instance on loopback.
"""
from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

import httpx
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

app = FastAPI(title="MEHR AI STUDIO Local", docs_url=None, redoc_url=None)


class ChatRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=6000)
    context: str | None = Field(default=None, max_length=8000)
    model: str | None = Field(default=None, max_length=200)


def _ollama_base_url() -> str:
    value = os.getenv("MEHR_LOCAL_AI_BASE_URL", "http://127.0.0.1:11434").strip().rstrip("/")
    parts = urlsplit(value)
    if (
        parts.scheme != "http"
        or parts.hostname not in {"127.0.0.1", "localhost", "::1"}
        or parts.username is not None
        or parts.password is not None
        or parts.query
        or parts.fragment
        or parts.path not in {"", "/"}
    ):
        raise RuntimeError("local_provider_must_be_loopback_http")
    return value


def _ui_file(name: str) -> Path:
    configured = os.getenv("MEHR_UI_DIR", "").strip()
    root = Path(configured).expanduser() if configured else Path.cwd() / "ui"
    target = (root / name).resolve()
    if target.parent != root.resolve() or not target.is_file():
        raise FileNotFoundError("ui_file_not_found")
    return target


async def _fetch_models(base_url: str) -> list[str]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        response = await client.get(base_url + "/api/tags")
        response.raise_for_status()
        data = response.json()
    raw = data.get("models", []) if isinstance(data, dict) else []
    return sorted({
        str(item.get("name", "")).strip()
        for item in raw
        if isinstance(item, dict) and str(item.get("name", "")).strip()
    })


async def _generate(base_url: str, model: str, prompt: str, context: str | None) -> str:
    system = (
        "شما دستیار مهندسی MEHR AI STUDIO هستید. دقیق و محتاط پاسخ بده. "
        "فقط از اطلاعاتی که در متن درخواست و زمینه ارائه شده استفاده کن. "
        "از روی شمارش رکوردها، مختصات خام یا نوع موجودیت، مساحت، ابعاد، واحد، "
        "صحت هندسه یا مقادیر اجرایی را حدس نزن. اگر داده کافی یا تبدیل OCS/WCS "
        "تأییدشده وجود ندارد، صریحاً محدودیت را اعلام کن. پاسخ را به فارسی بده."
    )
    user_content = prompt.strip()
    if context:
        user_content += "\n\nزمینه نقشه (داده خام/خلاصه؛ نه هندسه تأییدشده):\n" + context.strip()
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user_content},
        ],
        "temperature": 0.2,
        "stream": False,
    }
    async with httpx.AsyncClient(timeout=90.0) as client:
        response = await client.post(base_url + "/v1/chat/completions", json=payload)
        response.raise_for_status()
        data = response.json()
    try:
        answer = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("provider_response_invalid") from exc
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("provider_response_empty")
    return answer.strip()


@app.get("/")
async def dashboard():
    try:
        return FileResponse(_ui_file("index.html"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="dashboard_file_not_found") from exc


@app.get("/dwg-workspace.html")
async def dwg_workspace():
    try:
        return FileResponse(_ui_file("dwg-workspace.html"))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail="dwg_workspace_file_not_found") from exc


@app.get("/api/status")
async def ai_status():
    try:
        base_url = _ollama_base_url()
        models = await _fetch_models(base_url)
    except RuntimeError:
        return {
            "ok": False, "provider": "ollama-local", "token_required": False,
            "error": "unsafe_local_provider_url",
            "message": "آدرس مدل محلی باید روی همین دستگاه باشد.",
        }
    except (httpx.HTTPError, ValueError):
        return {
            "ok": False, "provider": "ollama-local", "token_required": False,
            "error": "ollama_unavailable",
            "message": "Ollama در دسترس نیست؛ آن را اجرا کنید.",
        }
    preferred = os.getenv("MEHR_LOCAL_AI_MODEL", "").strip()
    selected = preferred if preferred in models else (models[0] if models else None)
    if preferred and preferred not in models:
        return {
            "ok": False, "provider": "ollama-local", "token_required": False,
            "error": "configured_model_not_installed", "models": models,
            "message": "مدل انتخاب‌شده نصب نیست؛ یک مدل موجود را انتخاب کنید.",
        }
    return {
        "ok": bool(selected), "provider": "ollama-local", "token_required": False,
        "models": models, "selected_model": selected,
        "message": f"مدل محلی آماده است: {selected}" if selected else "هیچ مدل محلی نصب نشده است.",
    }


@app.post("/api/chat")
async def chat(request: ChatRequest):
    prompt = request.prompt.strip()
    if not prompt:
        raise HTTPException(status_code=422, detail="prompt_required")
    try:
        base_url = _ollama_base_url()
        models = await _fetch_models(base_url)
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="unsafe_local_provider_url") from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(
            status_code=503,
            detail="ollama_unavailable; start Ollama and verify its local service",
        ) from exc
    preferred = os.getenv("MEHR_LOCAL_AI_MODEL", "").strip()
    model = (request.model or preferred or (models[0] if models else "")).strip()
    if not model or model not in models:
        raise HTTPException(
            status_code=409,
            detail={"error": "model_not_installed", "available_models": models},
        )
    try:
        answer = await _generate(base_url, model, prompt, request.context)
    except httpx.HTTPStatusError as exc:
        raise HTTPException(
            status_code=502, detail=f"ollama_generation_failed_http_{exc.response.status_code}"
        ) from exc
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="ollama_generation_failed") from exc
    return {"ok": True, "provider": "ollama-local", "model": model, "answer": answer}


def main() -> None:
    """Start the local UI/API; refuse non-loopback binds."""
    import uvicorn

    host = os.getenv("MEHR_LOCAL_HOST", "127.0.0.1").strip()
    if host not in {"127.0.0.1", "localhost", "::1"}:
        raise ValueError("MEHR_LOCAL_HOST must be loopback; public binding is disabled")
    try:
        port = int(os.getenv("MEHR_LOCAL_PORT", "8765"))
    except ValueError as exc:
        raise ValueError("MEHR_LOCAL_PORT must be an integer") from exc
    if not 1 <= port <= 65535:
        raise ValueError("MEHR_LOCAL_PORT must be between 1 and 65535")
    uvicorn.run(app, host=host, port=port, proxy_headers=False)


if __name__ == "__main__":
    main()
