import json
import os
import sys

import pytest

from mehr_ai_studio import dwg_json_audit
from mehr_ai_studio.dwg_json_audit import audit_dwg_json_file, main


def test_audits_existing_realistic_libredwg_json_without_mutating_source(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {"$INSUNITS": 4},
        "OBJECTS": [
            {
                "entity": "LINE",
                "handle": [0, 1, 16],
                "layer": [5, 1, 20, 20],
                "start": [0.0, 0.0, 0.0],
                "end": [3.0, 4.0, 0.0],
            },
            {
                "entity": "LWPOLYLINE",
                "handle": [0, 1, 17],
                "points": [[0.0, 0.0], [5.0, 0.0], [5.0, 5.0]],
                "bulges": [0.0, 0.5],
                "flag": 512,
                "elevation": 0.0,
                "extrusion": [0.0, 0.0, 1.0],
                "num_points": 3,
                "num_bulges": 2,
            },
            {"object": "LAYER", "handle": [0, 1, 20], "name": "WALLS"},
        ],
    }
    source = tmp_path / "drawing.json"
    original = json.dumps(payload).encode("utf-8")
    source.write_bytes(original)

    report = audit_dwg_json_file(source)

    assert source.read_bytes() == original
    assert report["ok"] is True
    assert report["source"]["size_bytes"] == len(original)
    assert report["inventory"]["dwg_version"] == "AC1027"
    assert report["geometry_inventory"]["extracted_record_count"] == 2
    assert report["lwpolyline_bulge_status_counts"] == {
        "count_differs_from_vertices_unverified": 1,
    }
    assert report["supported_field_shapes"]["points"] == {"array:nested": 1}
    assert report["supported_field_shapes"]["handle"] == {"array:int": 2}
    assert len(report["geometry_previews"]) == 2
    assert report["handle_audit"]["unresolved_handle_reference_count"] == 0
    assert report["layer_audit"]["layer_record_count"] == 1
    assert report["layer_audit"]["resolved_entity_count"] == 1
    assert report["layer_audit"]["layer_entity_counts"] == {"WALLS": 1}
    assert "handle_references" not in report["handle_audit"]
    assert report["limitations"]
    assert "planar segments are derived only when vertex, bulge, and closed-flag metadata are complete" in report["limitations"][2]


def test_audit_rejects_missing_empty_invalid_and_bad_preview_limit(tmp_path):
    with pytest.raises(ValueError, match="existing file"):
        audit_dwg_json_file(tmp_path / "missing.json")

    empty = tmp_path / "empty.json"
    empty.write_bytes(b"")
    with pytest.raises(ValueError, match="empty"):
        audit_dwg_json_file(empty)

    invalid = tmp_path / "invalid.json"
    invalid.write_bytes(b"{broken")
    with pytest.raises(ValueError, match="valid UTF-8 JSON"):
        audit_dwg_json_file(invalid)

    valid = tmp_path / "valid.json"
    valid.write_text(json.dumps({
        "FILEHEADER": {}, "HEADER": {}, "OBJECTS": [],
    }), encoding="utf-8")
    with pytest.raises(ValueError, match="preview_limit"):
        audit_dwg_json_file(valid, preview_limit=21)


def test_audit_preview_limit_is_bounded(tmp_path):
    source = tmp_path / "many.json"
    source.write_text(json.dumps({
        "FILEHEADER": {}, "HEADER": {},
        "OBJECTS": [
            {"entity": "POINT", "x": index, "y": index}
            for index in range(10)
        ],
    }), encoding="utf-8")
    report = audit_dwg_json_file(source, preview_limit=2)
    assert len(report["geometry_previews"]) == 2
    assert report["geometry_inventory"]["extracted_record_count"] == 10
    assert report["geometry_inventory"]["record_preview_truncated"] is True



def test_audit_enforces_configured_input_size_cap(tmp_path, monkeypatch):
    source = tmp_path / "too-large.json"
    source.write_text(json.dumps({
        "FILEHEADER": {}, "HEADER": {}, "OBJECTS": [],
    }), encoding="utf-8")
    monkeypatch.setattr(dwg_json_audit, "MAX_JSON_AUDIT_BYTES", 1)
    with pytest.raises(ValueError, match="audit limit"):
        audit_dwg_json_file(source)



def test_audit_cli_writes_separate_report_and_prints_json(tmp_path, monkeypatch, capsys):
    source = tmp_path / "drawing.json"
    output = tmp_path / "audit-report.json"
    source.write_text(json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [{"entity": "POINT", "x": 1.0, "y": 2.0}],
    }), encoding="utf-8")
    monkeypatch.setattr(
        sys, "argv",
        ["mehr-ai-studio-dwg-json-audit", str(source), "--output", str(output)],
    )

    assert main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    printed = json.loads(capsys.readouterr().out)
    assert report["source"]["file_name"] == "drawing.json"
    assert printed["geometry_inventory"]["extracted_record_count"] == 1
    assert source.is_file()



