"""Tests for the ten-workstream orchestration layer."""
import asyncio

import pytest

from mehr_ai_studio.agent_team import (
    AGENT_ROLES,
    AgentTask,
    build_project_plan,
    execute_wave,
    list_agents,
)


def test_ten_unique_roles_are_registered():
    agents = list_agents()
    assert len(agents) == 10
    assert len({item["agent_id"] for item in agents}) == 10
    assert {item["agent_id"] for item in agents} == {
        f"A{i}" for i in range(1, 11)
    }


def test_plan_creates_ten_tasks_without_claiming_agents_exist():
    plan = build_project_plan("Ship a safe staging MVP", "Current PR inventory")
    assert len(plan["tasks"]) == 10
    assert plan["execution_mode"] == "planned_only"
    assert plan["persistent_agents_created"] is False
    assert plan["tasks"][6]["agent_id"] == "A7"


def test_plan_rejects_empty_or_oversized_input():
    with pytest.raises(ValueError):
        build_project_plan(" ")
    with pytest.raises(ValueError):
        build_project_plan("goal", "x" * 20001)


def test_execution_requires_explicit_approval():
    async def runner(role, task):
        return {"ok": True}

    task = AgentTask("A1-demo", "A1", "Review product goal", "", "Backlog")
    with pytest.raises(PermissionError):
        asyncio.run(execute_wave([task], runner))


def test_wave_execution_is_bounded_and_isolates_failures():
    async def run():
        active = 0
        peak = 0

        async def runner(role, task):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.01)
            active -= 1
            if role.agent_id == "A2":
                raise RuntimeError("simulated failure")
            return {"agent": role.agent_id}

        tasks = [
            AgentTask(f"{role.agent_id}-task", role.agent_id, "Do scoped work", "", role.deliverable)
            for role in AGENT_ROLES[:4]
        ]
        results = await execute_wave(tasks, runner, max_parallel=2, approved=True)
        assert peak <= 2
        assert [item["status"] for item in results] == [
            "completed", "failed", "completed", "completed"
        ]
        assert results[1]["error"] == "RuntimeError"

    asyncio.run(run())


def test_wave_rejects_invalid_limits_and_duplicate_ids():
    async def runner(role, task):
        return "ok"

    task = AgentTask("same", "A1", "Review", "", "Backlog")
    with pytest.raises(ValueError):
        asyncio.run(execute_wave([task], runner, max_parallel=11, approved=True))
    with pytest.raises(ValueError):
        asyncio.run(execute_wave([task, task], runner, approved=True))
