"""Private image asset storage backends.

R2 uses its S3-compatible API. Objects are private and tenant-prefixed;
authorization remains in the application metadata lookup before reads.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Protocol

from .store import validate_tenant_id


class AssetStorage(Protocol):
    def put(self, tenant_id: str, key: str, data: bytes, content_type: str) -> None: ...
    def get(self, tenant_id: str, key: str) -> bytes: ...
    def delete(self, tenant_id: str, key: str) -> None: ...


class LocalAssetStorage:
    """Filesystem backend for local development and explicitly persistent volumes."""

    def __init__(self, directory: str | Path) -> None:
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)

    def _path(self, tenant_id: str, key: str) -> Path:
        tenant = validate_tenant_id(tenant_id)
        if not key or Path(key).name != key or key in {".", ".."}:
            raise ValueError("invalid asset storage key")
        tenant_dir = (self.directory / tenant).resolve()
        if tenant_dir.parent != self.directory:
            raise ValueError("invalid tenant storage path")
        tenant_dir.mkdir(parents=True, exist_ok=True)
        path = (tenant_dir / key).resolve()
        if path.parent != tenant_dir:
            raise ValueError("invalid asset storage path")
        return path

    def put(self, tenant_id: str, key: str, data: bytes, content_type: str) -> None:
        path = self._path(tenant_id, key)
        temporary = path.with_suffix(path.suffix + ".tmp")
        temporary.write_bytes(data)
        temporary.replace(path)

    def get(self, tenant_id: str, key: str) -> bytes:
        path = self._path(tenant_id, key)
        if path.is_file():
            return path.read_bytes()
        # Backward compatibility for assets created before tenant-prefixed
        # local directories were introduced. New writes always use tenant dirs.
        legacy_path = (self.directory / key).resolve()
        if legacy_path.parent == self.directory and legacy_path.is_file():
            return legacy_path.read_bytes()
        raise FileNotFoundError("asset object is missing")

    def delete(self, tenant_id: str, key: str) -> None:
        self._path(tenant_id, key).unlink(missing_ok=True)


class R2AssetStorage:
    """Cloudflare R2 private object storage using an injected S3-compatible client."""

    def __init__(self, *, bucket: str, client: Any) -> None:
        if not bucket or not bucket.strip():
            raise ValueError("R2 bucket name is required")
        self.bucket = bucket.strip()
        self.client = client

    @classmethod
    def from_env(cls) -> "R2AssetStorage":
        import os
        import boto3

        account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
        access_key = os.getenv("R2_ACCESS_KEY_ID", "").strip()
        secret_key = os.getenv("R2_SECRET_ACCESS_KEY", "").strip()
        bucket = os.getenv("R2_BUCKET_NAME", "").strip()
        if not all((account_id, access_key, secret_key, bucket)):
            raise RuntimeError(
                "R2 storage requires CLOUDFLARE_ACCOUNT_ID, R2_ACCESS_KEY_ID, "
                "R2_SECRET_ACCESS_KEY, and R2_BUCKET_NAME"
            )
        client = boto3.client(
            "s3",
            endpoint_url=f"https://{account_id}.r2.cloudflarestorage.com",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="auto",
        )
        return cls(bucket=bucket, client=client)

    @staticmethod
    def _object_key(tenant_id: str, key: str) -> str:
        tenant = validate_tenant_id(tenant_id)
        if not key or Path(key).name != key or key in {".", ".."}:
            raise ValueError("invalid asset storage key")
        return f"tenants/{tenant}/{key}"

    def put(self, tenant_id: str, key: str, data: bytes, content_type: str) -> None:
        self.client.put_object(
            Bucket=self.bucket,
            Key=self._object_key(tenant_id, key),
            Body=data,
            ContentType=content_type,
        )

    def get(self, tenant_id: str, key: str) -> bytes:
        response = self.client.get_object(
            Bucket=self.bucket, Key=self._object_key(tenant_id, key)
        )
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def delete(self, tenant_id: str, key: str) -> None:
        self.client.delete_object(
            Bucket=self.bucket, Key=self._object_key(tenant_id, key)
        )