def test_audit_detects_same_size_source_change_during_read(tmp_path, monkeypatch):
    source = tmp_path / "changing.json"
    original_bytes = json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [{"entity": "POINT", "x": 1.0, "y": 2.0}],
    }).encode("utf-8")
    source.write_bytes(original_bytes)
    real_fstat = os.fstat
    calls = 0

    def mutate_after_opened_stat(fd):
        nonlocal calls
        result = real_fstat(fd)
        if calls == 0:
            calls += 1
            source.write_bytes(original_bytes)
            current = source.stat()
            os.utime(
                source,
                ns=(current.st_atime_ns, current.st_mtime_ns + 1_000_000_000),
            )
        return result

    monkeypatch.setattr(dwg_json_audit.os, "fstat", mutate_after_opened_stat)

    with pytest.raises(ValueError, match="changed while it was being read"):
        audit_dwg_json_file(source)


def test_audit_rejects_file_growth_during_bounded_read(tmp_path, monkeypatch):
    source = tmp_path / "growing.json"
    source.write_text(json.dumps({
        "FILEHEADER": {}, "HEADER": {}, "OBJECTS": [],
    }), encoding="utf-8")
    monkeypatch.setattr(dwg_json_audit, "MAX_JSON_AUDIT_BYTES", 1024)
    real_fstat = os.fstat
    calls = 0

    def grow_after_opened_stat(fd):
        nonlocal calls
        result = real_fstat(fd)
        if calls == 0:
            calls += 1
            with source.open("ab") as stream:
                stream.write(b" " * 4096)
        return result

    monkeypatch.setattr(dwg_json_audit.os, "fstat", grow_after_opened_stat)

    with pytest.raises(ValueError, match="audit limit"):
        audit_dwg_json_file(source)



def test_audit_includes_block_insert_graph_topology_without_geometry_expansion(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 90],
                "entities": [[3, 1, 107, 107]],
            },
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 100],
                "entities": [[3, 1, 108, 108]],
            },
            {
                "entity": "INSERT",
                "handle": [0, 1, 107],
                "block_header": [4, 1, 100, 100],
            },
            {
                "entity": "INSERT",
                "handle": [0, 1, 108],
                "block_header": [4, 1, 90, 90],
            },
        ],
    }
    source = tmp_path / "nested-blocks.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)
    graph = report["block_insert_graph_audit"]

    assert graph["status"] == "ok"
    assert graph["block_header_count"] == 2
    assert graph["insert_count"] == 2
    assert graph["resolved_insert_target_count"] == 2
    assert graph["nested_insert_edge_count"] == 2
    assert graph["cycle_paths"] == [["5A", "64", "5A"]]
    assert graph["geometry_expansion_performed"] is False
    assert graph["transforms_applied"] is False
    assert graph["coordinate_space"] == "not_computed"



def test_audit_includes_insert_transform_matrices_without_expanding_geometry(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {
                "entity": "INSERT",
                "handle": [0, 1, 0x101],
                "block_header": [4, 1, 0x200, 0x200],
                "ins_pt": [10.0, 20.0, 3.0],
                "scale": [2.0, 3.0, 4.0],
                "rotation": 0.0,
                "extrusion": [0.0, 0.0, 1.0],
            },
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 0x200],
                "base_pt": [1.0, 2.0, 0.0],
            },
        ],
    }
    source = tmp_path / "insert-transform.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)
    transforms = report["insert_transform_audit"]

    assert transforms["insert_count"] == 1
    assert transforms["transform_ready_count"] == 1
    assert transforms["transform_error_count"] == 0
    assert transforms["geometry_expansion_performed"] is False
    assert transforms["transforms"][0]["matrix_4x4"] == [
        [2.0, 0.0, 0.0, 8.0],
        [0.0, 3.0, 0.0, 14.0],
        [0.0, 0.0, 4.0, 3.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    assert report["supported_field_shapes"]["ins_pt"] == {"array:float": 1}
    assert report["supported_field_shapes"]["base_pt"] == {"array:float": 1}



def test_audit_includes_composed_nested_insert_transform_paths(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "base_pt": [0.0, 0.0, 0.0], "entities": [[4, 1, 0x101, 0x101]]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": [4, 1, 0x200, 0x200], "ins_pt": [10.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "base_pt": [0.0, 0.0, 0.0], "entities": [[4, 1, 0x201, 0x201]]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": [4, 1, 0x300, 0x300], "ins_pt": [2.0, 0.0, 0.0],
             "scale": [1.0, 1.0, 1.0], "rotation": 0.0},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x300],
             "base_pt": [0.0, 0.0, 0.0], "entities": []},
        ],
    }
    source = tmp_path / "nested-transform-paths.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)
    nested = report["nested_insert_transform_audit"]

    assert nested["root_block_handles"] == ["100"]
    assert nested["nested_instance_count"] == 2
    assert nested["instances"][1]["block_path"] == ["100", "200", "300"]
    assert nested["instances"][1]["root_to_child_matrix_4x4"][0][3] == pytest.approx(12.0)
    assert nested["geometry_expansion_performed"] is False



