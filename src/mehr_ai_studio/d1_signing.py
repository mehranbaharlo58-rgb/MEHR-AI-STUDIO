"""Canonical HMAC request signing for the isolated D1 staging gateway.

Call only from a trusted server process. Never ship TENANT_SIGNING_SECRET to a
browser, mobile client, or other untrusted runtime.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import time


def build_tenant_signature_headers(
    method: str,
    path: str,
    tenant_id: str,
    body: bytes,
    secret: str,
    *,
    timestamp: int | None = None,
) -> dict[str, str]:
    """Return the tenant identity and HMAC headers for the exact raw body bytes."""
    if not isinstance(secret, str) or len(secret) < 32:
        raise ValueError("TENANT_SIGNING_SECRET must contain at least 32 characters")
    if not isinstance(method, str) or not re.fullmatch(r"[A-Za-z]+", method):
        raise ValueError("method must contain ASCII letters only")
    if not isinstance(path, str) or not path.startswith("/") or "?" in path:
        raise ValueError("path must be the exact pathname without a query string")
    if not isinstance(tenant_id, str) or not re.fullmatch(
        r"[a-zA-Z0-9][a-zA-Z0-9._:-]{0,127}", tenant_id
    ):
        raise ValueError("invalid tenant_id")
    if not isinstance(body, bytes):
        raise TypeError("body must be the exact raw request bytes")
    signed_at = int(time.time()) if timestamp is None else timestamp
    if isinstance(signed_at, bool) or not isinstance(signed_at, int) or signed_at <= 0:
        raise ValueError("timestamp must be a positive Unix-seconds integer")

    body_digest = hashlib.sha256(body).hexdigest()
    canonical = "\\n".join(
        (method.upper(), path, tenant_id, str(signed_at), body_digest)
    ).encode("utf-8")
    signature = hmac.new(secret.encode("utf-8"), canonical, hashlib.sha256).hexdigest()
    return {
        "X-Mehr-Tenant": tenant_id,
        "X-Mehr-Timestamp": str(signed_at),
        "X-Mehr-Signature": signature,
    }
