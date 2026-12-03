from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta

import pytest

from mehr_ai_studio.spend_control import (
    SpendBudgetLimits,
    SpendControlError,
    SQLiteSpendBudget,
    TrustedImageCostQuote,
)


def limits(**overrides):
    values = {
        "max_request_usd_micros": 100,
        "tenant_daily_usd_micros": 300,
        "tenant_monthly_usd_micros": 500,
        "global_daily_usd_micros": 500,
        "global_monthly_usd_micros": 1000,
    }
    values.update(overrides)
    return SpendBudgetLimits(**values)


def quote(amount=100, *, provider="provider-a", model="model-a", quote_id="q-1", expires=None):
    return TrustedImageCostQuote(
        quote_id=quote_id,
        provider_id=provider,
        model_id=model,
        pricing_version="2026-12-01",
        max_cost_usd_micros=amount,
        expires_at=expires or datetime.now(UTC) + timedelta(minutes=5),
        source="owner-approved-provider-price-table",
    )


def budget(tmp_path, configured=None):
    return SQLiteSpendBudget(tmp_path / "spend.sqlite", configured or limits())


def test_reservation_is_idempotent_and_bound_to_quote(tmp_path):
    guard = budget(tmp_path)
    first = guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(),
    )
    second = guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(),
    )
    assert first["reserved_usd_micros"] == 100
    assert second["quote_id"] == first["quote_id"]
    with pytest.raises(SpendControlError, match="idempotency_conflict"):
        guard.reserve(
            tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
            model_id="model-a", quote=quote(90, quote_id="q-changed"),
        )


def test_rejects_missing_expired_mismatched_and_over_request_quotes(tmp_path):
    guard = budget(tmp_path)
    with pytest.raises(SpendControlError, match="trusted_server_cost_quote_required"):
        guard.reserve(
            tenant_id="tenant-a", job_id="missing", provider_id="provider-a",
            model_id="model-a", quote=None,
        )
    with pytest.raises(SpendControlError, match="invalid_or_expired"):
        guard.reserve(
            tenant_id="tenant-a", job_id="expired", provider_id="provider-a",
            model_id="model-a", quote=quote(expires=datetime.now(UTC) - timedelta(seconds=1)),
        )
    with pytest.raises(SpendControlError, match="invalid_or_expired"):
        guard.reserve(
            tenant_id="tenant-a", job_id="wrong-model", provider_id="provider-a",
            model_id="other-model", quote=quote(),
        )
    with pytest.raises(SpendControlError, match="per_request_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-a", job_id="too-expensive", provider_id="provider-a",
            model_id="model-a", quote=quote(101),
        )


def test_tenant_daily_limit_blocks_before_reservation(tmp_path):
    guard = budget(tmp_path, limits(tenant_daily_usd_micros=150))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    with pytest.raises(SpendControlError, match="tenant_daily_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-a", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(60, quote_id="q-2"),
        )


def test_global_daily_limit_is_shared_across_tenants(tmp_path):
    guard = budget(tmp_path, limits(global_daily_usd_micros=150))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    with pytest.raises(SpendControlError, match="global_daily_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-b", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(60, quote_id="q-2"),
        )


def test_unknown_reservation_stays_counted_and_release_requires_known_pre_provider_failure(tmp_path):
    guard = budget(tmp_path, limits(tenant_daily_usd_micros=150))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    guard.mark_unknown("tenant-a", "job-1")
    assert guard.get("tenant-a", "job-1")["state"] == "unknown"
    with pytest.raises(SpendControlError, match="tenant_daily_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-a", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(60, quote_id="q-2"),
        )
    guard.release_confirmed_pre_provider_failure(
        "tenant-a", "job-1",
        evidence_reference="provider-status:no-request-created",
        actor_id="operator:finance-01",
    )
    assert guard.get("tenant-a", "job-1")["state"] == "released"
    guard.reserve(
        tenant_id="tenant-a", job_id="job-3", provider_id="provider-a",
        model_id="model-a", quote=quote(100, quote_id="q-3"),
    )


def test_settlement_records_actual_cost_and_is_idempotent(tmp_path):
    guard = budget(tmp_path)
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    settled = guard.settle(
        "tenant-a", "job-1", 72,
        evidence_reference="invoice-line:INV-2026-001:row-7",
        actor_id="owner:mehran",
    )
    assert settled["state"] == "settled"
    assert settled["actual_usd_micros"] == 72
    assert guard.settle(
        "tenant-a", "job-1", 72,
        evidence_reference="invoice-line:INV-2026-001:row-7",
        actor_id="owner:mehran",
    )["actual_usd_micros"] == 72
    with pytest.raises(SpendControlError, match="settlement_idempotency_conflict"):
        guard.settle(
            "tenant-a", "job-1", 71,
            evidence_reference="invoice-line:INV-2026-001:row-8",
            actor_id="owner:mehran",
        )


def test_tenant_monthly_limit_blocks_reservation(tmp_path):
    guard = budget(tmp_path, limits(
        tenant_daily_usd_micros=500,
        tenant_monthly_usd_micros=150,
    ))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    with pytest.raises(SpendControlError, match="tenant_monthly_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-a", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(60, quote_id="q-2"),
        )


