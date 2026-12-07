"""Atomic USD spend reservations for image-generation requests.

All money is stored as integer USD micros (1 USD = 1_000_000 micros).
Quotes must be supplied by a server-owned quote provider. This module does
not fetch prices or treat client-supplied estimates as authoritative.
"""
from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Protocol


class ImageCostQuoteProvider(Protocol):
    """Server-side source of versioned, upper-bound image cost quotes."""

    def quote_for(self, *, provider_id: str, model_id: str) -> TrustedImageCostQuote: ...


class EnvironmentImageCostQuoteProvider:
    """Owner-configured fixed upper-bound quote for one exact provider model.

    This is not a live provider price API. Owners must verify the configured
    maximum against the provider's current pricing and update the version.
    """

    def __init__(
        self, *, provider_id: str, model_id: str, pricing_version: str,
        source: str, max_cost_usd_micros: int, ttl_seconds: int = 120,
    ) -> None:
        if not all(isinstance(item, str) and item.strip() for item in (
            provider_id, model_id, pricing_version, source
        )):
            raise ValueError("provider, model, pricing version, and source are required")
        if isinstance(max_cost_usd_micros, bool) or not isinstance(max_cost_usd_micros, int) or max_cost_usd_micros <= 0:
            raise ValueError("max_cost_usd_micros must be a positive integer")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not 1 <= ttl_seconds <= 900:
            raise ValueError("quote TTL must be between 1 and 900 seconds")
        self.provider_id = provider_id.strip()
        self.model_id = model_id.strip()
        self.pricing_version = pricing_version.strip()
        self.source = source.strip()
        self.max_cost_usd_micros = max_cost_usd_micros
        self.ttl_seconds = ttl_seconds

    def quote_for(self, *, provider_id: str, model_id: str) -> TrustedImageCostQuote:
        if provider_id != self.provider_id or model_id != self.model_id:
            raise SpendControlError("no_trusted_price_for_provider_model")
        now = datetime.now(UTC)
        return TrustedImageCostQuote(
            quote_id=f"{self.pricing_version}:{self.provider_id}:{self.model_id}:{now.timestamp():.6f}",
            provider_id=self.provider_id,
            model_id=self.model_id,
            pricing_version=self.pricing_version,
            max_cost_usd_micros=self.max_cost_usd_micros,
            expires_at=now + timedelta(seconds=self.ttl_seconds),
            source=self.source,
        )


class SpendControlError(RuntimeError):
    """Raised when a trusted quote or monetary budget check fails."""


@dataclass(frozen=True)
class TrustedImageCostQuote:
    """Server-owned upper-bound quote for one provider model and request."""

    quote_id: str
    provider_id: str
    model_id: str
    pricing_version: str
    max_cost_usd_micros: int
    expires_at: datetime
    source: str
    currency: str = "USD"


@dataclass(frozen=True)
class SpendBudgetLimits:
    """Hard USD ceilings; all amounts are integer USD micros."""

    max_request_usd_micros: int
    tenant_daily_usd_micros: int
    tenant_monthly_usd_micros: int
    global_daily_usd_micros: int
    global_monthly_usd_micros: int

    def __post_init__(self) -> None:
        for name, value in vars(self).items():
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError(f"{name} must be a positive integer USD-micros amount")


