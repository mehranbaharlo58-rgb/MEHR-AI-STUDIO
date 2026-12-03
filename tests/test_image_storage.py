"""Tests for private local and Cloudflare R2 image asset storage."""
from io import BytesIO

import pytest

from mehr_ai_studio.image_storage import LocalAssetStorage, R2AssetStorage


class FakeR2Client:
    def __init__(self):
        self.objects = {}
        self.calls = []

    def put_object(self, **kwargs):
        self.calls.append(("put", kwargs))
        self.objects[(kwargs["Bucket"], kwargs["Key"])] = kwargs["Body"]

    def get_object(self, **kwargs):
        self.calls.append(("get", kwargs))
        return {"Body": BytesIO(self.objects[(kwargs["Bucket"], kwargs["Key"])])}

    def delete_object(self, **kwargs):
        self.calls.append(("delete", kwargs))
        self.objects.pop((kwargs["Bucket"], kwargs["Key"]), None)


def test_r2_storage_scopes_object_keys_by_tenant_and_round_trips_bytes():
    client = FakeR2Client()
    storage = R2AssetStorage(bucket="private-images", client=client)

    storage.put("tenant-a", "image-1.png", b"png-data", "image/png")

    assert ("private-images", "tenants/tenant-a/image-1.png") in client.objects
    assert storage.get("tenant-a", "image-1.png") == b"png-data"
    assert client.calls[0][1]["ContentType"] == "image/png"
    storage.delete("tenant-a", "image-1.png")
    assert ("private-images", "tenants/tenant-a/image-1.png") not in client.objects


def test_r2_storage_does_not_cross_tenant_prefixes():
    client = FakeR2Client()
    storage = R2AssetStorage(bucket="private-images", client=client)
    storage.put("tenant-a", "same.png", b"tenant-a", "image/png")
    storage.put("tenant-b", "same.png", b"tenant-b", "image/png")

    assert storage.get("tenant-a", "same.png") == b"tenant-a"
    assert storage.get("tenant-b", "same.png") == b"tenant-b"


@pytest.mark.parametrize("key", ["../escape.png", "/absolute.png", ".", "..", "nested/file.png"])
def test_r2_storage_rejects_non_basename_keys(key):
    storage = R2AssetStorage(bucket="private-images", client=FakeR2Client())
    with pytest.raises(ValueError, match="invalid asset storage key"):
        storage.put("tenant-a", key, b"x", "image/png")


def test_local_storage_scopes_files_by_tenant_and_round_trips(tmp_path):
    storage = LocalAssetStorage(tmp_path / "objects")
    storage.put("tenant-a", "image.png", b"local-data", "image/png")

    assert storage.get("tenant-a", "image.png") == b"local-data"
    assert (tmp_path / "objects" / "tenant-a" / "image.png").is_file()
    with pytest.raises(FileNotFoundError):
        storage.get("tenant-b", "image.png")


def test_local_storage_reads_legacy_flat_assets(tmp_path):
    root = tmp_path / "objects"
    root.mkdir()
    (root / "old-image.png").write_bytes(b"legacy")
    storage = LocalAssetStorage(root)

    assert storage.get("tenant-a", "old-image.png") == b"legacy"