@pytest.mark.parametrize("bad_type", [[], {}, ["LINE"], {"name": "LINE"}])
def test_field_shape_audit_ignores_malformed_unhashable_type_values(tmp_path, bad_type):
    source = tmp_path / "malformed-type.json"
    source.write_text(json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {"entity": bad_type, "handle": [0, 1, 16]},
            {"object": bad_type, "handle": [0, 1, 17]},
        ],
    }), encoding="utf-8")

    report = audit_dwg_json_file(source)

    assert report["ok"] is True
    assert report["supported_field_shapes"] == {}


@pytest.mark.parametrize(
    "raw_json, expected",
    [
        (
            b'{"FILEHEADER":{},"HEADER":{},"OBJECTS":[],"extra":NaN}',
            "non-standard JSON constant",
        ),
        (
            b'{"FILEHEADER":{},"HEADER":{},"OBJECTS":[],"HEADER":{}}',
            "duplicate JSON object key",
        ),
        (
            b'{"FILEHEADER":{},"HEADER":{},"OBJECTS":[{"entity":"POINT","x":Infinity}]}',
            "non-standard JSON constant",
        ),
    ],
)
def test_audit_rejects_nonstandard_constants_and_duplicate_keys(
    tmp_path, raw_json, expected
):
    source = tmp_path / "non-strict.json"
    source.write_bytes(raw_json)

    with pytest.raises(ValueError, match=expected):
        audit_dwg_json_file(source)


def test_audit_cli_refuses_to_overwrite_source_json(tmp_path, monkeypatch, capsys):
    source = tmp_path / "drawing.json"
    original = json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [{"entity": "POINT", "x": 1.0, "y": 2.0}],
    }).encode("utf-8")
    source.write_bytes(original)
    monkeypatch.setattr(
        sys, "argv",
        ["mehr-ai-studio-dwg-json-audit", str(source), "--output", str(source)],
    )

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert "must not overwrite" in capsys.readouterr().err
    assert source.read_bytes() == original


def test_audit_rejects_excessively_nested_json(tmp_path):
    source = tmp_path / "deeply-nested.json"
    nested = "[" * 1500 + "0" + "]" * 1500
    source.write_text(
        '{"FILEHEADER":{},"HEADER":{},"OBJECTS":[],"extra":' + nested + "}",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="strict validation"):
        audit_dwg_json_file(source)


def test_audit_bounds_geometry_previews_but_counts_all_records_and_bulges(tmp_path):
    objects = [
        {
            "entity": "LWPOLYLINE",
            "points": [[0.0, 0.0], [1.0, 0.0]],
            "bulges": [0.0, 0.0],
            "flag": 0,
        }
        for _ in range(40)
    ]
    objects.append({
        "entity": "LWPOLYLINE",
        "points": [[0.0, 0.0], [1.0, 0.0]],
    })
    source = tmp_path / "bounded-previews.json"
    source.write_text(json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": objects,
    }), encoding="utf-8")

    report = audit_dwg_json_file(source, preview_limit=3)

    assert report["geometry_inventory"]["extracted_record_count"] == 41
    assert report["geometry_inventory"]["record_preview_truncated"] is True
    assert len(report["geometry_previews"]) == 3
    assert report["lwpolyline_bulge_status_counts"] == {
        "count_matches_vertices": 40,
        "unavailable": 1,
    }



def test_field_shape_inventory_includes_unsupported_entity_types(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {
                "entity": "SPLINE",
                "control_points": [[0.0, 0.0, 0.0], [1.0, 2.0, 0.0]],
                "fit_points": [],
                "knots": [0.0, 0.5, 1.0],
                "weights": [1.0, 1.0],
                "degree": 3,
                "num_control_points": 2,
                "serializer_custom_spline_flag": "rational",
            },
            {
                "entity": "HATCH",
                "boundary_paths": [{"edges": []}],
                "normal": [0.0, 0.0, 1.0],
            },
        ],
    }
    source = tmp_path / "unsupported-shapes.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)

    assert report["geometry_inventory"]["unsupported_type_counts"] == {
        "HATCH": 1,
        "SPLINE": 1,
    }
    assert report["supported_field_shapes"]["control_points"] == {"array:nested": 1}
    assert report["supported_field_shapes"]["knots"] == {"array:float": 1}
    assert report["supported_field_shapes"]["boundary_paths"] == {"array:objects": 1}
    assert report["supported_field_shapes"]["normal"] == {"array:float": 1}
    assert report["supported_field_shapes"]["serializer_custom_spline_flag"] == {
        "str": 1,
    }



