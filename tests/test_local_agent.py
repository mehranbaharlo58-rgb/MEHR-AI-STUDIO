from __future__ import annotations

import subprocess
import sys

import pytest

from mehr_ai_studio import local_agent


def project(tmp_path):
    root = tmp_path / "project"
    (root / "src" / "mehr_ai_studio").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname='test'\n", encoding="utf-8")
    return root


def test_exact_approval_required_before_process(monkeypatch, tmp_path):
    root = project(tmp_path)
    calls = []
    monkeypatch.setattr(local_agent.subprocess, "run", lambda *a, **k: calls.append(a))
    with pytest.raises(local_agent.LocalAgentError, match="Approval required"):
        local_agent.run_task("ruff", root, "yes")
    assert calls == []


def test_arbitrary_command_rejected(tmp_path):
    with pytest.raises(local_agent.LocalAgentError, match="not allowlisted"):
        local_agent.run_task("powershell -Command whoami", project(tmp_path),
                             "RUN powershell -Command whoami")


def test_fixed_argv_shell_false_and_scoped_env(monkeypatch, tmp_path):
    root = project(tmp_path)
    calls = []
    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        return subprocess.CompletedProcess(command, 0, "ok", "")
    monkeypatch.setattr(local_agent.subprocess, "run", fake_run)
    result = local_agent.run_task("pytest-dwg", root, "RUN pytest-dwg")
    command, kwargs = calls[0]
    assert command == [sys.executable, "-m", "pytest", "-q",
                       "tests/test_dwg_intake.py", "tests/test_dwg_json_audit.py",
                       "tests/test_dwg_cross_parser.py"]
    assert kwargs["shell"] is False and kwargs["cwd"] == root
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert "AI_API_KEY" not in kwargs["env"]
    assert result["ok"] is True


def test_timeout_bounds(tmp_path):
    with pytest.raises(local_agent.LocalAgentError, match="Timeout"):
        local_agent.run_task("ruff", project(tmp_path), "RUN ruff", 0)


def test_output_is_bounded(monkeypatch, tmp_path):
    def fake_run(command, **kwargs):
        return subprocess.CompletedProcess(command, 1, "x" * (local_agent.MAX_OUTPUT + 1), "")
    monkeypatch.setattr(local_agent.subprocess, "run", fake_run)
    result = local_agent.run_task("ruff", project(tmp_path), "RUN ruff")
    assert result["status"] == "failed"
    assert len(result["stdout"]) == local_agent.MAX_OUTPUT
