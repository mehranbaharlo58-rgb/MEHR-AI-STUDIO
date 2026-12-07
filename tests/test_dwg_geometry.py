import math

import pytest

from mehr_ai_studio.dwg_geometry import extract_geometry_records


def test_extracts_line_circle_arc_and_point_without_transforming_coordinates():
    objects = [
        {"entity": "LINE", "handle": [0, 1, 16],
         "start": [1.0, 2.0, 3.0], "end": [4.0, 6.0, 3.0]},
        {"entity": "CIRCLE", "handle": [0, 1, 17],
         "center": [10.0, 20.0, 0.0], "radius": 5.0},
        {"entity": "ARC", "handle": [0, 1, 18],
         "center": [0.0, 0.0, 0.0], "radius": 2.0,
         "start_angle": 0.0, "end_angle": math.pi},
        {"entity": "POINT", "handle": [0, 1, 19],
         "x": 7.0, "y": 8.0, "z": 9.0},
    ]

    result = extract_geometry_records(objects)

    assert result["extracted_record_count"] == 4
    assert result["extracted_type_counts"] == {
        "ARC": 1, "CIRCLE": 1, "LINE": 1, "POINT": 1,
    }
    assert result["records"][0]["geometry"]["start"] == [1.0, 2.0, 3.0]
    assert result["records"][0]["geometry"]["end"] == [4.0, 6.0, 3.0]
    assert result["records"][1]["geometry"]["radius"] == 5.0
    assert result["records"][2]["geometry"]["end_angle"] == math.pi
    assert result["records"][3]["geometry"]["point"] == [7.0, 8.0, 9.0]
    assert all(
        item["coordinate_space"] == "source_serialized_coordinates_unverified"
        for item in result["records"]
    )
    assert result["transforms_applied"] is False
    assert result["units_verified"] is False
    assert result["quantity_calculations_performed"] is False


def test_lwpolyline_expands_positive_bulge_to_counterclockwise_arc():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [10.0, 0.0]],
        "bulges": [0.5, 0.0],
        "flag": 0,
    }])
    geometry = result["records"][0]["geometry"]
    arc = geometry["segments"][0]

    assert geometry["segment_count"] == 1
    assert arc["type"] == "arc"
    assert arc["direction"] == "counterclockwise"
    assert arc["center_xy"] == pytest.approx([5.0, 3.75])
    assert arc["radius"] == pytest.approx(6.25)
    assert arc["included_angle_rad"] == pytest.approx(4 * math.atan(0.5))
    assert arc["length"] == pytest.approx(6.25 * 4 * math.atan(0.5))


def test_lwpolyline_expands_negative_bulge_to_clockwise_arc():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [10.0, 0.0]],
        "bulges": [-1.0, 0.0],
        "flag": 0,
    }])
    arc = result["records"][0]["geometry"]["segments"][0]

    assert arc["direction"] == "clockwise"
    assert arc["center_xy"] == pytest.approx([5.0, 0.0])
    assert arc["radius"] == pytest.approx(5.0)
    assert arc["included_angle_rad"] == pytest.approx(-math.pi)
    assert arc["length"] == pytest.approx(5.0 * math.pi)


def test_libredwg_raw_lwpolyline_closed_flag_is_not_dxf_group_70_flag():
    cases = [
        (0, False),
        (1, False),
        (128, False),
        (512, True),
        (528, True),
    ]

    for raw_flag, expected_closed in cases:
        result = extract_geometry_records([{
            "entity": "LWPOLYLINE",
            "points": [[0.0, 0.0], [1.0, 0.0]],
            "bulges": [0.0, 0.0],
            "flag": raw_flag,
        }])
        geometry = result["records"][0]["geometry"]
        assert geometry["closed"] is expected_closed
        assert geometry["segment_count"] == (2 if expected_closed else 1)


def test_closed_lwpolyline_includes_last_to_first_segment():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [10.0, 0.0], [10.0, 10.0]],
        "bulges": [0.0, 0.0, 0.25],
        "flag": 512,
    }])
    geometry = result["records"][0]["geometry"]

    assert geometry["closed"] is True
    assert geometry["segment_count"] == 3
    assert geometry["segments"][2]["start"] == [10.0, 10.0]
    assert geometry["segments"][2]["end"] == [0.0, 0.0]
    assert geometry["segments"][2]["type"] == "arc"