def test_global_monthly_limit_blocks_across_tenants(tmp_path):
    guard = budget(tmp_path, limits(
        tenant_daily_usd_micros=500,
        tenant_monthly_usd_micros=500,
        global_daily_usd_micros=500,
        global_monthly_usd_micros=150,
    ))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    with pytest.raises(SpendControlError, match="global_monthly_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-b", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(60, quote_id="q-2"),
        )


def test_settlement_over_quote_is_recorded_and_blocks_future_spend(tmp_path):
    guard = budget(tmp_path, limits(
        tenant_daily_usd_micros=500,
        tenant_monthly_usd_micros=500,
        global_daily_usd_micros=150,
        global_monthly_usd_micros=500,
    ))
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    guard.settle(
        "tenant-a", "job-1", 150,
        evidence_reference="invoice-line:INV-2026-001:row-9",
        actor_id="owner:mehran",
    )
    with pytest.raises(SpendControlError, match="global_daily_usd_limit_exceeded"):
        guard.reserve(
            tenant_id="tenant-b", job_id="job-2", provider_id="provider-a",
            model_id="model-a", quote=quote(1, quote_id="q-2"),
        )



def test_settlement_requires_auditable_evidence_and_actor(tmp_path):
    guard = budget(tmp_path)
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(100),
    )
    with pytest.raises(SpendControlError, match="settlement_evidence_and_actor_required"):
        guard.settle("tenant-a", "job-1", 80, evidence_reference="", actor_id="")
    settled = guard.settle(
        "tenant-a", "job-1", 80,
        evidence_reference="provider-invoice:2026-12:line-42",
        actor_id="operator:finance-01",
    )
    assert settled["state"] == "settled"
    with guard._connect() as db:
        event = db.execute(
            "SELECT evidence_reference,actor_id FROM image_spend_ledger "
            "WHERE tenant_id=? AND job_id=? AND event_type='settle'",
            ("tenant-a", "job-1"),
        ).fetchone()
    assert event["evidence_reference"] == "provider-invoice:2026-12:line-42"
    assert event["actor_id"] == "operator:finance-01"


def test_existing_ledger_schema_is_migrated_for_settlement_audit(tmp_path):
    import sqlite3

    path = tmp_path / "legacy.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("""
            CREATE TABLE image_spend_ledger(
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tenant_id TEXT NOT NULL, job_id TEXT NOT NULL,
                event_type TEXT NOT NULL, amount_usd_micros INTEGER NOT NULL,
                quote_id TEXT NOT NULL, created_at TEXT NOT NULL,
                UNIQUE(tenant_id,job_id,event_type)
            )
        """)
    guard = SQLiteSpendBudget(path, limits())
    with guard._connect() as db:
        columns = {row["name"] for row in db.execute("PRAGMA table_info(image_spend_ledger)")}
    assert {"evidence_reference", "actor_id"}.issubset(columns)



def test_reconciliation_queue_lists_only_reserved_and_unknown(tmp_path):
    guard = budget(tmp_path)
    for job_id in ("reserved", "unknown", "settled", "released"):
        guard.reserve(
            tenant_id="tenant-a", job_id=job_id, provider_id="provider-a",
            model_id="model-a", quote=quote(10, quote_id=f"quote-{job_id}"),
        )
    guard.mark_unknown("tenant-a", "unknown")
    guard.settle(
        "tenant-a", "settled", 7,
        evidence_reference="invoice:line-1", actor_id="operator:1",
    )
    guard.release_confirmed_pre_provider_failure(
        "tenant-a", "released",
        evidence_reference="confirmed-no-request", actor_id="system:test",
    )
    items = guard.list_reconciliation()
    assert {item["job_id"] for item in items} == {"reserved", "unknown"}


def test_release_writes_evidence_and_actor_to_ledger(tmp_path):
    guard = budget(tmp_path)
    guard.reserve(
        tenant_id="tenant-a", job_id="job-1", provider_id="provider-a",
        model_id="model-a", quote=quote(10),
    )
    guard.release_confirmed_pre_provider_failure(
        "tenant-a", "job-1",
        evidence_reference="confirmed-pre-provider-failure:adapter_missing",
        actor_id="system:image-pipeline",
    )
    with guard._connect() as db:
        event = db.execute(
            "SELECT evidence_reference,actor_id FROM image_spend_ledger "
            "WHERE tenant_id=? AND job_id=? AND event_type='release'",
            ("tenant-a", "job-1"),
        ).fetchone()
    assert event["evidence_reference"] == "confirmed-pre-provider-failure:adapter_missing"
    assert event["actor_id"] == "system:image-pipeline"


def test_concurrent_reservations_cannot_exceed_global_daily_limit(tmp_path):
    guard = budget(tmp_path, limits(
        tenant_daily_usd_micros=1000,
        tenant_monthly_usd_micros=1000,
        global_daily_usd_micros=500,
        global_monthly_usd_micros=1000,
    ))

    def attempt(index):
        try:
            guard.reserve(
                tenant_id=f"tenant-{index}", job_id=f"job-{index}",
                provider_id="provider-a", model_id="model-a",
                quote=quote(100, quote_id=f"q-{index}"),
            )
            return "reserved"
        except SpendControlError as exc:
            return str(exc)

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(attempt, range(10)))
    assert results.count("reserved") == 5
    with guard._connect() as db:
        total = db.execute(
            "SELECT SUM(reserved_usd_micros) FROM image_spend_reservations "
            "WHERE state IN ('reserved','unknown','settled')"
        ).fetchone()[0]
    assert total == 500
