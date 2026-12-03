import pathlib
import sqlite3
import unittest


MIGRATION = (
    pathlib.Path(__file__).resolve().parents[1]
    / "cloudflare"
    / "d1-migrations"
    / "0001_initial.sql"
)


def database() -> sqlite3.Connection:
    connection = sqlite3.connect(":memory:")
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(MIGRATION.read_text(encoding="utf-8"))
    return connection


class TestD1StagingSchema(unittest.TestCase):
    def test_initial_migration_creates_expected_tables_and_indexes(self) -> None:
        connection = database()
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertTrue({"tenants", "jobs", "spend_reservations"} <= tables)
        indexes = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='index'"
            )
        }
        self.assertTrue({
            "idx_jobs_tenant_created",
            "idx_jobs_reconcile",
            "idx_spend_tenant_created",
            "idx_spend_global_created",
        } <= indexes)

    def test_tenant_foreign_key_and_idempotency_uniqueness_are_enforced(self) -> None:
        connection = database()
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(
                """INSERT INTO jobs
                   (job_id, tenant_id, idempotency_key, request_hash, tool,
                    provider, model, status)
                   VALUES ('job-x', 'missing-tenant', 'key-x', 'hash-x',
                           'image.generate', 'provider', 'model', 'prepared')"""
            )

        connection.execute("INSERT INTO tenants (tenant_id) VALUES ('tenant-a')")
        values = (
            "job-1", "tenant-a", "idem-1", "hash-1",
            "image.generate", "provider", "model", "prepared",
        )
        statement = """INSERT INTO jobs
            (job_id, tenant_id, idempotency_key, request_hash, tool,
             provider, model, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"""
        connection.execute(statement, values)
        with self.assertRaises(sqlite3.IntegrityError):
            connection.execute(statement, ("job-2", *values[1:]))

    def test_failed_job_insert_rolls_back_its_preceding_spend_reservation(self) -> None:
        connection = database()
        connection.execute("INSERT INTO tenants (tenant_id) VALUES ('tenant-a')")
        connection.execute(
            """INSERT INTO jobs
               (job_id, tenant_id, idempotency_key, request_hash, tool,
                provider, model, status)
               VALUES ('job-1', 'tenant-a', 'idem-1', 'hash-1',
                       'image.generate', 'provider', 'model', 'prepared')"""
        )
        connection.commit()
        with self.assertRaises(sqlite3.IntegrityError), connection:
            connection.execute(
                """INSERT INTO spend_reservations
                   (reservation_id, job_id, tenant_id, amount_usd_micros, state)
                   VALUES ('reservation-2', 'job-1', 'tenant-a', 100, 'reserved')"""
            )
            connection.execute(
                """INSERT INTO jobs
                   (job_id, tenant_id, idempotency_key, request_hash, tool,
                    provider, model, status)
                   VALUES ('job-2', 'tenant-a', 'idem-1', 'hash-2',
                           'image.generate', 'provider', 'model', 'prepared')"""
            )
        self.assertEqual(
            connection.execute(
                "SELECT COUNT(*) FROM spend_reservations"
            ).fetchone()[0],
            0,
        )

    def test_budget_ledger_uses_actual_cost_after_settlement(self) -> None:
        connection = database()
        connection.execute("INSERT INTO tenants (tenant_id) VALUES ('tenant-a')")
        connection.execute(
            """INSERT INTO jobs
               (job_id, tenant_id, idempotency_key, request_hash, tool,
                provider, model, status)
               VALUES ('job-1', 'tenant-a', 'idem-1', 'hash-1',
                       'image.generate', 'provider', 'model', 'submitted')"""
        )
        connection.execute(
            """INSERT INTO spend_reservations
               (reservation_id, job_id, tenant_id, amount_usd_micros,
                state, actual_usd_micros)
               VALUES ('res-1', 'job-1', 'tenant-a', 500000, 'settled', 125000)"""
        )
        amount = connection.execute(
            """SELECT SUM(CASE WHEN state = 'settled'
                        THEN COALESCE(actual_usd_micros, amount_usd_micros)
                        ELSE amount_usd_micros END)
               FROM spend_reservations
               WHERE tenant_id = 'tenant-a'
                 AND state IN ('reserved', 'unknown', 'settled')"""
        ).fetchone()[0]
        self.assertEqual(amount, 125000)