def test_field_shape_inventory_reports_mixed_array_element_types(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {
                "entity": "SPLINE",
                "control_points": [[0.0, 0.0, 0.0], "malformed-point"],
                "weights": [1.0, "unknown"],
                "fit_points": [None, []],
            },
        ],
    }
    source = tmp_path / "mixed-array-shapes.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)
    shapes = report["supported_field_shapes"]

    assert shapes["control_points"] == {"array:mixed[nested,str]": 1}
    assert shapes["weights"] == {"array:mixed[float,str]": 1}
    assert shapes["fit_points"] == {"array:mixed[nested,null]": 1}



def test_field_shape_inventory_caps_dynamic_field_names(tmp_path):
    record = {"entity": "CUSTOM_ENTITY"}
    record.update({f"custom_field_{index:04d}": index for index in range(600)})
    source = tmp_path / "many-field-names.json"
    source.write_text(json.dumps({
        "FILEHEADER": {}, "HEADER": {}, "OBJECTS": [record],
    }), encoding="utf-8")

    report = audit_dwg_json_file(source)

    assert len(report["supported_field_shapes"]) <= 512
    assert report["omitted_field_shape_name_occurrences"] > 0



def test_audit_cli_refuses_hard_link_output_to_source(tmp_path, monkeypatch, capsys):
    source = tmp_path / "drawing.json"
    original = json.dumps({
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [{"entity": "POINT", "x": 1.0, "y": 2.0}],
    }).encode("utf-8")
    source.write_bytes(original)
    hard_link = tmp_path / "report.json"
    try:
        os.link(source, hard_link)
    except OSError as exc:
        pytest.skip(f"hard links are unavailable on this filesystem: {exc}")

    monkeypatch.setattr(
        sys, "argv",
        ["mehr-ai-studio-dwg-json-audit", str(source), "--output", str(hard_link)],
    )

    with pytest.raises(SystemExit) as exc:
        main()

    assert exc.value.code == 2
    assert "must not overwrite" in capsys.readouterr().err
    assert source.read_bytes() == original
    assert hard_link.read_bytes() == original


def test_audit_accepts_preserved_libredwg_subclass_chain(tmp_path):
    source = tmp_path / "subclass-chain.json"
    source.write_text(
        '{"FILEHEADER":{},"HEADER":{},"OBJECTS":[{"entity":"CIRCLE",'
        '"_subclass":"AcDbEntity","_subclass":"AcDbCircle",'
        '"center":[1,2,0],"radius":3}]}',
        encoding="utf-8",
    )
    report = audit_dwg_json_file(source)
    assert report["ok"] is True
    assert report["geometry_inventory"]["extracted_record_count"] == 1


def test_audit_still_rejects_unexpected_duplicate_keys(tmp_path):
    source = tmp_path / "duplicate-key.json"
    source.write_text(
        '{"FILEHEADER":{},"HEADER":{},"OBJECTS":[],"HEADER":{}}',
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="duplicate JSON object key"):
        audit_dwg_json_file(source)


def test_audit_exports_resolved_per_block_member_handle_inventory(tmp_path):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {},
        "OBJECTS": [
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 0x100],
                "name": "WALL_BLOCK",
                "entities": [[3, 1, 0x201, 0x201], [3, 1, 0x202, 0x202]],
            },
            {"entity": "LINE", "handle": [0, 1, 0x201]},
            {"entity": "CIRCLE", "handle": [0, 1, 0x202]},
        ],
    }
    source = tmp_path / "block-membership.json"
    source.write_text(json.dumps(payload), encoding="utf-8")

    report = audit_dwg_json_file(source)
    graph = report["block_insert_graph_audit"]
    inventory = graph["block_membership_inventory"]

    assert graph["status"] == "ok"
    assert len(inventory) == 1
    assert inventory[0]["block_handle"] == "100"
    assert inventory[0]["block_name"] == "WALL_BLOCK"
    assert inventory[0]["member_handle_inventory"] == ["201", "202"]
    assert inventory[0]["unique_resolved_member_handle_count"] == 2
    assert inventory[0]["member_type_counts"] == {"CIRCLE": 1, "LINE": 1}
    assert inventory[0]["inventory_status"] == "ok"
