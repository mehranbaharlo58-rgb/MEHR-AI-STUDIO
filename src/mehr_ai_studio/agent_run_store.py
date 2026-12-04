"""SQLite persistence for resumable local specialist-team runs."""
from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_DEFAULT_TENANT_ID = "default"
_ALLOWED_STATUSES = {"running", "blocked", "completed"}


class AgentRunStore:
    """Persist bounded orchestration checkpoints in the application's SQLite DB.

    Tenant IDs must come from trusted server-side identity. The default tenant
    preserves the existing single-user/local deployment behavior.
    """

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS agent_runs (
                    tenant_id TEXT NOT NULL,
                    run_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    payload TEXT NOT NULL,
                    PRIMARY KEY (tenant_id, run_id)
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_agent_runs_tenant_updated "
                "ON agent_runs(tenant_id, updated_at DESC)"
            )

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _tenant(tenant_id: str) -> str:
        if not isinstance(tenant_id, str):
            raise TypeError("tenant_id must be a string")
        value = tenant_id.strip()
        if not value or len(value) > 128:
            raise ValueError("invalid tenant_id")
        return value

    def create_run(
        self,
        goal: str,
        context: str = "",
        tenant_id: str = _DEFAULT_TENANT_ID,
    ) -> dict[str, Any]:
        tenant = self._tenant(tenant_id)
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 4000:
            raise ValueError("goal must contain 1 to 4000 characters")
        if not isinstance(context, str) or len(context) > 8000:
            raise ValueError("context must contain at most 8000 characters")
        now = datetime.now(UTC).isoformat()
        run = {
            "run_id": uuid.uuid4().hex,
            "tenant_id": tenant,
            "goal": goal.strip(),
            "original_context": context,
            "checkpoint_context": context,
            "status": "running",
            "current_wave": 1,
            "completed_waves": 0,
            "waves": [],
            "error": None,
            "created_at": now,
            "updated_at": now,
        }
        serialized = json.dumps(run, ensure_ascii=False, sort_keys=True)
        with self._connect() as db:
            db.execute(
                """INSERT INTO agent_runs(
                       tenant_id,run_id,status,created_at,updated_at,payload
                   ) VALUES(?,?,?,?,?,?)""",
                (tenant, run["run_id"], run["status"], now, now, serialized),
            )
        return run

    def save_run(
        self,
        run: dict[str, Any],
        tenant_id: str = _DEFAULT_TENANT_ID,
    ) -> dict[str, Any]:
        tenant = self._tenant(tenant_id)
        if not isinstance(run, dict):
            raise TypeError("run must be a dictionary")
        run_id = run.get("run_id")
        status = run.get("status")
        if not isinstance(run_id, str) or not run_id.strip() or len(run_id) > 128:
            raise ValueError("invalid run_id")
        if status not in _ALLOWED_STATUSES:
            raise ValueError("invalid agent run status")
        payload = {**run, "tenant_id": tenant}
        payload["updated_at"] = datetime.now(UTC).isoformat()
        try:
            serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("run payload must be JSON-serializable") from exc
        if len(serialized) > 2_000_000:
            raise ValueError("agent run payload exceeds 2 MB")
        with self._connect() as db:
            cursor = db.execute(
                """UPDATE agent_runs SET status=?,updated_at=?,payload=?
                   WHERE tenant_id=? AND run_id=?""",
                (status, payload["updated_at"], serialized, tenant, run_id),
            )
            if cursor.rowcount != 1:
                raise KeyError("agent_run_not_found")
        return payload

    def touch_run(
        self,
        run_id: str,
        tenant_id: str = _DEFAULT_TENANT_ID,
    ) -> bool:
        """Renew a running execution lease without changing its checkpoint."""
        tenant = self._tenant(tenant_id)
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id is required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT payload FROM agent_runs
                   WHERE tenant_id=? AND run_id=? AND status='running'""",
                (tenant, run_id.strip()),
            ).fetchone()
            if row is None:
                return False
            run = json.loads(row["payload"])
            now = datetime.now(UTC).isoformat()
            run["updated_at"] = now
            serialized = json.dumps(run, ensure_ascii=False, sort_keys=True)
            cursor = db.execute(
                """UPDATE agent_runs SET updated_at=?,payload=?
                   WHERE tenant_id=? AND run_id=? AND status='running'""",
                (now, serialized, tenant, run_id.strip()),
            )
            return cursor.rowcount == 1

    def claim_blocked_run(
        self,
        run_id: str,
        tenant_id: str = _DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        """Atomically claim a blocked run so two callers cannot resume it twice."""
        tenant = self._tenant(tenant_id)
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id is required")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT payload FROM agent_runs WHERE tenant_id=? AND run_id=?",
                (tenant, run_id.strip()),
            ).fetchone()
            if row is None:
                return None
            run = json.loads(row["payload"])
            if run.get("status") != "blocked":
                return None
            now = datetime.now(UTC).isoformat()
            run["status"] = "running"
            run["error"] = None
            run["updated_at"] = now
            serialized = json.dumps(run, ensure_ascii=False, sort_keys=True)
            db.execute(
                """UPDATE agent_runs SET status='running',updated_at=?,payload=?
                   WHERE tenant_id=? AND run_id=? AND status='blocked'""",
                (now, serialized, tenant, run_id.strip()),
            )
            return run

    def claim_stale_run(
        self,
        run_id: str,
        tenant_id: str = _DEFAULT_TENANT_ID,
        stale_after_seconds: int = 1800,
    ) -> dict[str, Any] | None:
        """Atomically reclaim a run left running beyond the stale lease window."""
        tenant = self._tenant(tenant_id)
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id is required")
        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, int)
            or not 60 <= stale_after_seconds <= 86400
        ):
            raise ValueError("stale_after_seconds must be between 60 and 86400")
        with self._connect() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                """SELECT payload,updated_at FROM agent_runs
                   WHERE tenant_id=? AND run_id=? AND status='running'""",
                (tenant, run_id.strip()),
            ).fetchone()
            if row is None:
                return None
            run = json.loads(row["payload"])
            try:
                updated = datetime.fromisoformat(row["updated_at"])
                age_seconds = (datetime.now(UTC) - updated).total_seconds()
            except (KeyError, TypeError, ValueError):
                return None
            if age_seconds < stale_after_seconds:
                return None
            now = datetime.now(UTC).isoformat()
            run["status"] = "running"
            run["error"] = "recovered_stale_execution"
            run["updated_at"] = now
            serialized = json.dumps(run, ensure_ascii=False, sort_keys=True)
            cursor = db.execute(
                """UPDATE agent_runs SET status='running',updated_at=?,payload=?
                   WHERE tenant_id=? AND run_id=? AND status='running' AND updated_at=?""",
                (now, serialized, tenant, run_id.strip(), row["updated_at"]),
            )
            if cursor.rowcount != 1:
                return None
            return run

    def read_run(
        self,
        run_id: str,
        tenant_id: str = _DEFAULT_TENANT_ID,
    ) -> dict[str, Any] | None:
        tenant = self._tenant(tenant_id)
        if not isinstance(run_id, str) or not run_id.strip():
            raise ValueError("run_id is required")
        with self._connect() as db:
            row = db.execute(
                "SELECT payload FROM agent_runs WHERE tenant_id=? AND run_id=?",
                (tenant, run_id.strip()),
            ).fetchone()
        return json.loads(row["payload"]) if row is not None else None

    def list_runs(
        self,
        tenant_id: str = _DEFAULT_TENANT_ID,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        tenant = self._tenant(tenant_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        with self._connect() as db:
            rows = db.execute(
                """SELECT payload FROM agent_runs WHERE tenant_id=?
                   ORDER BY updated_at DESC, run_id LIMIT ?""",
                (tenant, limit),
            ).fetchall()
        return [json.loads(row["payload"]) for row in rows]
