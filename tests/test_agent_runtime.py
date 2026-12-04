"""Tests for local-only specialist execution and model distribution."""
import asyncio

from mehr_ai_studio.agent_runtime import execute_local_agent_wave
from mehr_ai_studio.ai_stack import AIModel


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
            return {"text": f"{model_id} completed: {task[:24]}" + "x" * 13000}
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
    assert all(
        len(item["output"]["text"]) <= 12000 + 100
        for item in result["results"]
    )
    assert all(
        "[Output truncated at 12,000 characters" in item["output"]["text"]
        for item in result["results"]
    )


def test_full_project_runs_waves_in_order_and_hands_context_forward(monkeypatch):
    from mehr_ai_studio.agent_runtime import execute_local_agent_project

    calls = []

    async def fake_wave(goal, *, registry_store, wave_number, context, confirmed):
        calls.append((wave_number, context, confirmed))
        return {
            "ok": True,
            "agent_count": {1: 3, 2: 7, 3: 2}[wave_number],
            "completed": {1: 3, 2: 7, 3: 2}[wave_number],
            "failed": 0,
            "results": [{
                "agent_id": f"A{wave_number}",
                "status": "completed",
                "output": {"text": f"wave-{wave_number}-finding"},
            }],
        }

    monkeypatch.setattr("mehr_ai_studio.agent_runtime.execute_local_agent_wave", fake_wave)
    result = asyncio.run(execute_local_agent_project(
        "Finish the staging MVP",
        registry_store=EmptyRegistry(),
        context="baseline context",
        confirmed=True,
    ))

    assert result["ok"] is True
    assert result["status"] == "all_waves_completed"
    assert result["total_agent_tasks"] == 12
    assert [item[0] for item in calls] == [1, 2, 3]
    assert calls[0][1] == "baseline context"
    assert "wave-1-finding" in calls[1][1]
    assert "wave-1-finding" in calls[2][1]
    assert "wave-2-finding" in calls[2][1]
    assert all(item[2] is True for item in calls)


def test_full_project_stops_after_a_blocked_wave(monkeypatch):
    from mehr_ai_studio.agent_runtime import execute_local_agent_project

    calls = []

    async def fake_wave(goal, *, registry_store, wave_number, context, confirmed):
        calls.append(wave_number)
        if wave_number == 2:
            return {"ok": False, "error": "no_runnable_local_models"}
        return {
            "ok": True, "agent_count": 3, "completed": 3, "failed": 0,
            "results": [],
        }

    monkeypatch.setattr("mehr_ai_studio.agent_runtime.execute_local_agent_wave", fake_wave)
    result = asyncio.run(execute_local_agent_project(
        "Finish the staging MVP",
        registry_store=EmptyRegistry(),
        confirmed=True,
    ))

    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert result["completed_waves"] == 1
    assert result["blocked_wave"] == 2
    assert calls == [1, 2]


def test_full_project_persists_unexpected_wave_exception_as_blocked(monkeypatch, tmp_path):
    from mehr_ai_studio.agent_run_store import AgentRunStore
    from mehr_ai_studio.agent_runtime import execute_local_agent_project

    async def broken_wave(*_args, **_kwargs):
        raise RuntimeError("simulated adapter crash")

    monkeypatch.setattr("mehr_ai_studio.agent_runtime.execute_local_agent_wave", broken_wave)
    run_store = AgentRunStore(tmp_path / "runs.sqlite3")
    result = asyncio.run(execute_local_agent_project(
        "Recover from an unexpected adapter crash",
        registry_store=EmptyRegistry(),
        confirmed=True,
        run_store=run_store,
    ))

    assert result["ok"] is False
    assert result["status"] == "blocked"
    assert result["waves"][0]["error"] == "agent_wave_execution_exception"
    saved = run_store.read_run(result["run_id"])
    assert saved["status"] == "blocked"
    assert saved["error"] == "agent_wave_execution_exception"


def test_full_project_requires_confirmation_and_bounds_context():
    from mehr_ai_studio.agent_runtime import execute_local_agent_project

    denied = asyncio.run(execute_local_agent_project(
        "Goal", registry_store=EmptyRegistry(), confirmed=False
    ))
    oversized = asyncio.run(execute_local_agent_project(
        "Goal", registry_store=EmptyRegistry(), context="x" * 8001, confirmed=True
    ))

    assert denied["error"] == "explicit_local_execution_confirmation_required"
    assert oversized["error"] == "project_context_exceeds_8000_characters"


def test_agent_project_persists_checkpoint_and_resumes_from_last_success(monkeypatch, tmp_path):
    from mehr_ai_studio.agent_run_store import AgentRunStore
    from mehr_ai_studio.agent_runtime import (
        execute_local_agent_project,
        resume_local_agent_project,
    )

    calls = []

    async def fake_wave(goal, *, registry_store, wave_number, context, confirmed):
        calls.append((wave_number, context))
        if wave_number == 2 and calls.count((2, context)) == 1:
            return {
                "ok": False, "agent_count": 7, "completed": 5, "failed": 2,
                "error": "local_model_execution_failed", "results": [],
            }
        return {
            "ok": True,
            "agent_count": {1: 3, 2: 7, 3: 2}[wave_number],
            "completed": {1: 3, 2: 7, 3: 2}[wave_number],
            "failed": 0,
            "results": [{
                "agent_id": f"A{wave_number}",
                "status": "completed",
                "output": {"text": f"verified-wave-{wave_number}"},
            }],
        }

    monkeypatch.setattr("mehr_ai_studio.agent_runtime.execute_local_agent_wave", fake_wave)
    run_store = AgentRunStore(tmp_path / "runs.sqlite3")
    first = asyncio.run(execute_local_agent_project(
        "Complete the staging MVP",
        registry_store=EmptyRegistry(),
        context="baseline",
        confirmed=True,
        run_store=run_store,
    ))

    assert first["status"] == "blocked"
    run_id = first["run_id"]
    blocked = run_store.read_run(run_id)
    assert blocked["status"] == "blocked"
    assert blocked["completed_waves"] == 1
    assert "verified-wave-1" in blocked["checkpoint_context"]

    resumed = asyncio.run(resume_local_agent_project(
        run_id,
        registry_store=EmptyRegistry(),
        run_store=run_store,
        confirmed=True,
    ))

    assert resumed["ok"] is True
    assert resumed["status"] == "all_waves_completed"
    assert resumed["completed_waves"] == 3
    assert resumed["total_agent_tasks"] == 12
    assert [item[0] for item in calls] == [1, 2, 2, 3]
    assert "verified-wave-1" in calls[-1][1]
    completed = run_store.read_run(run_id)
    assert completed["status"] == "completed"
    assert completed["completed_waves"] == 3


def test_agent_project_resume_rejects_non_blocked_runs(tmp_path):
    from mehr_ai_studio.agent_run_store import AgentRunStore
    from mehr_ai_studio.agent_runtime import resume_local_agent_project

    run_store = AgentRunStore(tmp_path / "runs.sqlite3")
    run = run_store.create_run("Complete the staging MVP")
    result = asyncio.run(resume_local_agent_project(
        run["run_id"],
        registry_store=EmptyRegistry(),
        run_store=run_store,
        confirmed=True,
    ))
    assert result["ok"] is False
    assert result["error"] == "agent_run_not_resumable"
    assert result["status"] == "running"
