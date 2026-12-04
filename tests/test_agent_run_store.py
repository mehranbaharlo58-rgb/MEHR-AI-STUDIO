"""Tests for durable, tenant-scoped agent run checkpoints."""
import pytest

from mehr_ai_studio.agent_run_store import AgentRunStore


def test_agent_run_survives_store_recreation_and_is_tenant_scoped(tmp_path):
    path = tmp_path / "studio.sqlite3"
    first = AgentRunStore(path)
    created = first.create_run("Build an MVP", "baseline", tenant_id="tenant-a")
    created["status"] = "blocked"
    created["current_wave"] = 2
    created["completed_waves"] = 1
    created["checkpoint_context"] = "wave one evidence"
    created["waves"] = [{"wave_number": 1, "result": {"ok": True}}]
    first.save_run(created, tenant_id="tenant-a")

    reopened = AgentRunStore(path)
    saved = reopened.read_run(created["run_id"], tenant_id="tenant-a")
    assert saved["status"] == "blocked"
    assert saved["completed_waves"] == 1
    assert saved["checkpoint_context"] == "wave one evidence"
    assert reopened.read_run(created["run_id"], tenant_id="tenant-b") is None
    assert reopened.list_runs(tenant_id="tenant-a")[0]["run_id"] == created["run_id"]
    assert reopened.list_runs(tenant_id="tenant-b") == []


def test_agent_run_rejects_invalid_inputs_and_unknown_updates(tmp_path):
    store = AgentRunStore(tmp_path / "studio.sqlite3")
    with pytest.raises(ValueError):
        store.create_run(" ", "")
    with pytest.raises(ValueError):
        store.create_run("valid goal", "x" * 8001)
    with pytest.raises(ValueError):
        store.list_runs(limit=0)
    with pytest.raises(KeyError, match="agent_run_not_found"):
        store.save_run({"run_id": "missing", "status": "blocked"})


def test_agent_run_rejects_non_json_and_oversized_payloads(tmp_path):
    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Build an MVP")
    run["status"] = "blocked"
    run["unsupported"] = object()
    with pytest.raises(ValueError, match="JSON-serializable"):
        store.save_run(run)

    run["unsupported"] = "x" * 2_000_001
    with pytest.raises(ValueError, match="2 MB"):
        store.save_run(run)


def test_stale_running_run_can_be_reclaimed_only_after_lease_expiry(tmp_path):
    import json
    from datetime import UTC, datetime, timedelta

    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Recover after process restart")
    old_time = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    run["updated_at"] = old_time
    payload = json.dumps(run, ensure_ascii=False, sort_keys=True)
    with store._connect() as db:
        db.execute(
            "UPDATE agent_runs SET updated_at=?,payload=? WHERE tenant_id=? AND run_id=?",
            (old_time, payload, "default", run["run_id"]),
        )

    reclaimed = store.claim_stale_run(run["run_id"], stale_after_seconds=1800)
    assert reclaimed is not None
    assert reclaimed["status"] == "running"
    assert reclaimed["error"] == "recovered_stale_execution"
    assert store.claim_stale_run(run["run_id"], stale_after_seconds=1800) is None


def test_stale_recovery_uses_database_lease_timestamp(tmp_path):
    import json
    from datetime import UTC, datetime, timedelta

    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Use database lease timestamp")
    old_time = (datetime.now(UTC) - timedelta(minutes=31)).isoformat()
    run["updated_at"] = "not-a-timestamp"
    payload = json.dumps(run, ensure_ascii=False, sort_keys=True)
    with store._connect() as db:
        db.execute(
            "UPDATE agent_runs SET updated_at=?,payload=? WHERE tenant_id=? AND run_id=?",
            (old_time, payload, "default", run["run_id"]),
        )

    reclaimed = store.claim_stale_run(run["run_id"], stale_after_seconds=1800)
    assert reclaimed is not None
    assert reclaimed["error"] == "recovered_stale_execution"


def test_recent_running_run_is_not_reclaimed(tmp_path):
    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Do not steal a live run")
    assert store.claim_stale_run(run["run_id"], stale_after_seconds=1800) is None


def test_blocked_run_can_be_claimed_only_once(tmp_path):
    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Resume safely")
    run["status"] = "blocked"
    store.save_run(run)

    claimed = store.claim_blocked_run(run["run_id"])
    assert claimed is not None
    assert claimed["status"] == "running"
    assert store.claim_blocked_run(run["run_id"]) is None
    assert store.read_run(run["run_id"])["status"] == "running"


def test_touch_run_renews_running_lease_and_persists_timestamp(tmp_path):
    import time
    from datetime import UTC, datetime

    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Keep active execution alive")
    with store._connect() as db:
        db.execute(
            "UPDATE agent_runs SET updated_at=? WHERE tenant_id=? AND run_id=?",
            ("2020-01-01T00:00:00+00:00", "default", run["run_id"]),
        )
    assert store.touch_run(run["run_id"]) is True
    saved = store.read_run(run["run_id"])
    renewed = datetime.fromisoformat(saved["updated_at"])
    assert renewed > datetime(2020, 1, 1, tzinfo=UTC)
    with store._connect() as db:
        row = db.execute(
            "SELECT updated_at FROM agent_runs WHERE tenant_id=? AND run_id=?",
            ("default", run["run_id"]),
        ).fetchone()
    assert row["updated_at"] == saved["updated_at"]


def test_touch_run_does_not_renew_blocked_or_missing_run(tmp_path):
    store = AgentRunStore(tmp_path / "studio.sqlite3")
    run = store.create_run("Only running runs have leases")
    run["status"] = "blocked"
    store.save_run(run)
    assert store.touch_run(run["run_id"]) is False
    assert store.touch_run("missing-run") is False
