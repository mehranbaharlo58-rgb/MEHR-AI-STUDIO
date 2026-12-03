"""Persistent tenant-scoped fixed-window request quotas."""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from .store import validate_tenant_id


class SQLiteTenantRateLimiter:
    """Atomic per-tenant limits shared by processes using the same SQLite volume."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._clock = clock
        with closing(sqlite3.connect(self.database_path)) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS tenant_rate_limits (
                    tenant_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    window_seconds INTEGER NOT NULL,
                    window_start INTEGER NOT NULL,
                    request_count INTEGER NOT NULL CHECK(request_count >= 0),
                    PRIMARY KEY (tenant_id, action, window_seconds, window_start)
                )
                """
            )

    def consume(
        self,
        tenant_id: str,
        action: str,
        limits: Sequence[tuple[int, int]],
    ) -> tuple[bool, int]:
        tenant_id = validate_tenant_id(tenant_id)
        if not isinstance(action, str) or not action or len(action) > 64:
            raise ValueError("rate-limit action must be a non-empty string of at most 64 chars")
        if not limits:
            raise ValueError("at least one rate limit is required")
        normalized: list[tuple[int, int, int]] = []
        now = int(self._clock())
        for window_seconds, max_requests in limits:
            if (
                isinstance(window_seconds, bool) or not isinstance(window_seconds, int)
                or window_seconds < 1
                or isinstance(max_requests, bool) or not isinstance(max_requests, int)
                or max_requests < 1
            ):
                raise ValueError("rate limits require positive integer windows and quotas")
            window_start = now - now % window_seconds
            normalized.append((window_seconds, max_requests, window_start))

        db = sqlite3.connect(self.database_path, timeout=15, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            max_window = max(item[0] for item in normalized)
            db.execute(
                "DELETE FROM tenant_rate_limits WHERE window_start < ?",
                (now - max_window * 2,),
            )
            for window_seconds, max_requests, window_start in normalized:
                row = db.execute(
                    """
                    SELECT request_count FROM tenant_rate_limits
                    WHERE tenant_id=? AND action=? AND window_seconds=? AND window_start=?
                    """,
                    (tenant_id, action, window_seconds, window_start),
                ).fetchone()
                if row is not None and row[0] >= max_requests:
                    db.rollback()
                    return False, max(1, window_start + window_seconds - now)
            for window_seconds, _, window_start in normalized:
                db.execute(
                    """
                    INSERT INTO tenant_rate_limits
                        (tenant_id, action, window_seconds, window_start, request_count)
                    VALUES (?, ?, ?, ?, 1)
                    ON CONFLICT(tenant_id, action, window_seconds, window_start)
                    DO UPDATE SET request_count=request_count+1
                    """,
                    (tenant_id, action, window_seconds, window_start),
                )
            db.commit()
            return True, 0
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
