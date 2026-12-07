"""Local SQLite persistence for the loopback construction-report app."""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def default_database_path() -> Path:
    """Return the user-local database path; callers may override it via env."""
    configured = os.getenv("MEHR_SITE_REPORT_DB", "").strip()
    if configured:
        return Path(configured).expanduser()
    return Path.home() / ".mehr-ai-studio" / "site-reports.sqlite3"


class SiteReportHistory:
    """Persist generated reports for one local desktop user (no tenant/auth claim)."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path) if path is not None else default_database_path()
        self.path.expanduser().parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute(
                """CREATE TABLE IF NOT EXISTS site_daily_reports (
                    report_id TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    report_date TEXT NOT NULL,
                    project_name TEXT NOT NULL,
                    site_location TEXT NOT NULL,
                    markdown TEXT NOT NULL,
                    payload TEXT NOT NULL
                )"""
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_site_daily_reports_created "
                "ON site_daily_reports(created_at DESC)"
            )

    def save(self, result: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(result, dict) or result.get("ok") is not True:
            raise ValueError("only successful generated reports can be saved")
        markdown = result.get("markdown")
        if not isinstance(markdown, str) or not markdown:
            raise ValueError("generated report markdown is required")
        report_id = secrets.token_urlsafe(12)
        created_at = datetime.now(UTC).isoformat()
        serialized = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        record = {
            "report_id": report_id,
            "created_at": created_at,
            "report_date": result["report_date"],
            "project_name": result["project_name"],
            "site_location": payload["site_location"].strip(),
            "markdown": markdown,
        }
        with self._connect() as db:
            db.execute(
                """INSERT INTO site_daily_reports(
                    report_id, created_at, report_date, project_name,
                    site_location, markdown, payload
                ) VALUES(?,?,?,?,?,?,?)""",
                (
                    record["report_id"], record["created_at"], record["report_date"],
                    record["project_name"], record["site_location"], markdown, serialized,
                ),
            )
        return {key: value for key, value in record.items() if key != "markdown"}

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be an integer between 1 and 100")
        with self._connect() as db:
            rows = db.execute(
                """SELECT report_id, created_at, report_date, project_name, site_location
                   FROM site_daily_reports ORDER BY created_at DESC, rowid DESC LIMIT ?""",
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, report_id: str) -> dict[str, Any] | None:
        if not isinstance(report_id, str) or not report_id or len(report_id) > 64:
            return None
        with self._connect() as db:
            row = db.execute(
                """SELECT report_id, created_at, report_date, project_name,
                          site_location, markdown, payload
                   FROM site_daily_reports WHERE report_id=?""",
                (report_id,),
            ).fetchone()
        if row is None:
            return None
        record = dict(row)
        record["payload"] = json.loads(record["payload"])
        return record
