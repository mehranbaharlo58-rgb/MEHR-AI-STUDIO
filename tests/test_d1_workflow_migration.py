# ruff: noqa: I001
"""SQLite regression coverage for the additive D1 v2 workflow migration."""

import sqlite3
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
MIGRATIONS = ROOT / "cloudflare" / "d1-migrations"


class D1WorkflowMigrationTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.executescript((MIGRATIONS / "0001_initial.sql").read_text(encoding="utf-8"))
        self.db.execute("INSERT INTO tenants(tenant_id,label,status) VALUES('tenant-a','Test tenant','active')")
        self.db.execute(
            """
            INSERT INTO jobs(
                job_id,tenant_id,idempotency_key,request_hash,tool,provider,model,status
            ) VALUES('legacy-job','tenant-a','legacy-key','hash','legacy.tool',
                     'provider-a','model-a','prepared')
            """
        )
        self.db.commit()
        self.migration = (MIGRATIONS / "0002_domain_workflows.sql").read_text(encoding="utf-8")
        self.db.executescript(self.migration)

    def tearDown(self):
        self.db.close()

    def test_v2_is_additive_and_preserves_v1_rows(self):
        self.db.executescript(self.migration)
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM jobs WHERE job_id='legacy-job'").fetchone()[0],
            1,
        )
        tables = {
            row[0] for row in self.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        self.assertTrue({
            "tenants", "jobs", "spend_reservations", "image_credit_accounts",
            "image_credit_ledger", "image_jobs", "image_assets",
            "hoosha_media_jobs", "workflow_spend_reservations",
        }.issubset(tables))

    def test_image_credit_and_job_constraints_are_tenant_scoped(self):
        self.db.execute(
            "INSERT INTO image_credit_accounts(tenant_id,available,reserved) VALUES(?,?,?)",
            ("tenant-a", 10, 0),
        )
        values = (
            "tenant-a", "image-job", "image-idem", "request-hash",
            "catalog-model", "provider-model", "provider-a", "prompt", "queued", 1,
        )
        self.db.execute(
            """
            INSERT INTO image_jobs(
                tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                provider_model_id,provider_id,prompt,status,credits_reserved
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            """,
            values,
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """
                INSERT INTO image_jobs(
                    tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                    provider_model_id,provider_id,prompt,status,credits_reserved
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                """,
                ("tenant-a", "image-job-2", "image-idem", "other-hash",
                 "catalog-model", "provider-model", "provider-a", "prompt", "queued", 1),
            )

    def test_asset_requires_matching_tenant_job(self):
        self.db.execute(
            """
            INSERT INTO image_jobs(
                tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                provider_model_id,provider_id,prompt,status,credits_reserved
            ) VALUES('tenant-a','image-job','idem','hash','catalog','model',
                     'provider','prompt','queued',1)
            """
        )
        self.db.execute(
            """
            INSERT INTO image_assets(
                tenant_id,asset_id,job_id,storage_key,mime_type,byte_size
            ) VALUES('tenant-a','asset-1','image-job','tenant-a/asset-1.png','image/png',100)
            """
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """
                INSERT INTO image_assets(
                    tenant_id,asset_id,job_id,storage_key,mime_type,byte_size
                ) VALUES('tenant-a','asset-2','missing-job','tenant-a/asset-2.png','image/png',100)
                """
            )

    def test_hoosha_approval_id_is_consumed_once(self):
        row = (
            "tenant-a", "idem-1", "approval-once", "user-a", "generate_image",
            "request-hash", 2, "quote-1", "prepared",
        )
        sql = """
            INSERT INTO hoosha_media_jobs(
                tenant_id,idempotency_key,approval_id,user_id,tool_name,
                request_sha256,expected_credits,quote_id,status
            ) VALUES(?,?,?,?,?,?,?,?,?)
        """
        self.db.execute(sql, row)
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql, (
                "tenant-a", "idem-2", "approval-once", "user-a", "generate_image",
                "request-hash-2", 2, "quote-2", "prepared",
            ))

    def test_domain_spend_keys_are_isolated_and_usd_is_integer(self):
        base = (
            "image", "tenant-a", "same-job-id", "quote-1", "provider-a",
            "model-a", "v1", "published-price-table", 1000, "reserved",
            "2026-12-03", "2026-12",
        )
        sql = """
            INSERT INTO workflow_spend_reservations(
                domain,tenant_id,job_id,quote_id,provider_id,model_id,
                pricing_version,pricing_source,reserved_usd_micros,state,utc_day,utc_month
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
        """
        self.db.execute(sql, base)
        self.db.execute(sql, ("hoosha",) + base[1:])
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(sql, ("image",) + base[1:])

    def test_failed_reservation_transaction_rolls_back_all_rows(self):
        self.db.execute(
            "INSERT INTO image_credit_accounts(tenant_id,available,reserved) VALUES('tenant-a',10,0)"
        )
        self.db.commit()
        self.db.execute("BEGIN")
        self.db.execute(
            """
            INSERT INTO workflow_spend_reservations(
                domain,tenant_id,job_id,quote_id,provider_id,model_id,
                pricing_version,pricing_source,reserved_usd_micros,state,utc_day,utc_month
            ) VALUES('image','tenant-a','job-x','q','p','m','v1','source',
                     100,'reserved','2026-12-03','2026-12')
            """
        )
        self.db.execute(
            "UPDATE image_credit_accounts SET available=9,reserved=1 WHERE tenant_id='tenant-a'"
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """
                INSERT INTO image_jobs(
                    tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                    provider_model_id,provider_id,prompt,status,credits_reserved
                ) VALUES('tenant-a','job-x','idem-x','hash','catalog','model',
                         'provider','prompt','invalid-state',1)
                """
            )
        self.db.rollback()
        self.assertEqual(
            self.db.execute(
                "SELECT count(*) FROM workflow_spend_reservations WHERE job_id='job-x'"
            ).fetchone()[0],
            0,
        )
        account = self.db.execute(
            "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id='tenant-a'"
        ).fetchone()
        self.assertEqual((account["available"], account["reserved"]), (10, 0))


    def _seed_reserved_image_job(self):
        self.db.execute(
            "INSERT INTO image_credit_accounts(tenant_id,available,reserved) VALUES('tenant-a',7,3)"
        )
        self.db.execute(
            """
            INSERT INTO image_jobs(
                tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                provider_model_id,provider_id,prompt,status,credits_reserved
            ) VALUES('tenant-a','image-job','image-idem','hash','catalog','model',
                     'provider','prompt','running',3)
            """
        )
        self.db.execute(
            """
            INSERT INTO image_credit_ledger(
                ledger_id,tenant_id,event_key,job_id,event_type,amount
            ) VALUES('ledger-reserve','tenant-a','reserve:image-job','image-job','reserve',3)
            """
        )

    def test_image_success_trigger_settles_reserved_credits(self):
        self._seed_reserved_image_job()
        self.db.execute(
            "UPDATE image_jobs SET status='succeeded' WHERE tenant_id='tenant-a' AND job_id='image-job'"
        )
        account = self.db.execute(
            "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id='tenant-a'"
        ).fetchone()
        self.assertEqual((account["available"], account["reserved"]), (7, 0))
        ledger = self.db.execute(
            "SELECT event_type,amount FROM image_credit_ledger WHERE event_key='settle:image-job'"
        ).fetchone()
        self.assertEqual((ledger["event_type"], ledger["amount"]), ("settle", 3))

    def test_image_preprovider_failure_trigger_releases_reserved_credits(self):
        self._seed_reserved_image_job()
        self.db.execute(
            "UPDATE image_jobs SET status='failed' WHERE tenant_id='tenant-a' AND job_id='image-job'"
        )
        account = self.db.execute(
            "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id='tenant-a'"
        ).fetchone()
        self.assertEqual((account["available"], account["reserved"]), (10, 0))
        ledger = self.db.execute(
            "SELECT event_type,amount FROM image_credit_ledger WHERE event_key='release:image-job'"
        ).fetchone()
        self.assertEqual((ledger["event_type"], ledger["amount"]), ("release", 3))

    def test_image_success_trigger_aborts_without_reservation_evidence(self):
        self.db.execute(
            "INSERT INTO image_credit_accounts(tenant_id,available,reserved) VALUES('tenant-a',10,0)"
        )
        self.db.execute(
            """
            INSERT INTO image_jobs(
                tenant_id,job_id,idempotency_key,request_hash,catalog_model_id,
                provider_model_id,provider_id,prompt,status,credits_reserved
            ) VALUES('tenant-a','image-job','image-idem','hash','catalog','model',
                     'provider','prompt','running',3)
            """
        )
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                "UPDATE image_jobs SET status='succeeded' WHERE tenant_id='tenant-a' AND job_id='image-job'"
            )
        status = self.db.execute(
            "SELECT status FROM image_jobs WHERE tenant_id='tenant-a' AND job_id='image-job'"
        ).fetchone()[0]
        self.assertEqual(status, "running")


    def test_owner_credit_grant_trigger_creates_and_increments_tenant_account(self):
        self.db.execute(
            """
            INSERT INTO image_credit_ledger(
                ledger_id,tenant_id,event_key,job_id,event_type,amount,actor_id
            ) VALUES('grant-1','tenant-a','owner-grant-1',NULL,'grant',5,'owner-1')
            """
        )
        self.db.execute(
            """
            INSERT INTO image_credit_ledger(
                ledger_id,tenant_id,event_key,job_id,event_type,amount,actor_id
            ) VALUES('grant-2','tenant-a','owner-grant-2',NULL,'grant',2,'owner-1')
            """
        )
        account = self.db.execute(
            "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id='tenant-a'"
        ).fetchone()
        self.assertEqual((account["available"], account["reserved"]), (7, 0))
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """
                INSERT INTO image_credit_ledger(
                    ledger_id,tenant_id,event_key,job_id,event_type,amount,actor_id
                ) VALUES('grant-3','tenant-a','owner-grant-1',NULL,'grant',5,'owner-1')
                """
            )
        account = self.db.execute(
            "SELECT available,reserved FROM image_credit_accounts WHERE tenant_id='tenant-a'"
        ).fetchone()
        self.assertEqual((account["available"], account["reserved"]), (7, 0))


if __name__ == "__main__":
    unittest.main()
