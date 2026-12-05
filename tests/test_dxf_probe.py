import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from mehr_ai_studio import dxf_probe


class _FakeEntity:
    def __init__(self, kind):
        self.kind = kind

    def dxftype(self):
        return self.kind


class _FakeDocument:
    dxfversion = "AC1032"

    def __init__(self):
        self.header = {"$INSUNITS": 4}
        self.layers = [
            SimpleNamespace(dxf=SimpleNamespace(name="Walls")),
            SimpleNamespace(dxf=SimpleNamespace(name="Doors")),
        ]
        self.blocks = [
            SimpleNamespace(name="*Model_Space"),
            SimpleNamespace(name="DoorBlock"),
        ]

    def modelspace(self):
        return [_FakeEntity("LINE"), _FakeEntity("LINE"), _FakeEntity("INSERT")]


def _install_fake_ezdxf(monkeypatch, document=None):
    fake = SimpleNamespace(
        __version__="1.4.3",
        readfile=lambda _path: document or _FakeDocument(),
    )
    monkeypatch.setitem(sys.modules, "ezdxf", fake)


def test_probe_returns_bounded_structural_inventory(tmp_path, monkeypatch):
    source = tmp_path / "drawing.dxf"
    source.write_bytes(b"DXF-test-payload")
    _install_fake_ezdxf(monkeypatch)

    result = dxf_probe.probe_dxf_file(source, preview_limit=1)

    assert result["ok"] is True
    assert result["schema"] == "mehr-dxf-structural-probe-v1"
    assert result["parser_version"] == "1.4.3"
    assert result["dxf_version"] == "AC1032"
    assert result["declared_insunits_raw"] == 4
    assert result["declared_insunits_status"] == "declared_not_verified"
    assert result["modelspace_entity_count"] == 3
    assert result["modelspace_entity_type_counts"] == {"INSERT": 1, "LINE": 2}
    assert result["layer_count"] == 2
    assert result["layer_name_preview"] == ["Doors"]
    assert result["layer_preview_truncated"] is True
    assert result["block_definition_count"] == 2
    assert result["block_name_preview"] == ["*Model_Space"]
    assert result["block_preview_truncated"] is True
    assert result["coordinate_normalization_performed"] is False
    assert result["insert_geometry_expansion_performed"] is False
    assert result["quantity_calculations_performed"] is False
    assert len(result["source"]["sha256"]) == 64


def test_probe_rejects_non_dxf_empty_and_oversized_files(tmp_path):
    wrong = tmp_path / "drawing.dwg"
    wrong.write_bytes(b"not dxf")
    with pytest.raises(dxf_probe.DXFProbeError, match="Only .dxf"):
        dxf_probe.probe_dxf_file(wrong)

    empty = tmp_path / "empty.dxf"
    empty.write_bytes(b"")
    with pytest.raises(dxf_probe.DXFProbeError, match="empty"):
        dxf_probe.probe_dxf_file(empty)

    source = tmp_path / "large.dxf"
    source.write_bytes(b"12345")
    with pytest.raises(dxf_probe.DXFProbeError, match="intake limit"):
        dxf_probe.probe_dxf_file(source, max_bytes=4)


def test_probe_requires_optional_ezdxf_dependency(tmp_path, monkeypatch):
    source = tmp_path / "drawing.dxf"
    source.write_bytes(b"DXF-test-payload")
    monkeypatch.delitem(sys.modules, "ezdxf", raising=False)
    real_import = __import__

    def blocked_import(name, *args, **kwargs):
        if name == "ezdxf":
            raise ImportError("blocked for test")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr("builtins.__import__", blocked_import)
    with pytest.raises(dxf_probe.DXFProbeError, match="cad-dxf extra"):
        dxf_probe.probe_dxf_file(source)


def test_probe_rejects_invalid_preview_limit(tmp_path):
    source = tmp_path / "drawing.dxf"
    source.write_bytes(b"DXF-test-payload")
    with pytest.raises(ValueError, match="preview_limit"):
        dxf_probe.probe_dxf_file(source, preview_limit=-1)



def test_probe_reads_real_dxf_with_installed_ezdxf(tmp_path):
    ezdxf = pytest.importorskip("ezdxf")
    document = ezdxf.new("R2018")
    modelspace = document.modelspace()
    modelspace.add_line((0, 0), (3, 4))
    modelspace.add_circle((5, 5), radius=2)
    document.header["$INSUNITS"] = 4
    source = tmp_path / "integration.dxf"
    document.saveas(source)

    result = dxf_probe.probe_dxf_file(source)

    assert result["ok"] is True
    assert result["parser"] == "ezdxf"
    assert result["dxf_version"] == "AC1032"
    assert result["declared_insunits_raw"] == 4
    assert result["modelspace_entity_count"] == 2
    assert result["modelspace_entity_type_counts"] == {"CIRCLE": 1, "LINE": 1}