class SQLiteSpendBudget:
    """SQLite spend guard with atomic per-tenant and global budget reservations.

    Use the same SQLite database file as the job store. The public methods open
    their own connection; *_on methods participate in the caller's transaction.
    A reservation remains counted until explicitly settled or released after a
    confirmed pre-provider failure. Unknown outcomes are never released.
    """

    def __init__(self, database_path: str | Path, limits: SpendBudgetLimits) -> None:
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.limits = limits
        with closing(self._connect()) as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS image_spend_reservations (
                    tenant_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    quote_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    model_id TEXT NOT NULL,
                    pricing_version TEXT NOT NULL,
                    reserved_usd_micros INTEGER NOT NULL CHECK(reserved_usd_micros > 0),
                    actual_usd_micros INTEGER,
                    state TEXT NOT NULL CHECK(state IN ('reserved','unknown','settled','released')),
                    utc_day TEXT NOT NULL,
                    utc_month TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(tenant_id, job_id)
                );
                CREATE INDEX IF NOT EXISTS idx_image_spend_period
                    ON image_spend_reservations(state, utc_day, utc_month);
                CREATE TABLE IF NOT EXISTS image_spend_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    amount_usd_micros INTEGER NOT NULL CHECK(amount_usd_micros >= 0),
                    quote_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    evidence_reference TEXT,
                    actor_id TEXT,
                    UNIQUE(tenant_id, job_id, event_type)
                );
                """
            )
            ledger_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(image_spend_ledger)")
            }
            if "evidence_reference" not in ledger_columns:
                db.execute("ALTER TABLE image_spend_ledger ADD COLUMN evidence_reference TEXT")
            if "actor_id" not in ledger_columns:
                db.execute("ALTER TABLE image_spend_ledger ADD COLUMN actor_id TEXT")

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    @staticmethod
    def _validate_quote(
        quote: TrustedImageCostQuote,
        *,
        provider_id: str,
        model_id: str,
        now: datetime,
    ) -> None:
        if not isinstance(quote, TrustedImageCostQuote):
            raise SpendControlError("trusted_server_cost_quote_required")
        if (
            not all(isinstance(value, str) and value.strip() for value in (
                quote.quote_id, quote.provider_id, quote.model_id,
                quote.pricing_version, quote.source, quote.currency,
            ))
            or quote.currency != "USD"
            or quote.provider_id != provider_id
            or quote.model_id != model_id
            or isinstance(quote.max_cost_usd_micros, bool)
            or not isinstance(quote.max_cost_usd_micros, int)
            or quote.max_cost_usd_micros <= 0
            or not isinstance(quote.expires_at, datetime)
            or quote.expires_at.tzinfo is None
            or quote.expires_at <= now
        ):
            raise SpendControlError("trusted_current_usd_quote_invalid_or_expired")

    def reserve(
        self,
        *,
        tenant_id: str,
        job_id: str,
        provider_id: str,
        model_id: str,
        quote: TrustedImageCostQuote,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            result = self.reserve_on(
                db, tenant_id=tenant_id, job_id=job_id, provider_id=provider_id,
                model_id=model_id, quote=quote, now=now,
            )
            db.commit()
            return result
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def reserve_on(
        self,
        db: sqlite3.Connection,
        *,
        tenant_id: str,
        job_id: str,
        provider_id: str,
        model_id: str,
        quote: TrustedImageCostQuote,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        if not isinstance(tenant_id, str) or not tenant_id.strip():
            raise SpendControlError("tenant_id_required")
        if not isinstance(job_id, str) or not job_id.strip():
            raise SpendControlError("job_id_required")
        current = now or datetime.now(UTC)
        if current.tzinfo is None:
            raise SpendControlError("timezone_aware_clock_required")
        current = current.astimezone(UTC)
        self._validate_quote(quote, provider_id=provider_id, model_id=model_id, now=current)
        amount = quote.max_cost_usd_micros
        if amount > self.limits.max_request_usd_micros:
            raise SpendControlError("per_request_usd_limit_exceeded")
        day, month, timestamp = current.date().isoformat(), current.strftime("%Y-%m"), current.isoformat()

        existing = db.execute(
            "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
            (tenant_id, job_id),
        ).fetchone()
        if existing:
            same = (
                existing["quote_id"] == quote.quote_id
                and existing["provider_id"] == provider_id
                and existing["model_id"] == model_id
                and existing["reserved_usd_micros"] == amount
                and existing["pricing_version"] == quote.pricing_version
            )
            if not same:
                raise SpendControlError("spend_reservation_idempotency_conflict")
            return dict(existing)

        rows = db.execute(
            """
            SELECT tenant_id, utc_day, utc_month, state, reserved_usd_micros, actual_usd_micros
            FROM image_spend_reservations
            WHERE state IN ('reserved','unknown','settled')
            """
        ).fetchall()
        tenant_day = tenant_month = global_day = global_month = 0
        for row in rows:
            used = (
                row["actual_usd_micros"]
                if row["state"] == "settled" and row["actual_usd_micros"] is not None
                else row["reserved_usd_micros"]
            )
            if row["utc_day"] == day:
                global_day += used
                if row["tenant_id"] == tenant_id:
                    tenant_day += used
            if row["utc_month"] == month:
                global_month += used
                if row["tenant_id"] == tenant_id:
                    tenant_month += used

        limits = self.limits
        if tenant_day + amount > limits.tenant_daily_usd_micros:
            raise SpendControlError("tenant_daily_usd_limit_exceeded")
        if tenant_month + amount > limits.tenant_monthly_usd_micros:
            raise SpendControlError("tenant_monthly_usd_limit_exceeded")
        if global_day + amount > limits.global_daily_usd_micros:
            raise SpendControlError("global_daily_usd_limit_exceeded")
        if global_month + amount > limits.global_monthly_usd_micros:
            raise SpendControlError("global_monthly_usd_limit_exceeded")

        db.execute(
            """
            INSERT INTO image_spend_reservations(
                tenant_id,job_id,quote_id,provider_id,model_id,pricing_version,
                reserved_usd_micros,actual_usd_micros,state,utc_day,utc_month,
                created_at,updated_at
            ) VALUES(?,?,?,?,?,?,?,NULL,'reserved',?,?,?,?)
            """,
            (
                tenant_id, job_id, quote.quote_id, provider_id, model_id,
                quote.pricing_version, amount, day, month, timestamp, timestamp,
            ),
        )
        db.execute(
            """
            INSERT INTO image_spend_ledger(
                tenant_id,job_id,event_type,amount_usd_micros,quote_id,created_at
            ) VALUES(?,?, 'reserve', ?, ?, ?)
            """,
            (tenant_id, job_id, amount, quote.quote_id, timestamp),
        )
        return dict(db.execute(
            "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
            (tenant_id, job_id),
        ).fetchone())

    def mark_unknown(self, tenant_id: str, job_id: str) -> None:
        self._transition(tenant_id, job_id, "unknown")

    def mark_unknown_on(self, db: sqlite3.Connection, tenant_id: str, job_id: str) -> None:
        self._transition_on(db, tenant_id, job_id, "unknown")

    def release_confirmed_pre_provider_failure(
        self, tenant_id: str, job_id: str, *,
        evidence_reference: str, actor_id: str,
    ) -> None:
        self._transition(
            tenant_id, job_id, "released",
            evidence_reference=evidence_reference, actor_id=actor_id,
        )

    def release_confirmed_pre_provider_failure_on(
        self, db: sqlite3.Connection, tenant_id: str, job_id: str, *,
        evidence_reference: str, actor_id: str,
    ) -> None:
        self._transition_on(
            db, tenant_id, job_id, "released",
            evidence_reference=evidence_reference, actor_id=actor_id,
        )

    def settle(
        self,
        tenant_id: str,
        job_id: str,
        actual_cost_usd_micros: int,
        *,
        evidence_reference: str,
        actor_id: str,
    ) -> dict[str, Any]:
        if (
            isinstance(actual_cost_usd_micros, bool)
            or not isinstance(actual_cost_usd_micros, int)
            or actual_cost_usd_micros < 0
        ):
            raise SpendControlError("actual_cost_must_be_non_negative_usd_micros")
        if (
            not isinstance(evidence_reference, str)
            or not evidence_reference.strip()
            or len(evidence_reference.strip()) > 500
            or not isinstance(actor_id, str)
            or not actor_id.strip()
            or len(actor_id.strip()) > 128
        ):
            raise SpendControlError("settlement_evidence_and_actor_required")
        evidence_reference = evidence_reference.strip()
        actor_id = actor_id.strip()
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
            if row is None:
                raise SpendControlError("spend_reservation_not_found")
            if row["state"] == "settled":
                audit = db.execute(
                    "SELECT evidence_reference,actor_id FROM image_spend_ledger "
                    "WHERE tenant_id=? AND job_id=? AND event_type='settle'",
                    (tenant_id, job_id),
                ).fetchone()
                if (
                    row["actual_usd_micros"] != actual_cost_usd_micros
                    or audit is None
                    or audit["evidence_reference"] != evidence_reference
                    or audit["actor_id"] != actor_id
                ):
                    raise SpendControlError("spend_settlement_idempotency_conflict")
                db.commit()
                return dict(row)
            if row["state"] == "released":
                raise SpendControlError("cannot_settle_released_spend_reservation")
            now = datetime.now(UTC).isoformat()
            db.execute(
                """
                UPDATE image_spend_reservations
                SET state='settled',actual_usd_micros=?,updated_at=?
                WHERE tenant_id=? AND job_id=?
                """,
                (actual_cost_usd_micros, now, tenant_id, job_id),
            )
            db.execute(
                """
                INSERT INTO image_spend_ledger(
                    tenant_id,job_id,event_type,amount_usd_micros,quote_id,created_at,
                    evidence_reference,actor_id
                ) VALUES(?,?, 'settle', ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id, job_id, actual_cost_usd_micros, row["quote_id"],
                    now, evidence_reference, actor_id,
                ),
            )
            db.commit()
            return dict(db.execute(
                "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone())
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _transition_on(
        self, db: sqlite3.Connection, tenant_id: str, job_id: str, target: str,
        *, evidence_reference: str | None = None, actor_id: str | None = None,
    ) -> None:
        if target not in {"unknown", "released"}:
            raise SpendControlError("invalid_spend_state")
        row = db.execute(
            "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
            (tenant_id, job_id),
        ).fetchone()
        if row is None:
            raise SpendControlError("spend_reservation_not_found")
        if row["state"] == target:
            if target == "released":
                audit = db.execute(
                    "SELECT evidence_reference,actor_id FROM image_spend_ledger "
                    "WHERE tenant_id=? AND job_id=? AND event_type='release'",
                    (tenant_id, job_id),
                ).fetchone()
                if (
                    audit is None
                    or audit["evidence_reference"] != evidence_reference
                    or audit["actor_id"] != actor_id
                ):
                    raise SpendControlError("spend_release_idempotency_conflict")
            return
        if row["state"] in {"released", "settled"}:
            raise SpendControlError("terminal_spend_reservation_state")
        if target == "released" and (
            not isinstance(evidence_reference, str) or not evidence_reference.strip()
            or not isinstance(actor_id, str) or not actor_id.strip()
        ):
            raise SpendControlError("release_evidence_and_actor_required")
        now = datetime.now(UTC).isoformat()
        db.execute(
            "UPDATE image_spend_reservations SET state=?,updated_at=? WHERE tenant_id=? AND job_id=?",
            (target, now, tenant_id, job_id),
        )
        if target == "released":
            db.execute(
                """
                INSERT INTO image_spend_ledger(
                    tenant_id,job_id,event_type,amount_usd_micros,quote_id,created_at,
                    evidence_reference,actor_id
                ) VALUES(?,?, 'release', ?, ?, ?, ?, ?)
                """,
                (
                    tenant_id, job_id, 0, row["quote_id"], now,
                    evidence_reference.strip(), actor_id.strip(),
                ),
            )

    def _transition(
        self, tenant_id: str, job_id: str, target: str, *,
        evidence_reference: str | None = None, actor_id: str | None = None,
    ) -> None:
        if target not in {"unknown", "released"}:
            raise SpendControlError("invalid_spend_state")
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
            if row is None:
                raise SpendControlError("spend_reservation_not_found")
            if row["state"] == target:
                if target == "released":
                    audit = db.execute(
                        "SELECT evidence_reference,actor_id FROM image_spend_ledger "
                        "WHERE tenant_id=? AND job_id=? AND event_type='release'",
                        (tenant_id, job_id),
                    ).fetchone()
                    if (
                        audit is None
                        or audit["evidence_reference"] != evidence_reference
                        or audit["actor_id"] != actor_id
                    ):
                        raise SpendControlError("spend_release_idempotency_conflict")
                db.commit()
                return
            if row["state"] == "released" or row["state"] == "settled":
                raise SpendControlError("terminal_spend_reservation_state")
            if target == "released" and (
                not isinstance(evidence_reference, str) or not evidence_reference.strip()
                or not isinstance(actor_id, str) or not actor_id.strip()
            ):
                raise SpendControlError("release_evidence_and_actor_required")
            now = datetime.now(UTC).isoformat()
            db.execute(
                "UPDATE image_spend_reservations SET state=?,updated_at=? WHERE tenant_id=? AND job_id=?",
                (target, now, tenant_id, job_id),
            )
            if target == "released":
                db.execute(
                    """
                    INSERT INTO image_spend_ledger(
                        tenant_id,job_id,event_type,amount_usd_micros,quote_id,created_at,
                        evidence_reference,actor_id
                    ) VALUES(?,?, 'release', ?, ?, ?, ?, ?)
                    """,
                    (
                        tenant_id, job_id, 0, row["quote_id"], now,
                        evidence_reference.strip(), actor_id.strip(),
                    ),
                )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def list_reconciliation(self, limit: int = 50) -> list[dict[str, Any]]:
        """List unsettled spend reservations for owner-local provider reconciliation."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with closing(self._connect()) as db:
            rows = db.execute(
                """
                SELECT tenant_id,job_id,provider_id,model_id,pricing_version,
                       reserved_usd_micros,actual_usd_micros,state,utc_day,
                       utc_month,created_at,updated_at
                FROM image_spend_reservations
                WHERE state IN ('reserved','unknown')
                ORDER BY updated_at ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(row) for row in rows]

    def get(self, tenant_id: str, job_id: str) -> dict[str, Any] | None:
        with closing(self._connect()) as db:
            row = db.execute(
                "SELECT * FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
        return dict(row) if row else None
