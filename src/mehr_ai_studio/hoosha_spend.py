"""Fail-closed USD quote and transactional budget primitives for Hoosha."""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from typing import Any
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta


class HooshaSpendError(RuntimeError):
    """Trusted quote or monetary budget validation failed."""


@dataclass(frozen=True)
class TrustedUsdQuote:
    quote_id: str
    tool_name: str
    provider_id: str
    model_id: str
    pricing_version: str
    pricing_source: str
    max_usd_micros: int
    expires_at: datetime

    def validate(self, *, tool_name: str, model_id: str) -> None:
        if (
            self.tool_name != tool_name
            or self.model_id != model_id
            or not self.quote_id
            or not self.provider_id
            or not self.pricing_version
            or not self.pricing_source
            or isinstance(self.max_usd_micros, bool)
            or not isinstance(self.max_usd_micros, int)
            or self.max_usd_micros <= 0
            or self.expires_at.tzinfo is None
            or self.expires_at <= datetime.now(UTC)
        ):
            raise HooshaSpendError("trusted_current_usd_quote_required")


@dataclass(frozen=True)
class HooshaSpendLimits:
    max_request_usd_micros: int
    tenant_daily_usd_micros: int
    tenant_monthly_usd_micros: int
    global_daily_usd_micros: int
    global_monthly_usd_micros: int

    def __post_init__(self) -> None:
        for value in self.__dict__.values():
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ValueError("all Hoosha USD limits must be positive integer micros")


class EnvironmentHooshaUsdQuoteProvider:
    """Owner-maintained server-side upper-bound price table; not a live price feed."""

    def __init__(self, *, ttl_seconds: int = 120) -> None:
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or not 1 <= ttl_seconds <= 900:
            raise ValueError("quote TTL must be between 1 and 900 seconds")
        self.ttl_seconds = ttl_seconds

    @classmethod
    def from_env(cls) -> EnvironmentHooshaUsdQuoteProvider:
        return cls(ttl_seconds=int(os.getenv("HOOSHA_QUOTE_TTL_SECONDS", "120")))

    def quote(self, *, tool_name: str, model_id: str) -> TrustedUsdQuote:
        try:
            table = json.loads(os.environ["HOOSHA_USD_PRICE_TABLE"])
            amount = table[f"{tool_name}:{model_id}"]
            provider = os.environ["HOOSHA_PRICE_PROVIDER_ID"]
            version = os.environ["HOOSHA_PRICE_VERSION"]
            source = os.environ["HOOSHA_PRICE_SOURCE"]
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise HooshaSpendError("hoosha_usd_pricing_not_configured") from exc
        quote = TrustedUsdQuote(
            quote_id=hashlib.sha256(
                f"{tool_name}:{model_id}:{provider}:{version}:{source}:{amount}".encode()
            ).hexdigest()[:40],
            tool_name=tool_name,
            provider_id=provider,
            model_id=model_id,
            pricing_version=version,
            pricing_source=source,
            max_usd_micros=amount,
            expires_at=datetime.now(UTC) + timedelta(seconds=self.ttl_seconds),
        )
        quote.validate(tool_name=tool_name, model_id=model_id)
        return quote


