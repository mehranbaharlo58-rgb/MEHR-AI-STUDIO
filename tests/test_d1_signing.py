import hashlib
import hmac
import unittest

from mehr_ai_studio.d1_signing import build_tenant_signature_headers


class D1TenantSigningTests(unittest.TestCase):
    def test_signature_matches_worker_canonical_contract(self):
        secret = "tenant-signing-secret-that-is-at-least-32-bytes"
        body = b'{"job_id":"job-1"}'
        headers = build_tenant_signature_headers(
            "post", "/internal/v1/jobs/reserve", "tenant-a", body, secret,
            timestamp=1_800_000_000,
            nonce="b" * 32,
        )
        digest = hashlib.sha256(body).hexdigest()
        canonical = ("POST\n/internal/v1/jobs/reserve\ntenant-a\n1800000000\n" + "b" * 32 + "\n" + digest).encode()
        expected = hmac.new(secret.encode(), canonical, hashlib.sha256).hexdigest()
        self.assertEqual(headers["X-Mehr-Signature"], expected)
        self.assertEqual(headers["X-Mehr-Timestamp"], "1800000000")
        self.assertEqual(headers["X-Mehr-Tenant"], "tenant-a")


    def test_each_call_gets_a_fresh_nonce_and_nonce_is_signed(self):
        secret = "tenant-signing-secret-that-is-at-least-32-bytes"
        first = build_tenant_signature_headers(
            "POST", "/internal/v1/jobs/reserve", "tenant-a", b"{}", secret,
            timestamp=1_800_000_000,
        )
        second = build_tenant_signature_headers(
            "POST", "/internal/v1/jobs/reserve", "tenant-a", b"{}", secret,
            timestamp=1_800_000_000,
        )
        self.assertRegex(first["X-Mehr-Nonce"], r"^[a-f0-9]{32}$")
        self.assertNotEqual(first["X-Mehr-Nonce"], second["X-Mehr-Nonce"])
        self.assertNotEqual(first["X-Mehr-Signature"], second["X-Mehr-Signature"])

    def test_body_change_changes_signature(self):
        secret = "tenant-signing-secret-that-is-at-least-32-bytes"
        first = build_tenant_signature_headers(
            "POST", "/internal/v1/jobs/reserve", "tenant-a", b'{"x":1}', secret,
            timestamp=1_800_000_000,
        )
        second = build_tenant_signature_headers(
            "POST", "/internal/v1/jobs/reserve", "tenant-a", b'{"x":2}', secret,
            timestamp=1_800_000_000,
        )
        self.assertNotEqual(first["X-Mehr-Signature"], second["X-Mehr-Signature"])

    def test_rejects_short_secret_and_non_bytes_body(self):
        with self.assertRaises(ValueError):
            build_tenant_signature_headers(
                "POST", "/internal/v1/jobs/reserve", "tenant-a", b"{}", "short",
            )
        with self.assertRaises(TypeError):
            build_tenant_signature_headers(
                "POST", "/internal/v1/jobs/reserve", "tenant-a", "{}",  # type: ignore[arg-type]
                "tenant-signing-secret-that-is-at-least-32-bytes",
            )


if __name__ == "__main__":
    unittest.main()
