# Local Execution Agent — review proposal

**Status: code proposal only. Not remotely connected and not production-ready.**

This optional local runner executes only four fixed development tasks: `selfcheck`, `ruff`, `pytest-dwg`, and `pytest-all`.

Security boundaries:
- Each invocation requires the exact interactive phrase `RUN <task>`.
- No arbitrary command strings or user-supplied arguments are accepted.
- Uses the current Python interpreter, fixed argument arrays, and `shell=False`.
- Validates the MEHR project root before execution.
- Uses a restricted environment-variable allowlist, bounded timeout (1–900 seconds), and bounded captured output.
- Does not elevate privileges, install a service, start a listener, open a firewall port, or create a tunnel.

**Important limitation:** this does not let ChatGPT remotely invoke PowerShell or run commands on the Windows machine. A remote relay would require a separately reviewed design with device authentication, signed short-lived jobs, replay protection, audit logs, and a local approval interface. That is intentionally not included here.

Run locally only after reviewing the code and installing the project in its virtual environment:

```powershell
mehr-ai-studio-local-agent --task pytest-dwg --root C:\MEHR-AI-STUDIO
```

The program will ask for the exact approval phrase before launching the selected task. Repository tests execute repository code; review the checkout before approving them.

Acceptance: implementation and tests are proposed; CI verification and owner security review remain pending.
