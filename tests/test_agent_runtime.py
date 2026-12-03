"""Tests for the local-only specialist execution adapter."""
import asyncio

from mehr_ai_studio.agent_runtime import execute_local_agent_wave


class EmptyRegistry:
    def list(self):
        return []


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
    assert result["paid_provider_calls"] if "paid_provider_calls" in result else True


def test_local_wave_rejects_unknown_wave_before_model_discovery():
    result = asyncio.run(execute_local_agent_wave(
        "Run the first wave", registry_store=EmptyRegistry(),
        wave_number=4, confirmed=True,
    ))
    assert result == {
        "ok": False,
        "error": "wave_number_must_be_between_1_and_3",
    }
