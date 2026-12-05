"""Approval-gated local task runner. No remote listener or arbitrary shell."""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

TASKS = {
    "selfcheck": ("-m", "mehr_ai_studio.selfcheck"),
    "ruff": ("-m", "ruff", "check", "src", "tests"),
    "pytest-dwg": ("-m", "pytest", "-q", "tests/test_dwg_intake.py",
                   "tests/test_dwg_json_audit.py", "tests/test_dwg_cross_parser.py"),
    "pytest-all": ("-m", "pytest", "-q"),
}
MAX_OUTPUT = 20000


class LocalAgentError(ValueError):
    pass


def find_root(start: str | Path | None = None) -> Path:
    path = Path(start or Path.cwd()).expanduser().resolve()
    if path.is_file():
        path = path.parent
    for parent in (path, *path.parents):
        if (parent / "pyproject.toml").is_file() and (parent / "src" / "mehr_ai_studio").is_dir():
            return parent
    raise LocalAgentError("MEHR project root not found")


def run_task(task: str, root: str | Path, approval: str, timeout: int = 300) -> dict:
    if task not in TASKS:
        raise LocalAgentError("Task is not allowlisted")
    if approval != f"RUN {task}":
        raise LocalAgentError(f"Approval required: RUN {task}")
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 900:
        raise LocalAgentError("Timeout must be an integer from 1 to 900 seconds")
    project = find_root(root)
    allowed_env = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR",
                   "USERPROFILE", "HOME", "VIRTUAL_ENV", "MEHR_DWGREAD_BIN"}
    env = {k: v for k, v in os.environ.items() if k in allowed_env}
    try:
        result = subprocess.run(
            [sys.executable, *TASKS[task]], cwd=project, env=env,
            stdin=subprocess.DEVNULL, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, shell=False,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"ok": False, "status": "timeout", "task": task, "timeout": timeout}
    except OSError as exc:
        return {"ok": False, "status": "launch_error", "task": task,
                "error_type": type(exc).__name__}
    return {"ok": result.returncode == 0,
            "status": "completed" if result.returncode == 0 else "failed",
            "task": task, "returncode": result.returncode,
            "stdout": result.stdout[-MAX_OUTPUT:], "stderr": result.stderr[-MAX_OUTPUT:]}


def main() -> None:
    parser = argparse.ArgumentParser(description="Run an allowlisted MEHR development task")
    parser.add_argument("--task", choices=sorted(TASKS), required=True)
    parser.add_argument("--root", default=".")
    args = parser.parse_args()
    root = find_root(args.root)
    print(f"Project: {root}\nTask: {args.task}\nNo arbitrary shell command is accepted.")
    approval = input(f"Type exactly 'RUN {args.task}' to approve: ")
    result = run_task(args.task, root, approval)
    print(f"Status: {result['status']}")
    if result.get("stdout"):
        print(result["stdout"])
    if result.get("stderr"):
        print(result["stderr"], file=sys.stderr)
    raise SystemExit(0 if result["ok"] else 1)


if __name__ == "__main__":
    main()