def test_lwpolyline_with_partial_bulge_count_keeps_vertices_and_reports_partial():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "handle": [0, 1, 33, 33],
        "points": [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0]],
        "bulges": [0.25],
        "const_width": 0.3,
        "thickness": 0.1,
        "num_points": 3,
        "num_bulges": 1,
        "widths": [{"start": 0.1, "end": 0.2}],
        "vertexids": [4, 5, 6],
        "flag": 0,
    }])

    record = result["records"][0]
    geometry = record["geometry"]
    assert record["source_handle"] == [0, 1, 33, 33]
    assert geometry["points"] == [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0]]
    assert geometry["bulges"] == [0.25]
    assert record["geometry_status"] == "partial_curve_metadata"
    assert geometry["segments"] is None
    assert geometry["bulge_alignment_status"] == "count_differs_from_vertices_unverified"
    assert geometry["raw_constant_width"] == 0.3
    assert geometry["raw_thickness"] == 0.1
    assert geometry["raw_num_points"] == 3
    assert geometry["raw_num_bulges"] == 1
    assert geometry["raw_widths"] == [{"start": 0.1, "end": 0.2}]
    assert geometry["raw_vertexids"] == [4, 5, 6]


def test_lwpolyline_empty_bulges_with_flag_clear_means_straight_segments():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0]],
        "bulges": [],
        "num_bulges": 0,
        "flag": 512,
    }])
    record = result["records"][0]
    geometry = record["geometry"]

    assert record["geometry_status"] == "source_values_extracted"
    assert geometry["bulges"] == []
    assert geometry["effective_bulges"] == [0.0, 0.0, 0.0, 0.0]
    assert geometry["bulge_alignment_status"] == "absent_by_flag_zero"
    assert geometry["closed"] is True
    assert geometry["segment_count"] == 4
    assert [segment["type"] for segment in geometry["segments"]] == ["line"] * 4


def test_lwpolyline_missing_bulges_with_flag_clear_means_straight_segments():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [5.0, 0.0]],
        "num_bulges": 0,
        "flag": 0,
    }])
    geometry = result["records"][0]["geometry"]

    assert geometry["bulges"] is None
    assert geometry["effective_bulges"] == [0.0, 0.0]
    assert geometry["bulge_alignment_status"] == "absent_by_flag_zero"
    assert geometry["segments"][0]["type"] == "line"
    assert result["records"][0]["geometry_status"] == "source_values_extracted"


def test_lwpolyline_empty_bulges_with_has_num_bulges_flag_stays_partial():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [5.0, 0.0]],
        "bulges": [],
        "num_bulges": 0,
        "flag": 528,
    }])
    geometry = result["records"][0]["geometry"]

    assert geometry["effective_bulges"] is None
    assert geometry["segments"] is None
    assert geometry["bulge_alignment_status"] == "count_differs_from_vertices_unverified"
    assert result["records"][0]["geometry_status"] == "partial_curve_metadata"


def test_lwpolyline_rejects_bulge_array_conflicting_with_declared_count():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [5.0, 0.0]],
        "bulges": [0.0, 0.0],
        "num_bulges": 0,
        "flag": 16,
    }])
    geometry = result["records"][0]["geometry"]

    assert geometry["effective_bulges"] is None
    assert geometry["segments"] is None
    assert geometry["bulge_alignment_status"] == "count_differs_from_vertices_unverified"
    assert result["records"][0]["geometry_status"] == "partial_curve_metadata"


def test_lwpolyline_without_bulges_or_closed_flag_is_explicitly_partial():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [5.0, 0.0]],
    }])
    geometry = result["records"][0]["geometry"]

    assert geometry["bulges"] is None
    assert geometry["segments"] is None
    assert geometry["bulge_alignment_status"] == "unavailable"
    assert result["records"][0]["geometry_status"] == "partial_curve_metadata"


