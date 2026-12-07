import pytest

from mehr_ai_studio.dwg_insert_audit import audit_insert_transforms


def href(handle):
    return [5, 2, 0, int(handle, 16)]


def payload(insert, block, version="AC1027"):
    return {
        "FILEHEADER": {"version": version},
        "OBJECTS": [
            {"entity": "INSERT", "handle": [0, 1, 0x101], **insert},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200], **block},
        ],
    }


def test_builds_insert_matrix_from_serialized_libredwg_fields():
    result = audit_insert_transforms(payload(
        {
            "block_header": href("200"),
            "ins_pt": [10.0, 20.0, 3.0],
            "scale": [2.0, 3.0, 4.0],
            "rotation": 0.0,
            "extrusion": [0.0, 0.0, 1.0],
        },
        {"base_pt": [1.0, 2.0, 0.0]},
    ))
    assert result["transform_ready_count"] == 1
    assert result["transform_error_count"] == 0
    assert result["geometry_expansion_performed"] is False
    assert result["transforms"][0]["matrix_4x4"] == [
        [2.0, 0.0, 0.0, 8.0],
        [0.0, 3.0, 0.0, 14.0],
        [0.0, 0.0, 4.0, 3.0],
        [0.0, 0.0, 0.0, 1.0],
    ]


def test_applies_negative_scale_and_nonzero_rotation():
    result = audit_insert_transforms(payload(
        {
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [-1.0, 2.0, 1.0],
            "rotation": 1.5707963267948966,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
    ))
    assert result["transform_ready_count"] == 1
    matrix = result["transforms"][0]["matrix_4x4"]
    assert matrix[0][:2] == pytest.approx([0.0, -2.0])
    assert matrix[1][:2] == pytest.approx([-1.0, 0.0])


def test_missing_transform_fields_are_not_replaced_with_identity():
    result = audit_insert_transforms(payload(
        {"block_header": href("200"), "ins_pt": [0.0, 0.0, 0.0]},
        {"base_pt": [0.0, 0.0, 0.0]},
    ))
    assert result["transform_ready_count"] == 0
    assert result["diagnostics"][0]["status"] == "missing_transform_fields"
    assert result["diagnostics"][0]["missing_fields"] == ["scale", "rotation"]


def test_missing_base_point_is_reported():
    result = audit_insert_transforms(payload(
        {
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
        },
        {},
    ))
    assert result["diagnostics"][0]["status"] == "missing_block_base_point"


def test_duplicate_block_header_handle_is_ambiguous():
    data = payload(
        {
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
    )
    data["OBJECTS"].append({"object": "BLOCK_HEADER", "handle": [0, 1, 0x200], "base_pt": [0, 0, 0]})
    result = audit_insert_transforms(data)
    assert result["transform_ready_count"] == 0
    assert result["diagnostics"][0]["status"] == "ambiguous_duplicate_block_header"


def test_unknown_version_fails_closed_for_reference_resolution():
    result = audit_insert_transforms(payload(
        {
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
        version="UNKNOWN",
    ))
    assert result["transform_ready_count"] == 0
    assert result["diagnostics"][0]["status"] == "missing_or_malformed_block_header_reference"


def test_diagnostics_and_transform_previews_are_bounded():
    objects = []
    for number in range(1, 6):
        objects.extend([
            {
                "entity": "INSERT",
                "handle": [0, 1, 0x100 + number],
                "block_header": href("200"),
                "ins_pt": [0.0, 0.0, 0.0],
                "scale": [1.0, 1.0, 1.0],
                "rotation": 0.0,
            },
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200], "base_pt": [0.0, 0.0, 0.0]},
        ])
    result = audit_insert_transforms(
        {"FILEHEADER": {"version": "AC1027"}, "OBJECTS": objects},
        preview_limit=2,
    )
    assert result["transform_ready_count"] == 0
    assert result["diagnostics_truncated"] is True
    assert len(result["diagnostics"]) == 2


def test_invalid_preview_limit_is_rejected():
    with pytest.raises(ValueError):
        audit_insert_transforms({"OBJECTS": []}, preview_limit=101)



def test_audits_minsert_base_transform_and_preserves_array_metadata():
    data = payload(
        {
            "entity": "MINSERT",
            "block_header": href("200"),
            "ins_pt": [5.0, 7.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
            "num_cols": 3,
            "num_rows": 2,
            "col_spacing": 4.5,
            "row_spacing": 6.0,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
    )
    result = audit_insert_transforms(data)
    assert result["insert_entity_type_counts"] == {"MINSERT": 1}
    assert result["transform_ready_count"] == 1
    assert result["transforms"][0]["array_metadata"] == {
        "num_cols": 3,
        "num_rows": 2,
        "col_spacing": 4.5,
        "row_spacing": 6.0,
    }
    assert result["transforms"][0]["array_expansion_performed"] is False
    assert result["transforms"][0]["array_transform_status"] == "ok"
    assert result["transforms"][0]["array_cell_count"] == 6
    assert len(result["transforms"][0]["array_cell_transform_preview"]) == 4
    assert result["transforms"][0]["array_cell_transform_preview"][1]["row"] == 0
    assert result["transforms"][0]["array_cell_transform_preview"][1]["column"] == 1


def test_minsert_missing_array_metadata_does_not_infer_cell_spacing():
    data = payload(
        {
            "entity": "MINSERT",
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
    )
    result = audit_insert_transforms(data)
    item = result["transforms"][0]
    assert item["array_transform_status"] == "missing_array_fields"
    assert "array_cell_transform_preview" not in item
    assert "array_cell_count" not in item


def test_diagnostic_storage_is_bounded_while_total_errors_are_counted():
    data = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [{"entity": "INSERT"} for _ in range(25)],
    }

    result = audit_insert_transforms(data, preview_limit=3)

    assert result["insert_count"] == 25
    assert result["transform_error_count"] == 25
    assert len(result["diagnostics"]) == 3
    assert result["diagnostics_truncated"] is True


@pytest.mark.parametrize(
    ("num_cols", "num_rows"),
    [(0, 2), (2, 0), (0, 0), (65_536, 1), (1, 65_536)],
)
def test_minsert_rejects_zero_or_out_of_range_array_dimensions(num_cols, num_rows):
    data = payload(
        {
            "entity": "MINSERT",
            "block_header": href("200"),
            "ins_pt": [0.0, 0.0, 0.0],
            "scale": [1.0, 1.0, 1.0],
            "rotation": 0.0,
            "num_cols": num_cols,
            "num_rows": num_rows,
            "col_spacing": 0.0,
            "row_spacing": 0.0,
        },
        {"base_pt": [0.0, 0.0, 0.0]},
    )

    result = audit_insert_transforms(data)
    item = result["transforms"][0]

    assert result["transform_ready_count"] == 1
    assert item["array_transform_status"] == "invalid_array_fields"
    assert "array_cell_count" not in item
    assert "array_cell_transform_preview" not in item
    assert "between 1 and 65535" in item["array_transform_error"]
