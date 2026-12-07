import pytest

from mehr_ai_studio.dwg_nested_transforms import audit_nested_insert_transforms


def href(handle):
    value = int(handle, 16)
    return [4, 1, value, value]


def test_composes_two_nested_insert_transforms_from_root_to_leaf():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [10.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("201")]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": href("300"), "ins_pt": [2.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x300],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }
    result = audit_nested_insert_transforms(payload)
    assert result["root_block_handles"] == ["100"]
    assert result["nested_instance_count"] == 2
    leaf = result["instances"][1]
    assert leaf["block_path"] == ["100", "200", "300"]
    assert leaf["root_to_child_matrix_4x4"][0][3] == pytest.approx(12.0)


def test_reports_cycle_without_recursing_forever_when_root_exists():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("201")]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": href("100"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
        ],
    }
    result = audit_nested_insert_transforms(payload)
    assert result["cycle_paths"] == [["100", "200", "100"]]
    assert result["cycle_path_count"] == 1
    assert result["cycle_paths_truncated"] is False
    assert result["status"] == "partial_cycle_detected"
    assert result["nested_instance_count"] == 1


def test_rejects_duplicate_transform_targets_and_bounds_depth():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }
    result = audit_nested_insert_transforms(payload, max_depth=1)
    assert result["nested_instance_count"] == 0
    assert result["diagnostics"][0]["status"] == "ambiguous_duplicate_block_header"


def test_rejects_invalid_limits():
    with pytest.raises(ValueError):
        audit_nested_insert_transforms({"OBJECTS": []}, max_depth=0)
    with pytest.raises(ValueError):
        audit_nested_insert_transforms({"OBJECTS": []}, max_instances=0)


def test_caps_stored_diagnostics_but_preserves_total_count():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "entities": [[999, 1, 0x999] for _ in range(25)]},
        ],
    }
    result = audit_nested_insert_transforms(payload, max_instances=3)
    assert result["diagnostic_count"] == 25
    assert len(result["diagnostics"]) == 3
    assert result["diagnostics_truncated"] is True


def test_instance_limit_is_not_reported_when_exactly_reached_without_overflow():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }

    result = audit_nested_insert_transforms(payload, max_instances=1)

    assert result["nested_instance_count"] == 1
    assert result["instance_limit_reached"] is False


def test_instance_limit_is_reported_when_an_additional_instance_is_truncated():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("201")]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": href("300"), "ins_pt": [2.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x300],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }

    result = audit_nested_insert_transforms(payload, max_instances=1)

    assert result["nested_instance_count"] == 1
    assert result["instance_limit_reached"] is True


def test_depth_limit_is_not_reported_when_leaf_is_exactly_at_limit():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }

    result = audit_nested_insert_transforms(payload, max_depth=1)

    assert result["status"] == "ok"
    assert result["nested_instance_count"] == 1
    assert result["depth_limit_hit_count"] == 0
    assert result["depth_limit_hits"] == []


def test_depth_limit_is_reported_only_when_a_child_is_truncated():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("201")]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": href("300"), "ins_pt": [2.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x300],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }

    result = audit_nested_insert_transforms(payload, max_depth=1)

    assert result["status"] == "partial_depth_limit_reached"
    assert result["nested_instance_count"] == 1
    assert result["depth_limit_hit_count"] == 1
    assert result["depth_limit_hits"][0]["child_block_handle"] == "300"



def test_reports_partial_status_when_transform_diagnostics_exist():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200"), "ins_pt": [1.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "entities": []},
        ],
    }

    result = audit_nested_insert_transforms(payload)

    assert result["diagnostic_count"] == 1
    assert result["diagnostics"][0]["status"] == "missing_block_base_point"
    assert result["status"] == "partial_diagnostics"