@pytest.mark.parametrize(
    "record",
    [
        {"entity": "LINE", "start": [0.0, 0.0], "end": [1.0]},
        {"entity": "LINE", "start": [0.0, 0.0], "end": [1.0, 1.0, 1.0]},
        {"entity": "CIRCLE", "center": [0.0, 0.0], "radius": 0.0},
        {"entity": "ARC", "center": [0.0, 0.0], "radius": -1.0,
         "start_angle": 0.0, "end_angle": 1.0},
        {"entity": "POINT", "x": 0.0, "y": float("nan")},
        {"entity": "POINT", "x": 10**10000, "y": 0.0},
        {"entity": "LWPOLYLINE", "points": [[0.0, 0.0], [1.0, True]]},
    ],
)
def test_malformed_supported_geometry_is_reported_not_guessed(record):
    result = extract_geometry_records([record])

    assert result["extracted_record_count"] == 0
    assert result["diagnostic_count"] == 1
    assert result["diagnostics"][0]["status"] == "malformed_geometry"


def test_lwpolyline_nonzero_bulge_with_coincident_vertices_is_malformed():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[1.0, 1.0], [1.0, 1.0]],
        "bulges": [0.5, 0.0],
        "flag": 0,
    }])

    assert result["extracted_record_count"] == 0
    assert result["malformed_type_counts"] == {"LWPOLYLINE": 1}
    assert "coincident vertices" in result["diagnostics"][0]["reason"]


def test_unsupported_entities_are_counted_and_diagnostics_are_bounded():
    objects = [
        {"entity": "INSERT", "handle": [0, 1, 64]},
        {"entity": "HATCH", "handle": [0, 1, 65]},
        {"entity": "SPLINE", "handle": [0, 1, 66]},
    ]

    result = extract_geometry_records(objects, diagnostic_limit=1)

    assert result["extracted_record_count"] == 0
    assert result["unsupported_type_counts"] == {
        "HATCH": 1, "INSERT": 1, "SPLINE": 1,
    }
    assert result["diagnostic_count"] == 3
    assert result["diagnostics_truncated"] is True
    assert len(result["diagnostics"]) == 1


def test_ignores_structural_objects_and_malformed_non_dict_records():
    result = extract_geometry_records([
        {"object": "LAYER", "name": "Walls"},
        None,
        {"entity": "LINE", "start": [0.0, 0.0], "end": [1.0, 1.0]},
    ])

    assert result["extracted_record_count"] == 1
    assert result["diagnostic_count"] == 0


def test_record_previews_are_bounded_while_counts_remain_complete():
    objects = [
        {"entity": "POINT", "x": index, "y": index}
        for index in range(250)
    ]

    result = extract_geometry_records(objects, record_limit=7)

    assert result["extracted_record_count"] == 250
    assert result["extracted_type_counts"] == {"POINT": 250}
    assert result["record_preview_limit"] == 7
    assert result["record_preview_truncated"] is True
    assert len(result["records"]) == 7


def test_lwpolyline_bulge_status_counts_include_records_outside_preview():
    objects = [
        {
            "entity": "LWPOLYLINE",
            "points": [[0.0, 0.0], [1.0, 0.0]],
            "bulges": [0.0, 0.0],
            "flag": 0,
        }
        for _ in range(8)
    ]
    objects.append({
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [1.0, 0.0]],
    })

    result = extract_geometry_records(objects, record_limit=2)

    assert len(result["records"]) == 2
    assert result["record_preview_truncated"] is True
    assert result["lwpolyline_bulge_status_counts"] == {
        "count_matches_vertices": 8,
        "unavailable": 1,
    }


def test_rejects_invalid_input_and_diagnostic_limit():
    with pytest.raises(TypeError, match="objects must be a list"):
        extract_geometry_records({})
    with pytest.raises(ValueError, match="diagnostic_limit"):
        extract_geometry_records([], diagnostic_limit=-1)
    with pytest.raises(ValueError, match="record_limit"):
        extract_geometry_records([], record_limit=-1)



def test_lwpolyline_empty_bulges_with_synthetic_flag_stays_partial():
    result = extract_geometry_records([{
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [5.0, 0.0]],
        "bulges": [],
        "num_bulges": 0,
        "flag": 512,
        "flag_is_synthetic": True,
    }])
    record = result["records"][0]
    geometry = record["geometry"]

    assert geometry["effective_bulges"] is None
    assert geometry["segments"] is None
    assert geometry["bulge_alignment_status"] == "count_differs_from_vertices_unverified"
    assert record["geometry_status"] == "partial_curve_metadata"
