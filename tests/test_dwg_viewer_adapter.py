import math

import pytest

from mehr_ai_studio.dwg_viewer_adapter import adapt_viewer_entities


def test_adapts_android_viewer_primitives_and_converts_arc_degrees():
    result = adapt_viewer_entities([
        {
            "type": "LINE",
            "handle": "A1",
            "layer": "WALLS",
            "start": {"x": 1, "y": 2, "z": 0},
            "end": {"x": 4, "y": 6, "z": 0},
        },
        {
            "type": "ARC",
            "handle": "A2",
            "layer": "CURVES",
            "center": {"x": 0, "y": 0, "z": 0},
            "radius": 5,
            "startAngle": 0,
            "endAngle": 180,
        },
        {
            "type": "POINT",
            "handle": "A3",
            "point": {"x": 7, "y": 8, "z": 9},
        },
    ])

    assert result["ok"] is True
    assert result["source_project"] == "MEHRAN-DWG-Android"
    assert result["coordinate_semantics"] == "viewer_normalized_coordinates_unverified"
    assert result["arc_angle_conversion"] == "degrees_to_radians"
    records = result["geometry_inventory"]["records"]
    assert records[0]["source_handle"] == "A1"
    assert records[0]["layer_reference"] == "WALLS"
    assert records[1]["geometry"]["start_angle"] == pytest.approx(0.0)
    assert records[1]["geometry"]["end_angle"] == pytest.approx(math.pi)
    assert records[2]["geometry"]["point"] == [7.0, 8.0, 9.0]
    assert result["engineering_quantities_calculated"] is False


def test_polyline_adapter_does_not_invent_missing_bulges():
    result = adapt_viewer_entities([{
        "type": "LWPOLYLINE",
        "handle": "B1",
        "points": [
            {"x": 0, "y": 0, "z": 0},
            {"x": 10, "y": 0, "z": 0},
            {"x": 10, "y": 10, "z": 2},
        ],
        "closed": True,
    }])

    assert result["polyline_bulges_preserved"] is False
    assert result["nonzero_or_unverified_polyline_z_vertex_count"] == 1
    geometry = result["geometry_inventory"]["records"][0]["geometry"]
    assert geometry["closed"] is True
    assert geometry["raw_flag_is_synthetic"] is True
    assert geometry["bulges"] is None
    assert geometry["segments"] is None
    assert result["geometry_inventory"]["records"][0]["geometry_status"] == "partial_curve_metadata"


def test_unsupported_viewer_entities_are_counted_not_silently_discarded():
    result = adapt_viewer_entities([
        {"type": "ELLIPSE", "center": {"x": 0, "y": 0}, "majorAxis": 5},
        {"type": "TEXT", "text": "Grid A"},
        {"type": "HATCH"},
    ])

    inventory = result["geometry_inventory"]
    assert inventory["unsupported_type_counts"] == {
        "ELLIPSE": 1,
        "HATCH": 1,
        "TEXT": 1,
    }


def test_invalid_rows_and_diagnostics_are_bounded():
    result = adapt_viewer_entities(
        [None, {"type": "LINE", "start": None, "end": {"x": 1, "y": 2}}],
        diagnostic_limit=0,
    )

    assert result["source_mapping_diagnostic_count"] == 1
    assert result["source_mapping_diagnostics"] == []
    assert result["source_mapping_diagnostics_truncated"] is True
    assert result["geometry_inventory"]["malformed_type_counts"] == {"LINE": 1}


def test_rejects_invalid_input_and_entity_limit():
    with pytest.raises(TypeError, match="entities must be a list"):
        adapt_viewer_entities({})
    with pytest.raises(ValueError, match="max_entities must be greater"):
        adapt_viewer_entities([{"type": "LINE"}], max_entities=0)
    with pytest.raises(ValueError, match="entity limit"):
        adapt_viewer_entities([{"type": "LINE"}, {"type": "CIRCLE"}], max_entities=1)