class SQLiteHooshaSpendBudget:
    """Atomic USD reservation primitive; call reserve_on inside the job DB transaction."""

    def __init__(self, limits: HooshaSpendLimits) -> None:
        self.limits = limits

    @classmethod
    def from_env(cls) -> SQLiteHooshaSpendBudget:
        def read(name: str) -> int:
            try:
                return int(os.environ[name])
            except (KeyError, ValueError) as exc:
                raise HooshaSpendError(f"missing_or_invalid_{name.lower()}") from exc
        return cls(HooshaSpendLimits(
            max_request_usd_micros=read("HOOSHA_MAX_REQUEST_USD_MICROS"),
            tenant_daily_usd_micros=read("HOOSHA_TENANT_DAILY_USD_MICROS"),
            tenant_monthly_usd_micros=read("HOOSHA_TENANT_MONTHLY_USD_MICROS"),
            global_daily_usd_micros=read("HOOSHA_GLOBAL_DAILY_USD_MICROS"),
            global_monthly_usd_micros=read("HOOSHA_GLOBAL_MONTHLY_USD_MICROS"),
        ))

    def ensure_schema(self, db: sqlite3.Connection) -> None:
        db.execute("""
            CREATE TABLE IF NOT EXISTS hoosha_usd_reservations (
                tenant_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                pricing_version TEXT NOT NULL,
                quote_id TEXT NOT NULL,
                amount_usd_micros INTEGER NOT NULL CHECK(amount_usd_micros > 0),
                state TEXT NOT NULL CHECK(state IN ('reserved','unknown','settled')),
                utc_day TEXT NOT NULL,
                utc_month TEXT NOT NULL,
                created_at TEXT NOT NULL,
                evidence_reference TEXT,
                actor_id TEXT,
                PRIMARY KEY (tenant_id, job_id)
            )
        """)
        columns = {row["name"] for row in db.execute("PRAGMA table_info(hoosha_usd_reservations)")}
        if "evidence_reference" not in columns:
            db.execute("ALTER TABLE hoosha_usd_reservations ADD COLUMN evidence_reference TEXT")
        if "actor_id" not in columns:
            db.execute("ALTER TABLE hoosha_usd_reservations ADD COLUMN actor_id TEXT")

    def reserve_on(
        self, db: sqlite3.Connection, *, tenant_id: str, job_id: str,
        quote: TrustedUsdQuote,
    ) -> None:
        quote.validate(tool_name=quote.tool_name, model_id=quote.model_id)
        amount = quote.max_usd_micros
        limits = self.limits
        if amount > limits.max_request_usd_micros:
            raise HooshaSpendError("hoosha_per_request_usd_budget_exceeded")
        now = datetime.now(UTC)
        day, month = now.date().isoformat(), now.strftime("%Y-%m")
        checks = (
            ("tenant_id=? AND utc_day=?", (tenant_id, day), limits.tenant_daily_usd_micros, "tenant_daily"),
            ("tenant_id=? AND utc_month=?", (tenant_id, month), limits.tenant_monthly_usd_micros, "tenant_monthly"),
            ("utc_day=?", (day,), limits.global_daily_usd_micros, "global_daily"),
            ("utc_month=?", (month,), limits.global_monthly_usd_micros, "global_monthly"),
        )
        for where, args, ceiling, label in checks:
            row = db.execute(
                f"SELECT COALESCE(SUM(amount_usd_micros),0) AS total "
                f"FROM hoosha_usd_reservations WHERE {where}",
                args,
            ).fetchone()
            if int(row["total"]) + amount > ceiling:
                raise HooshaSpendError(f"hoosha_{label}_usd_budget_exceeded")
        db.execute(
            """
            INSERT INTO hoosha_usd_reservations(
                tenant_id,job_id,provider_id,model_id,pricing_version,quote_id,
                amount_usd_micros,state,utc_day,utc_month,created_at
            ) VALUES(?,?,?,?,?,?,?,'reserved',?,?,?)
            """,
            (
                tenant_id, job_id, quote.provider_id, quote.model_id,
                quote.pricing_version, quote.quote_id, amount,
                day, month, now.isoformat(),
            ),
        )

    def mark_unknown_on(self, db: sqlite3.Connection, *, tenant_id: str, job_id: str) -> None:
        cursor = db.execute(
            "UPDATE hoosha_usd_reservations SET state='unknown' "
            "WHERE tenant_id=? AND job_id=? AND state='reserved'",
            (tenant_id, job_id),
        )
        if cursor.rowcount != 1:
            raise HooshaSpendError("hoosha_spend_reservation_not_found")

    def settle_on(
        self, db: sqlite3.Connection, *, tenant_id: str, job_id: str,
        actual_usd_micros: int, evidence_reference: str, actor_id: str,
    ) -> dict[str, Any]:
        if (
            isinstance(actual_usd_micros, bool)
            or not isinstance(actual_usd_micros, int)
            or actual_usd_micros < 0
            or not isinstance(evidence_reference, str)
            or not evidence_reference.strip()
            or len(evidence_reference.strip()) > 500
            or not isinstance(actor_id, str)
            or not actor_id.strip()
            or len(actor_id.strip()) > 128
        ):
            raise HooshaSpendError("verified_cost_evidence_and_actor_required")
        row = db.execute(
            "SELECT * FROM hoosha_usd_reservations WHERE tenant_id=? AND job_id=?",
            (tenant_id, job_id),
        ).fetchone()
        if row is None:
            raise HooshaSpendError("hoosha_spend_reservation_not_found")
        evidence_reference, actor_id = evidence_reference.strip(), actor_id.strip()
        if row["state"] == "settled":
            if (
                row["amount_usd_micros"] != actual_usd_micros
                or row["evidence_reference"] != evidence_reference
                or row["actor_id"] != actor_id
            ):
                raise HooshaSpendError("hoosha_spend_settlement_idempotency_conflict")
            return dict(row)
        db.execute(
            """
            UPDATE hoosha_usd_reservations
            SET amount_usd_micros=?,state='settled',
                evidence_reference=?,actor_id=?
            WHERE tenant_id=? AND job_id=?
            """,
            (actual_usd_micros, evidence_reference, actor_id, tenant_id, job_id),
        )
        settled = db.execute(
            "SELECT * FROM hoosha_usd_reservations WHERE tenant_id=? AND job_id=?",
            (tenant_id, job_id),
        ).fetchone()
        return dict(settled)

    def list_pending(self, db: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        rows = db.execute(
            "SELECT * FROM hoosha_usd_reservations WHERE state IN ('reserved','unknown') "
            "ORDER BY created_at ASC LIMIT ?",
            (limit,),
        ).fetchall()
        return [dict(row) for row in rows]
