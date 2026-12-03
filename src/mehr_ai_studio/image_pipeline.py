"""Tenant-scoped image generation jobs, credits, and durable asset metadata."""

import base64
import binascii
import sqlite3
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from .ai_stack import AIRegistry
from .image_provider import ImageProviderError
from .image_storage import AssetStorage, LocalAssetStorage
from .spend_control import ImageCostQuoteProvider, SpendControlError, SQLiteSpendBudget
from .store import validate_tenant_id


class ImagePipelineError(RuntimeError):
    """Raised for invalid image-job, credit, or asset operations."""


class ImageOutputCountMismatch(ImagePipelineError):
    """Provider returned a count different from the one reserved and priced."""


class ImageGenerationManager:
    """Reserve credits, dispatch one provider call, and persist the result."""

    def __init__(
        self,
        *,
        registry: AIRegistry,
        adapters: dict[str, Any],
        database_path: str | Path,
        asset_directory: str | Path,
        credits_per_image: int = 1,
        max_image_bytes: int = 25 * 1024 * 1024,
        asset_storage: AssetStorage | None = None,
        paid_generation_enabled: bool = False,
        spend_budget: SQLiteSpendBudget | None = None,
        cost_quote_provider: ImageCostQuoteProvider | None = None,
    ) -> None:
        if isinstance(credits_per_image, bool) or not isinstance(credits_per_image, int) or credits_per_image < 1:
            raise ValueError("credits_per_image must be a positive integer")
        if isinstance(max_image_bytes, bool) or not isinstance(max_image_bytes, int) or max_image_bytes < 1024:
            raise ValueError("max_image_bytes must be at least 1024")
        self.registry = registry
        self.adapters = dict(adapters)
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self.asset_directory = Path(asset_directory).resolve()
        self.asset_directory.mkdir(parents=True, exist_ok=True)
        self.asset_storage: AssetStorage = asset_storage or LocalAssetStorage(self.asset_directory)
        self.credits_per_image = credits_per_image
        self.max_image_bytes = max_image_bytes
        self.paid_generation_enabled = paid_generation_enabled is True
        self.spend_budget = spend_budget
        self.cost_quote_provider = cost_quote_provider
        if spend_budget is not None and Path(spend_budget.database_path).resolve() != self.database_path.resolve():
            raise ValueError("spend budget must use the same SQLite database as image jobs")
        self._initialize()

    def _connect(self):
        db = sqlite3.connect(self.database_path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        return db

    def _initialize(self) -> None:
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS image_credit_accounts(
                    tenant_id TEXT PRIMARY KEY,
                    available INTEGER NOT NULL CHECK(available >= 0),
                    reserved INTEGER NOT NULL CHECK(reserved >= 0)
                );
                CREATE TABLE IF NOT EXISTS image_credit_ledger(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    tenant_id TEXT NOT NULL,
                    event_key TEXT NOT NULL,
                    job_id TEXT,
                    event_type TEXT NOT NULL,
                    amount INTEGER NOT NULL CHECK(amount > 0),
                    created_at TEXT NOT NULL,
                    UNIQUE(tenant_id,event_key)
                );
                CREATE TABLE IF NOT EXISTS image_jobs(
                    tenant_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    idempotency_key TEXT NOT NULL,
                    catalog_model_id TEXT NOT NULL,
                    provider_model_id TEXT NOT NULL,
                    provider_id TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL,
                    credits_reserved INTEGER NOT NULL,
                    error_code TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY(tenant_id,job_id),
                    UNIQUE(tenant_id,idempotency_key)
                );
                CREATE TABLE IF NOT EXISTS image_assets(
                    tenant_id TEXT NOT NULL,
                    asset_id TEXT NOT NULL,
                    job_id TEXT NOT NULL,
                    storage_key TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    byte_size INTEGER NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY(tenant_id,asset_id),
                    FOREIGN KEY(tenant_id,job_id) REFERENCES image_jobs(tenant_id,job_id)
                );
                CREATE INDEX IF NOT EXISTS idx_image_jobs_recent
                    ON image_jobs(tenant_id,updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_image_assets_recent
                    ON image_assets(tenant_id,created_at DESC);
                """
            )

    @staticmethod
    def _now() -> str:
        return datetime.now(UTC).isoformat()

    def grant_credits(self, tenant_id: str, amount: int, event_key: str) -> dict[str, int]:
        """Idempotent administrative grant; never exposed as a public user action."""
        tenant_id = validate_tenant_id(tenant_id)
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 1:
            raise ValueError("amount must be a positive integer")
        if not isinstance(event_key, str) or not event_key.strip():
            raise ValueError("event_key is required")
        ledger_key = f"grant:{event_key.strip()}"
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT amount,event_type FROM image_credit_ledger WHERE tenant_id=? AND event_key=?",
                (tenant_id, ledger_key),
            ).fetchone()
            if existing:
                if existing["amount"] != amount or existing["event_type"] != "grant":
                    raise ImagePipelineError("ledger event key was already used")
                db.commit()
                return self.credit_balance(tenant_id)
            db.execute(
                "INSERT INTO image_credit_accounts(tenant_id,available,reserved) VALUES(?,?,0) "
                "ON CONFLICT(tenant_id) DO UPDATE SET available=available+excluded.available",
                (tenant_id, amount),
            )
            db.execute(
                "INSERT INTO image_credit_ledger(tenant_id,event_key,event_type,amount,created_at) VALUES(?,?,?,?,?)",
                (tenant_id, ledger_key, "grant", amount, self._now()),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        return self.credit_balance(tenant_id)

    def credit_balance(self, tenant_id: str) -> dict[str, int]:
        tenant_id = validate_tenant_id(tenant_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()
        return {"available": row["available"], "reserved": row["reserved"]} if row else {"available": 0, "reserved": 0}

    def create_job(
        self,
        *,
        tenant_id: str,
        catalog_model_id: str,
        prompt: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        tenant_id = validate_tenant_id(tenant_id)
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 8000:
            raise ValueError("prompt must contain 1 to 8000 characters")
        if not isinstance(idempotency_key, str) or not idempotency_key.strip() or len(idempotency_key) > 200:
            raise ValueError("idempotency_key must contain 1 to 200 characters")
        job_id, now, amount = str(uuid.uuid4()), self._now(), self.credits_per_image
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT * FROM image_jobs WHERE tenant_id=? AND idempotency_key=?",
                (tenant_id, idempotency_key.strip()),
            ).fetchone()
            if existing:
                if (
                    existing["catalog_model_id"] != catalog_model_id
                    or existing["prompt"] != prompt.strip()
                ):
                    raise ImagePipelineError(
                        "idempotency key was already used with a different request"
                    )
                db.commit()
                return dict(existing)
            if not self.paid_generation_enabled:
                raise ImagePipelineError("paid_image_generation_disabled")
            model = self.registry.get(catalog_model_id)
            if model is None or "image" not in model.output_modalities or model.status not in {"configured", "tested"}:
                raise ImagePipelineError("image model is not registered and operational")
            if not model.model_id:
                raise ImagePipelineError("catalog model has no provider model identifier")
            adapter = self.adapters.get(catalog_model_id)
            if not callable(getattr(adapter, "generate_image", None)):
                raise ImagePipelineError("no image adapter is configured for this catalog model")
            if self.spend_budget is None or self.cost_quote_provider is None:
                raise ImagePipelineError("image_spend_control_not_configured")
            try:
                quote = self.cost_quote_provider.quote_for(
                    provider_id=model.provider, model_id=model.model_id
                )
                self.spend_budget.reserve_on(
                    db, tenant_id=tenant_id, job_id=job_id,
                    provider_id=model.provider, model_id=model.model_id, quote=quote,
                )
            except SpendControlError as exc:
                raise ImagePipelineError(f"image_spend_limit_blocked:{exc}") from exc
            account = db.execute(
                "SELECT available FROM image_credit_accounts WHERE tenant_id=?",
                (tenant_id,),
            ).fetchone()
            if account is None or account["available"] < amount:
                raise ImagePipelineError("insufficient available credits")
            db.execute(
                "UPDATE image_credit_accounts SET available=available-?,reserved=reserved+? WHERE tenant_id=?",
                (amount, amount, tenant_id),
            )
            db.execute(
                "INSERT INTO image_credit_ledger(tenant_id,event_key,job_id,event_type,amount,created_at) VALUES(?,?,?,?,?,?)",
                (tenant_id, f"reserve:{idempotency_key.strip()}", job_id, "reserve", amount, now),
            )
            db.execute(
                "INSERT INTO image_jobs(tenant_id,job_id,idempotency_key,catalog_model_id,provider_model_id,provider_id,"
                "prompt,status,credits_reserved,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (tenant_id, job_id, idempotency_key.strip(), catalog_model_id, model.model_id,
                 model.provider, prompt.strip(), "queued", amount, now, now),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()
        return self.get_job(tenant_id, job_id)

    @staticmethod
    def _decode_image(payload: str, max_bytes: int) -> tuple[bytes, str, str]:
        try:
            raw = base64.b64decode(payload, validate=True)
        except (ValueError, binascii.Error) as exc:
            raise ImagePipelineError("provider returned invalid base64 image data") from exc
        if not raw or len(raw) > max_bytes:
            raise ImagePipelineError("image output is empty or exceeds the size limit")
        if raw.startswith(b"\x89PNG\r\n\x1a\n"):
            return raw, "image/png", ".png"
        if raw.startswith(b"\xff\xd8\xff"):
            return raw, "image/jpeg", ".jpg"
        if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP":
            return raw, "image/webp", ".webp"
        raise ImagePipelineError("provider output is not a supported PNG, JPEG, or WebP image")

    def execute_job(self, tenant_id: str, job_id: str) -> dict[str, Any]:
        tenant_id = validate_tenant_id(tenant_id)
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute(
                "SELECT * FROM image_jobs WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
            if job is None:
                raise ImagePipelineError("image job not found")
            if job["status"] != "queued":
                db.commit()
                return dict(job)
            db.execute(
                "UPDATE image_jobs SET status='running',updated_at=? WHERE tenant_id=? AND job_id=?",
                (self._now(), tenant_id, job_id),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

        job = self.get_job(tenant_id, job_id)
        try:
            adapter = self.adapters[job["catalog_model_id"]]
        except KeyError:
            # No provider request has been made, so this is a known,
            # non-billable configuration failure and the reservation is safe to release.
            self._finish_failed_job(
                tenant_id, job_id, "provider_not_configured", keep_reserved=False
            )
            return self.get_job(tenant_id, job_id)
        created_assets: list[dict[str, Any]] = []
        try:
            result = adapter.generate_image(
                model_id=job["provider_model_id"], prompt=job["prompt"],
                response_format="b64_json",
            )
            # This pipeline currently reserves credits for exactly one image.
            # Never settle a job with zero outputs or silently undercharge a
            # provider response containing multiple outputs.
            if not isinstance(result.outputs, tuple) or len(result.outputs) != 1:
                raise ImageOutputCountMismatch("provider_output_count_mismatch")
            for output in result.outputs:
                if not output.b64_json:
                    raise ImagePipelineError("adapter did not return base64 image data")
                raw, mime, extension = self._decode_image(output.b64_json, self.max_image_bytes)
                asset_id = str(uuid.uuid4())
                filename = f"{asset_id}{extension}"
                self.asset_storage.put(tenant_id, filename, raw, mime)
                created_assets.append({
                    "asset_id": asset_id, "storage_key": filename,
                    "mime_type": mime, "byte_size": len(raw),
                })
            db = self._connect()
            try:
                db.execute("BEGIN IMMEDIATE")
                current = db.execute(
                    "SELECT status,credits_reserved FROM image_jobs WHERE tenant_id=? AND job_id=?",
                    (tenant_id, job_id),
                ).fetchone()
                if current is None or current["status"] != "running":
                    raise ImagePipelineError("job state changed during generation")
                now, amount = self._now(), current["credits_reserved"]
                for asset in created_assets:
                    db.execute(
                        "INSERT INTO image_assets(tenant_id,asset_id,job_id,storage_key,mime_type,byte_size,created_at) VALUES(?,?,?,?,?,?,?)",
                        (tenant_id, asset["asset_id"], job_id, asset["storage_key"],
                         asset["mime_type"], asset["byte_size"], now),
                    )
                db.execute(
                    "UPDATE image_credit_accounts SET reserved=reserved-? WHERE tenant_id=?",
                    (amount, tenant_id),
                )
                db.execute(
                    "INSERT INTO image_credit_ledger(tenant_id,event_key,job_id,event_type,amount,created_at) VALUES(?,?,?,?,?,?)",
                    (tenant_id, f"settle:{job_id}", job_id, "settle", amount, now),
                )
                db.execute(
                    "UPDATE image_jobs SET status='succeeded',credits_reserved=0,updated_at=? WHERE tenant_id=? AND job_id=?",
                    (now, tenant_id, job_id),
                )
                if self.spend_budget is not None:
                    reservation = db.execute(
                        "SELECT 1 FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                        (tenant_id, job_id),
                    ).fetchone()
                    if reservation:
                        # Provider response has no authoritative USD usage field.
                        # Keep the upper-bound reservation counted pending reconciliation.
                        self.spend_budget.mark_unknown_on(db, tenant_id, job_id)
                db.commit()
            except Exception:
                db.rollback()
                for asset in created_assets:
                    self.asset_storage.delete(tenant_id, asset["storage_key"])
                raise
            finally:
                db.close()
        except ImageOutputCountMismatch:
            self._finish_failed_job(
                tenant_id, job_id, "provider_output_count_mismatch", keep_reserved=True
            )
            return self.get_job(tenant_id, job_id)
        except ImageProviderError as exc:
            keep_reserved = (
                exc.outcome_unknown
                or exc.provider_accepted
                or "outcome is unknown" in str(exc).lower()
            )
            self._finish_failed_job(
                tenant_id,
                job_id,
                "provider_outcome_unknown" if exc.outcome_unknown else (
                    "provider_accepted_asset_failure" if keep_reserved else "provider_error"
                ),
                keep_reserved=keep_reserved,
            )
            return self.get_job(tenant_id, job_id)
        except Exception:  # noqa: BLE001 - preserve credits on uncertain provider outcomes
            # An unexpected error may happen after the provider accepted and billed.
            # Retain the reservation; never grant a free image on an uncertain outcome.
            self._finish_failed_job(
                tenant_id, job_id, "post_request_outcome_unknown", keep_reserved=True
            )
            return self.get_job(tenant_id, job_id)
        return self.get_job(tenant_id, job_id)

    def _finish_failed_job(self, tenant_id: str, job_id: str, error_code: str, *, keep_reserved: bool) -> None:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            job = db.execute(
                "SELECT credits_reserved FROM image_jobs WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
            if job is None:
                raise ImagePipelineError("image job not found")
            amount, now = job["credits_reserved"], self._now()
            if self.spend_budget is not None:
                reservation = db.execute(
                    "SELECT 1 FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                    (tenant_id, job_id),
                ).fetchone()
                if reservation and keep_reserved:
                    self.spend_budget.mark_unknown_on(db, tenant_id, job_id)
                elif reservation and amount:
                    self.spend_budget.release_confirmed_pre_provider_failure_on(
                        db, tenant_id, job_id,
                        evidence_reference=f"confirmed-pre-provider-failure:{error_code}",
                        actor_id="system:image-pipeline",
                    )
            if not keep_reserved and amount:
                db.execute(
                    "UPDATE image_credit_accounts SET available=available+?,reserved=reserved-? WHERE tenant_id=?",
                    (amount, amount, tenant_id),
                )
                db.execute(
                    "INSERT INTO image_credit_ledger(tenant_id,event_key,job_id,event_type,amount,created_at) VALUES(?,?,?,?,?,?)",
                    (tenant_id, f"release:{job_id}", job_id, "release", amount, now),
                )
            db.execute(
                "UPDATE image_jobs SET status=?,credits_reserved=?,error_code=?,updated_at=? WHERE tenant_id=? AND job_id=?",
                ("reconcile_required" if keep_reserved else "failed",
                 amount if keep_reserved else 0, error_code, now, tenant_id, job_id),
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def reconcile_stale_running_jobs(
        self, tenant_id: str, *, stale_after_seconds: int = 900
    ) -> dict[str, Any]:
        """Move interrupted running jobs to manual reconciliation without releasing credits."""
        tenant_id = validate_tenant_id(tenant_id)
        if (
            isinstance(stale_after_seconds, bool)
            or not isinstance(stale_after_seconds, int)
            or stale_after_seconds < 60
        ):
            raise ValueError("stale_after_seconds must be an integer of at least 60")
        cutoff = (datetime.now(UTC) - timedelta(seconds=stale_after_seconds)).isoformat()
        now = self._now()
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute(
                "SELECT job_id FROM image_jobs WHERE tenant_id=? AND status='running' "
                "AND updated_at<? ORDER BY updated_at ASC",
                (tenant_id, cutoff),
            ).fetchall()
            job_ids = [row["job_id"] for row in rows]
            if job_ids:
                db.executemany(
                    "UPDATE image_jobs SET status='reconcile_required',"
                    "error_code='worker_interrupted_outcome_unknown',updated_at=? "
                    "WHERE tenant_id=? AND job_id=? AND status='running'",
                    [(now, tenant_id, job_id) for job_id in job_ids],
                )
                if self.spend_budget is not None:
                    for job_id in job_ids:
                        reservation = db.execute(
                            "SELECT 1 FROM image_spend_reservations WHERE tenant_id=? AND job_id=?",
                            (tenant_id, job_id),
                        ).fetchone()
                        if reservation:
                            self.spend_budget.mark_unknown_on(db, tenant_id, job_id)
            db.commit()
            return {"count": len(job_ids), "job_ids": job_ids}
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def get_job(self, tenant_id: str, job_id: str) -> dict[str, Any]:
        tenant_id = validate_tenant_id(tenant_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM image_jobs WHERE tenant_id=? AND job_id=?",
                (tenant_id, job_id),
            ).fetchone()
        if row is None:
            raise ImagePipelineError("image job not found")
        return dict(row)

    def list_assets(self, tenant_id: str, limit: int = 50) -> list[dict[str, Any]]:
        tenant_id = validate_tenant_id(tenant_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        with self._connect() as db:
            rows = db.execute(
                "SELECT asset_id,job_id,mime_type,byte_size,created_at FROM image_assets "
                "WHERE tenant_id=? ORDER BY created_at DESC LIMIT ?",
                (tenant_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def read_asset(self, tenant_id: str, asset_id: str) -> dict[str, Any]:
        tenant_id = validate_tenant_id(tenant_id)
        with self._connect() as db:
            row = db.execute(
                "SELECT storage_key,mime_type,byte_size,job_id FROM image_assets WHERE tenant_id=? AND asset_id=?",
                (tenant_id, asset_id),
            ).fetchone()
        if row is None:
            raise ImagePipelineError("asset not found")
        try:
            data = self.asset_storage.get(tenant_id, row["storage_key"])
        except (FileNotFoundError, KeyError) as exc:
            raise ImagePipelineError("asset object is missing or invalid") from exc
        return {
            "asset_id": asset_id, "job_id": row["job_id"], "mime_type": row["mime_type"],
            "byte_size": row["byte_size"], "data": data,
        }
