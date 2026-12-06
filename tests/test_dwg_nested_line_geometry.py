import pytest

from mehr_ai_studio.dwg_nested_line_geometry import audit_nested_line_geometry


def href(handle):
    value = int(handle, 16)
    return [4, 1, value, value]


def payload():
    return {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [10.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("201")]},
            {"entity": "LINE", "handle": [0, 1, 0x201],
             "start": [0.0, 0.0, 0.0], "end": [3.0, 4.0, 0.0]},
        ],
    }


def test_default_is_disabled_until_coordinate_semantics_are_validated():
    result = audit_nested_line_geometry(payload())
    assert result["status"] == "disabled_pending_coordinate_validation"
    assert result["transformed_lines"] == []
    assert result["geometry_expansion_performed"] is False


def test_explicit_semantics_transform_nested_line_into_root_block_frame():
    result = audit_nested_line_geometry(
        payload(), coordinate_semantics="block_local_wcs",
    )
    assert result["status"] == "ok"
    assert result["nested_line_instance_count"] == 1
    assert result["transformed_line_count"] == 1
    line = result["transformed_lines"][0]
    assert line["geometry"]["start"] == [10.0, 0.0, 0.0]
    assert line["geometry"]["end"] == [13.0, 4.0, 0.0]
    assert line["block_path"] == ["100", "200"]


def test_rejects_unrecognized_semantic_assertion():
    result = audit_nested_line_geometry(
        payload(), coordinate_semantics="maybe_wcs",
    )
    assert result["status"] == "rejected_unrecognized_coordinate_semantics"
    assert result["transformed_lines"] == []


def test_enforces_line_instance_limit():
    result = audit_nested_line_geometry(
        payload(), coordinate_semantics="block_local_wcs", max_lines=1,
    )
    assert result["nested_line_instance_count"] == 1
    assert result["line_instance_limit"] == 1


def test_rejects_invalid_limit():
    with pytest.raises(ValueError):
        audit_nested_line_geometry(payload(), max_lines=0)


def test_nested_line_diagnostics_are_bounded_and_total_is_preserved():
    data = payload()
    child = next(
        record for record in data["OBJECTS"]
        if record.get("object") == "BLOCK_HEADER"
        and record.get("handle") == [0, 1, 0x200]
    )
    child["entities"] = [[4, 1, 0x300 + index] for index in range(25)]

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs", max_lines=3,
    )

    assert result["diagnostic_count"] == 25
    assert len(result["diagnostics"]) == 3
    assert result["diagnostics_truncated"] is True


def test_reports_partial_result_when_nested_insert_instance_limit_is_reached():
    data = payload()
    child = next(
        record for record in data["OBJECTS"]
        if record.get("object") == "BLOCK_HEADER"
        and record.get("handle") == [0, 1, 0x200]
    )
    child["entities"] = [href("202")]
    data["OBJECTS"].extend([
        {"entity": "INSERT", "handle": [0, 1, 0x202],
         "block_header": href("400"), "ins_pt": [2.0, 0.0, 0.0],
         "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
        {"object": "BLOCK_HEADER", "handle": [0, 1, 0x400],
         "base_pt": [0.0, 0.0, 0.0], "entities": [href("401")]},
        {"entity": "LINE", "handle": [0, 1, 0x401],
         "start": [0.0, 0.0, 0.0], "end": [1.0, 0.0, 0.0]},
    ])

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs", max_instances=1,
    )

    assert result["status"] == "partial_nested_instance_limit_reached"
    assert result["nested_instance_limit_reached"] is True
    assert result["nested_instance_limit"] == 1


def test_reports_partial_result_when_nested_depth_limit_is_reached():
    data = payload()
    child = next(
        record for record in data["OBJECTS"]
        if record.get("object") == "BLOCK_HEADER"
        and record.get("handle") == [0, 1, 0x200]
    )
    child["entities"] = [href("202")]
    data["OBJECTS"].extend([
        {"entity": "INSERT", "handle": [0, 1, 0x202],
         "block_header": href("400"), "ins_pt": [2.0, 0.0, 0.0],
         "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
        {"object": "BLOCK_HEADER", "handle": [0, 1, 0x400],
         "base_pt": [0.0, 0.0, 0.0], "entities": [href("401")]},
        {"entity": "LINE", "handle": [0, 1, 0x401],
         "start": [0.0, 0.0, 0.0], "end": [1.0, 0.0, 0.0]},
    ])

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs", max_depth=1,
    )

    assert result["status"] == "partial_nested_depth_limit_reached"
    assert result["nested_depth_limit_reached"] is True
    assert result["nested_depth_limit"] == 1



def test_reports_partial_status_when_nested_transform_diagnostics_exist():
    data = payload()
    child = next(
        record for record in data["OBJECTS"]
        if record.get("object") == "BLOCK_HEADER"
        and record.get("handle") == [0, 1, 0x200]
    )
    child.pop("base_pt")

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs",
    )

    assert result["nested_transform_diagnostic_count"] == 1
    assert result["status"] == "partial_nested_transform_diagnostics"


def test_reports_partial_status_when_line_transform_is_rejected():
    data = payload()
    line = next(
        record for record in data["OBJECTS"]
        if record.get("entity") == "LINE"
    )
    line["start"] = [0.0, 0.0]

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs",
    )

    assert result["diagnostic_count"] == 1
    assert result["status"] == "partial_nested_transform_diagnostics"


def test_reports_partial_result_when_nested_block_cycle_is_detected():
    data = payload()
    child = next(
        record for record in data["OBJECTS"]
        if record.get("object") == "BLOCK_HEADER"
        and record.get("handle") == [0, 1, 0x200]
    )
    child["entities"].append(href("202"))
    data["OBJECTS"].append({
        "entity": "INSERT", "handle": [0, 1, 0x202],
        "block_header": href("100"), "ins_pt": [0.0, 0.0, 0.0],
        "scale": [1.0, 1.0, 1.0], "rotation": 0.0,
    })

    result = audit_nested_line_geometry(
        data, coordinate_semantics="block_local_wcs",
    )

    assert result["nested_cycle_path_count"] == 1
    assert result["status"] == "partial_nested_cycle_detected"
