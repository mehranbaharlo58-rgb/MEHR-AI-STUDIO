import asyncio

import httpx
import pytest

from mehr_ai_studio import local_app


def _request(method, path, **kwargs):
    async def run():
        transport = httpx.ASGITransport(app=local_app.app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            return await client.request(method, path, **kwargs)
    return asyncio.run(run())


def test_ollama_url_is_loopback_only(monkeypatch):
    monkeypatch.setenv("MEHR_LOCAL_AI_BASE_URL", "http://127.0.0.1:11434")
    assert local_app._ollama_base_url() == "http://127.0.0.1:11434"
    monkeypatch.setenv("MEHR_LOCAL_AI_BASE_URL", "https://api.example.test")
    with pytest.raises(RuntimeError, match="loopback"):
        local_app._ollama_base_url()


def test_status_discovers_local_models_without_api_key(monkeypatch):
    monkeypatch.delenv("MEHR_LOCAL_AI_MODEL", raising=False)

    async def fake_models(_base):
        return ["qwen2.5:7b", "llama3.2:3b"]

    monkeypatch.setattr(local_app, "_fetch_models", fake_models)
    response = _request("GET", "/api/status")

    assert response.status_code == 200
    assert response.json() == {
        "ok": True,
        "provider": "ollama-local",
        "token_required": False,
        "models": ["qwen2.5:7b", "llama3.2:3b"],
        "selected_model": "qwen2.5:7b",
        "message": "مدل محلی آماده است: qwen2.5:7b",
    }


def test_chat_uses_selected_installed_model_and_context(monkeypatch):
    captured = {}

    async def fake_models(_base):
        return ["qwen2.5:7b"]

    async def fake_generate(_base, model, prompt, context):
        captured.update(model=model, prompt=prompt, context=context)
        return "پاسخ آزمایشی"

    monkeypatch.setattr(local_app, "_fetch_models", fake_models)
    monkeypatch.setattr(local_app, "_generate", fake_generate)
    response = _request(
        "POST",
        "/api/chat",
        json={
            "prompt": "این نقشه چه رکوردهایی دارد؟",
            "model": "qwen2.5:7b",
            "context": "{\"object_count\":12}",
        },
    )

    assert response.status_code == 200
    assert response.json()["answer"] == "پاسخ آزمایشی"
    assert response.json()["provider"] == "ollama-local"
    assert captured == {
        "model": "qwen2.5:7b",
        "prompt": "این نقشه چه رکوردهایی دارد؟",
        "context": "{\"object_count\":12}",
    }


def test_chat_rejects_model_not_installed(monkeypatch):
    async def fake_models(_base):
        return ["qwen2.5:7b"]

    monkeypatch.setattr(local_app, "_fetch_models", fake_models)
    response = _request(
        "POST", "/api/chat",
        json={"prompt": "سلام", "model": "missing-model"},
    )

    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "model_not_installed"


def test_status_reports_ollama_unavailable_without_fake_readiness(monkeypatch):
    async def unavailable(_base):
        raise httpx.ConnectError("offline")

    monkeypatch.setattr(local_app, "_fetch_models", unavailable)
    response = _request("GET", "/api/status")

    assert response.status_code == 200
    assert response.json()["ok"] is False
    assert response.json()["error"] == "ollama_unavailable"
    assert response.json()["token_required"] is False


def test_local_server_refuses_public_bind(monkeypatch):
    monkeypatch.setenv("MEHR_LOCAL_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="loopback"):
        local_app.main()
