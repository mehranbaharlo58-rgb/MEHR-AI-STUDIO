import math

import ezdxf
import pytest

from mehr_ai_studio.drawing_intake import DXFAnalysisError, analyze_dxf_file


def _sample_dxf(path):
    doc = ezdxf.new("R2018")
    doc.header["$INSUNITS"] = 6
    doc.layers.new("STRUCTURE")
    msp = doc.modelspace()
    msp.add_line((0, 0), (3, 4), dxfattribs={"layer": "STRUCTURE"})
    msp.add_circle((0, 0), 2, dxfattribs={"layer": "STRUCTURE"})
    msp.add_arc((0, 0), 1, 0, 90, dxfattribs={"layer": "STRUCTURE"})
    msp.add_lwpolyline([(0, 0), (3, 0), (3, 4)], dxfattribs={"layer": "STRUCTURE"})
    msp.add_lwpolyline([(0, 0, 1), (2, 0, 0)], format="xyb", dxfattribs={"layer": "STRUCTURE"})
    doc.saveas(path)


def test_analyzes_supported_geometry_without_claiming_boq(tmp_path):
    source = tmp_path / "sample.dxf"
    _sample_dxf(source)

    result = analyze_dxf_file(source)

    assert result["ok"] is True
    assert result["analysis_type"] == "dxf_geometry_inventory"
    assert result["units"] == {"code": 6, "name": "meter", "verified": True}
    assert result["modelspace"]["entity_count"] == 5
    assert result["modelspace"]["entity_types"] == {
        "ARC": 1,
        "CIRCLE": 1,
        "LINE": 1,
        "LWPOLYLINE": 2,
    }
    totals = result["geometry_totals"]
    assert totals["line_length"] == 5.0
    assert totals["circle_circumference"] == pytest.approx(4 * math.pi, abs=1e-6)
    assert totals["circle_area"] == pytest.approx(4 * math.pi, abs=1e-6)
    assert totals["arc_length"] == pytest.approx(math.pi / 2, abs=1e-6)
    assert totals["polyline_length"] == pytest.approx(7.0 + math.pi, abs=1e-6)
    assert result["status"] == "inventory_complete"
    assert any("not a construction quantity takeoff" in item for item in result["limitations"])
    assert result["source"]["sha256"]


def test_rejects_non_dxf_files(tmp_path):
    source = tmp_path / "drawing.pdf"
    source.write_text("not a dxf", encoding="utf-8")
    with pytest.raises(DXFAnalysisError, match="Only .dxf"):
        analyze_dxf_file(source)


def test_rejects_empty_and_oversized_files(tmp_path):
    empty = tmp_path / "empty.dxf"
    empty.write_bytes(b"")
    with pytest.raises(DXFAnalysisError, match="empty"):
        analyze_dxf_file(empty)

    source = tmp_path / "large.dxf"
    source.write_bytes(b"0" * 20)
    with pytest.raises(DXFAnalysisError, match="intake limit"):
        analyze_dxf_file(source, max_bytes=10)


def test_rejects_malformed_dxf(tmp_path):
    source = tmp_path / "broken.dxf"
    source.write_text("not a valid DXF structure", encoding="utf-8")
    with pytest.raises(DXFAnalysisError, match="not a readable DXF"):
        analyze_dxf_file(source)
