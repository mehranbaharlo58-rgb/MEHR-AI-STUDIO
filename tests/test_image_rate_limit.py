"""Tests for persistent tenant-scoped rate limits."""
import sqlite3
from concurrent.futures import ThreadPoolExecutor

from mehr_ai_studio.image_rate_limit import SQLiteTenantRateLimiter


def test_fixed_window_limit_and_retry_after(tmp_path):
    now = [120]
    limiter = SQLiteTenantRateLimiter(
        tmp_path / "limits.sqlite", clock=lambda: now[0]
    )
    limits = ((60, 1), (86400, 2))

    assert limiter.consume("tenant-a", "image.generate", limits) == (True, 0)
    assert limiter.consume("tenant-a", "image.generate", limits) == (False, 60)

    now[0] = 180
    assert limiter.consume("tenant-a", "image.generate", limits) == (True, 0)
    now[0] = 240
    assert limiter.consume("tenant-a", "image.generate", limits) == (False, 86160)


def test_rate_limits_are_isolated_by_tenant_and_action(tmp_path):
    limiter = SQLiteTenantRateLimiter(tmp_path / "limits.sqlite", clock=lambda: 120)
    assert limiter.consume("tenant-a", "image.read", ((60, 1),)) == (True, 0)
    assert limiter.consume("tenant-a", "image.read", ((60, 1),)) == (False, 60)
    assert limiter.consume("tenant-b", "image.read", ((60, 1),)) == (True, 0)
    assert limiter.consume("tenant-a", "image.generate", ((60, 1),)) == (True, 0)


def test_rate_limit_checks_all_windows_atomically(tmp_path):
    now = [120]
    limiter = SQLiteTenantRateLimiter(
        tmp_path / "limits.sqlite", clock=lambda: now[0]
    )
    limits = ((60, 1), (86400, 1))
    assert limiter.consume("tenant-a", "image.generate", limits) == (True, 0)
    now[0] = 180
    assert limiter.consume("tenant-a", "image.generate", limits) == (False, 86220)
    # The rejected request did not consume the new minute window.
    with sqlite3.connect(tmp_path / "limits.sqlite") as db:
        row = db.execute(
            "SELECT request_count FROM tenant_rate_limits "
            "WHERE tenant_id='tenant-a' AND action='image.generate' "
            "AND window_seconds=60 AND window_start=180"
        ).fetchone()
    assert row is None


def test_concurrent_requests_cannot_exceed_a_single_request_quota(tmp_path):
    limiter_a = SQLiteTenantRateLimiter(tmp_path / "limits.sqlite", clock=lambda: 120)
    limiter_b = SQLiteTenantRateLimiter(tmp_path / "limits.sqlite", clock=lambda: 120)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda limiter: limiter.consume("tenant-a", "image.generate", ((60, 1),)),
            (limiter_a, limiter_b),
        ))

    assert sorted(allowed for allowed, _ in results) == [False, True]
