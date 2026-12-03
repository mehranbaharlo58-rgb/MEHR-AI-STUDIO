"""Ten-workstream project orchestration for MEHR AI Studio.

This module defines bounded specialist workstreams and a pluggable execution
interface. It does not create persistent agents or call paid providers by itself.
The host must inject a runner backed by configured, approved connectors.
"""
from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import asdict, dataclass
from typing import Any


@dataclass(frozen=True)
class AgentRole:
    agent_id: str
    title: str
    mission: str
    capabilities: tuple[str, ...]
    deliverable: str
    dependencies: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentTask:
    task_id: str
    agent_id: str
    objective: str
    input_context: str
    deliverable: str
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class AgentResult:
    task_id: str
    agent_id: str
    status: str
    output: Any = None
    error: str | None = None
    elapsed_ms: int = 0


AGENT_ROLES: tuple[AgentRole, ...] = (
    AgentRole("A1", "Product & Delivery Analyst",
              "Rank customer value, define MVP scope, acceptance criteria and release gates.",
              ("product", "requirements", "prioritization"), "Ranked backlog and acceptance criteria"),
    AgentRole("A2", "Chief Architect & Integrator",
              "Own architecture boundaries, contracts, dependency order and integration decisions.",
              ("architecture", "integration", "api-contracts"), "Architecture and integration plan"),
    AgentRole("A3", "OSS & Competitor Researcher",
              "Audit competitors and open-source candidates for fit, license, security and maintenance.",
              ("research", "opensource", "licensing"), "Evidence-backed reuse matrix"),
    AgentRole("A4", "Provider Registry Engineer",
              "Normalize AI provider capabilities, routing, health evidence and model metadata.",
              ("providers", "registry", "routing"), "Provider contract and adapter review"),
    AgentRole("A5", "Realtime Voice/Vision Engineer",
              "Own realtime sessions, voice/video adapters, consent and bounded camera sampling.",
              ("realtime", "voice", "vision"), "Realtime design and test plan"),
    AgentRole("A6", "Media Jobs Engineer",
              "Own asynchronous image, video and audio jobs, retries, storage and recovery.",
              ("media", "jobs", "storage"), "Media job contract and recovery tests"),
    AgentRole("A7", "MCP, Identity & Credit-Safety Engineer",
              "Review tool execution, tenant authorization, approval signatures, idempotency and ledger safety.",
              ("mcp", "security", "identity", "credits"), "Threat model and security acceptance tests"),
    AgentRole("A8", "Construction AI Product Engineer",
              "Deliver Persian construction workflows with measurable domain correctness.",
              ("construction", "civil", "documents"), "One customer-testable construction workflow"),
    AgentRole("A9", "UX & Desktop Context Engineer",
              "Own bilingual UX, RTL/LTR flows, accessibility, consent and desktop action boundaries.",
              ("ux", "frontend", "desktop"), "UX flow and desktop safety contract"),
    AgentRole("A10", "QA, Security & Release Engineer",
              "Independently verify diffs, current-head CI, security, staging and rollback readiness.",
              ("qa", "testing", "security", "release"), "Independent verification report"),
)

_ROLE_BY_ID = {role.agent_id: role for role in AGENT_ROLES}
if len(_ROLE_BY_ID) != 10:  # defensive invariant
    raise RuntimeError("agent role identifiers must be unique")


# These are sequencing gates, not claims that a task has already been executed.
_EXECUTION_WAVES: tuple[tuple[str, ...], ...] = (
    ("A1", "A2", "A10"),
    ("A3", "A4", "A5", "A6", "A7", "A8", "A9"),
    ("A2", "A10"),
)


def list_agents() -> list[dict[str, Any]]:
    """Return the ten configured workstream definitions."""
    return [asdict(role) for role in AGENT_ROLES]


def build_project_plan(goal: str, context: str = "") -> dict[str, Any]:
    """Build ten bounded work assignments; no model/provider is invoked."""
    goal = goal.strip()
    if not goal:
        raise ValueError("goal must not be empty")
    if len(goal) > 4000 or len(context) > 20000:
        raise ValueError("goal or context exceeds the configured limit")

    tasks = []
    for role in AGENT_ROLES:
        tasks.append(AgentTask(
            task_id=f"{role.agent_id}-" + re.sub(r"[^a-z0-9]+", "-", goal.lower()).strip("-")[:36],
            agent_id=role.agent_id,
            objective=f"{role.mission} Project goal: {goal}",
            input_context=context,
            deliverable=role.deliverable,
            depends_on=role.dependencies,
        ))
    return {
        "project_goal": goal,
        "execution_waves": [list(wave) for wave in _EXECUTION_WAVES],
        "tasks": [asdict(task) for task in tasks],
        "execution_mode": "planned_only",
        "persistent_agents_created": False,
        "approval_required_for": [
            "paid_provider_calls", "external_purchases", "production_deployments",
            "contracts", "payments", "irreversible_actions",
        ],
    }


AgentRunner = Callable[[AgentRole, AgentTask], Awaitable[Any]]


async def execute_wave(
    tasks: Sequence[AgentTask | dict[str, Any]],
    runner: AgentRunner,
    *,
    max_parallel: int = 5,
    timeout_s: float = 120.0,
    approved: bool = False,
) -> list[dict[str, Any]]:
    """Execute one explicitly approved wave with bounded concurrency.

    The caller supplies the real model/tool runner. No paid or irreversible
    operation is permitted by this coordinator; those remain external approval
    gates and must not be implemented inside a runner without owner consent.
    """
    if not approved:
        raise PermissionError("explicit owner approval is required to execute agent tasks")
    if not 1 <= max_parallel <= 10:
        raise ValueError("max_parallel must be between 1 and 10")
    if timeout_s <= 0 or timeout_s > 600:
        raise ValueError("timeout_s must be greater than 0 and at most 600")
    if not callable(runner):
        raise TypeError("runner must be callable")
    if not tasks or len(tasks) > 10:
        raise ValueError("a wave must contain between 1 and 10 tasks")

    normalized: list[AgentTask] = []
    for raw in tasks:
        task = raw if isinstance(raw, AgentTask) else AgentTask(**raw)
        if task.agent_id not in _ROLE_BY_ID:
            raise ValueError(f"unknown agent_id: {task.agent_id}")
        if not task.objective.strip():
            raise ValueError("task objective must not be empty")
        normalized.append(task)
    if len({item.task_id for item in normalized}) != len(normalized):
        raise ValueError("task_id values must be unique")

    semaphore = asyncio.Semaphore(max_parallel)

    async def run_one(task: AgentTask) -> dict[str, Any]:
        role = _ROLE_BY_ID[task.agent_id]
        started = time.perf_counter()
        try:
            async with semaphore:
                output = await asyncio.wait_for(runner(role, task), timeout=timeout_s)
            return asdict(AgentResult(
                task_id=task.task_id, agent_id=task.agent_id, status="completed",
                output=output, elapsed_ms=round((time.perf_counter() - started) * 1000),
            ))
        except TimeoutError:
            return asdict(AgentResult(
                task_id=task.task_id, agent_id=task.agent_id, status="failed",
                error="timeout", elapsed_ms=round((time.perf_counter() - started) * 1000),
            ))
        except Exception as exc:  # noqa: BLE001 - isolate arbitrary specialist runner failures
            return asdict(AgentResult(
                task_id=task.task_id, agent_id=task.agent_id, status="failed",
                error=type(exc).__name__,
                elapsed_ms=round((time.perf_counter() - started) * 1000),
            ))

    return await asyncio.gather(*(run_one(task) for task in normalized))
