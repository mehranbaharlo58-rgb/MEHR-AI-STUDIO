"""Tests for local-only specialist execution and model distribution."""
import asyncio

from mehr_ai_studio.ai_stack import AIModel
from mehr_ai_studio.agent_runtime import execute_local_agent_wave


class EmptyRegistry:
    def list(self):
        return []


class ModelRegistry:
    def __init__(self, models):
        self.models = models

    def list(self):
        return self.models


def local_model(model_id):
    return AIModel(
        id=model_id,
        name=f"Local {model_id}",
        provider="Ollama",
        category="language",
        capabilities=["reasoning", "text-generation"],
        task_tags=["agents", "analysis", "coding", "research"],
        input_modalities=["text"],
        output_modalities=["text"],
        access_mode="local_runtime",
        availability="local",
        status="configured",
        model_id="qwen2.5:7b",
        endpoint="http://127.0.0.1:11434/v1",
        auth_required=False,
        max_concurrency=1,
    )


def test_local_wave_requires_explicit_confirmation():
    result = asyncio.run(execute_local_agent_wave(
        "Run the first wave", registry_store=EmptyRegistry(), confirmed=False
    ))
    assert result == {
        "ok": False,
        "error": "explicit_local_execution_confirmation_required",
    }


def test_local_wave_refuses_when_no_local_runtime_is_registered():
    result = asyncio.run(execute_local_agent_wave(
        "Run the first wave", registry_store=EmptyRegistry(), confirmed=True
    ))
    assert result["ok"] is False
    assert result["error"] == "no_runnable_local_models"


def test_local_wave_rejects_unknown_wave_before_model_discovery():
    result = asyncio.run(execute_local_agent_wave(
        "Run the first wave", registry_store=EmptyRegistry(),
        wave_number=4, confirmed=True,
    ))
    assert result == {
        "ok": False,
        "error": "wave_number_must_be_between_1_and_3",
    }


def test_local_wave_distributes_tasks_across_registered_local_models(monkeypatch):
    models = [local_model(f"ollama-local-{index}") for index in range(3)]
    active = 0
    peak = 0
    calls = []

    def make_adapter(model_id):
        async def adapter(_model, task):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            calls.append(model_id)
            await asyncio.sleep(0.04)
            active -= 1
            return {"text": f"{model_id} completed: {task[:24]}"}
        return adapter

    def fake_build_adapters(selected_models, **kwargs):
        assert kwargs["default_endpoint"] == ""
        assert kwargs["default_api_key"] == ""
        assert all(model.access_mode == "local_runtime" for model in selected_models)
        return {model.id: make_adapter(model.id) for model in selected_models}

    monkeypatch.setattr("mehr_ai_studio.agent_runtime.build_adapters", fake_build_adapters)
    result = asyncio.run(execute_local_agent_wave(
        "Build a reliable staging MVP",
        registry_store=ModelRegistry(models),
        wave_number=1,
        confirmed=True,
    ))

    assert result["ok"] is True
    assert result["execution_mode"] == "local_only"
    assert result["paid_provider_calls"] == 0
    assert result["agent_count"] == 3
    assert result["completed"] == 3
    assert peak >= 2
    assert set(calls) == {model.id for model in models}
    assert all(item["status"] == "completed" for item in result["results"])
