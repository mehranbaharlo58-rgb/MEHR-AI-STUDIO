import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from mehr_ai_studio import dwg_intake


def _source(path: Path) -> Path:
    path.write_bytes(b"AC1027-test-dwg")
    return path


def _libredwg_json():
    # Mirrors LibreDWG's JSON writer envelope: FILEHEADER, HEADER, CLASSES,
    # OBJECTS, plus version-dependent optional sections.
    return {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {"$INSUNITS": 4, "$MEASUREMENT": 1},
        "CLASSES": [{"dxfname": "ACDBPLACEHOLDER"}],
        "OBJECTS": [
            {"entity": "LINE", "type": 19, "handle": [0, 1, 16],
             "start": [0.0, 0.0, 0.0], "end": [3.0, 4.0, 0.0]},
            {"entity": "LWPOLYLINE", "type": 23, "handle": [0, 1, 17],
             "points": [[0.0, 0.0], [3.0, 0.0]], "bulges": [0.0, 0.0]},
            {"entity": "INSERT", "type": 7, "handle": [0, 1, 18]},
            {"object": "LAYER", "type": 1, "handle": [0, 1, 19]},
        ],
    }


def test_runs_libredwg_and_returns_structural_inventory(tmp_path, monkeypatch):
    source = _source(tmp_path / "sample.dwg")
    calls = []

    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")

    def fake_run(command, **kwargs):
        calls.append((command, kwargs))
        output = Path(command[command.index("-o") + 1])
        output.write_text(json.dumps(_libredwg_json()), encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dwg_intake.subprocess, "run", fake_run)

    result = dwg_intake.analyze_dwg_file(source)

    assert result["ok"] is True
    assert result["analysis_type"] == "dwg_native_parser_intake"
    assert result["status"] == "json_structure_validated"
    assert result["inventory"]["dwg_version"] == "AC1027"
    assert result["inventory"]["object_record_count"] == 4
    assert result["inventory"]["entity_record_count"] == 3
    assert result["inventory"]["object_record_kind_count"] == 1
    assert result["inventory"]["unclassified_record_count"] == 0
    assert result["inventory"]["records_missing_symbolic_type_count"] == 0
    assert result["inventory"]["declared_insunits_raw"] == 4
    assert result["inventory"]["declared_insunits_name"] == "millimeters"
    assert result["inventory"]["declared_insunits_status"] == "declared_not_verified"
    assert result["inventory"]["explicit_type_counts"] == {
        "INSERT": 1,
        "LINE": 1,
        "LWPOLYLINE": 1,
        "LAYER": 1,
    }
    assert result["inventory"]["entity_handle_inventory"] == ["10", "11", "12"]
    assert result["inventory"]["entity_handle_count"] == 3
    assert result["inventory"]["entity_handle_inventory_truncated"] is False
    assert result["geometry_inventory"]["extracted_record_count"] == 2
    assert result["geometry_inventory"]["record_preview_limit"] == 5
    assert result["geometry_inventory"]["record_preview_truncated"] is False
    assert result["geometry_inventory"]["extracted_type_counts"] == {
        "LINE": 1, "LWPOLYLINE": 1,
    }
    assert result["geometry_inventory"]["transforms_applied"] is False
    assert result["geometry_inventory"]["quantity_calculations_performed"] is False
    assert len(result["geometry_inventory"]["preview_records"]) == 2
    assert result["engineering_readiness"]["boq_available"] is False
    assert result["engineering_readiness"]["source_entity_completeness_verified"] is False
    assert calls[0][1]["shell"] is False
    assert calls[0][1]["stdin"] is dwg_intake.subprocess.DEVNULL
    assert calls[0][1]["stdout"] is dwg_intake.subprocess.DEVNULL
    assert calls[0][1]["stderr"] is dwg_intake.subprocess.DEVNULL
    assert "capture_output" not in calls[0][1]
    assert calls[0][1]["timeout"] == 60
    assert calls[0][0][1:4] == ["--format", "JSON", "-o"]
    staged_input = Path(calls[0][0][-1])
    assert staged_input.name == "source.dwg"
    assert staged_input.parent.name.startswith("mehr-dwg-")
    assert not staged_input.exists()  # temporary staged copy is removed after parsing


def test_rejects_non_dwg_and_missing_binary(tmp_path, monkeypatch):
    source = tmp_path / "drawing.dxf"
    source.write_bytes(b"not dwg")
    with pytest.raises(dwg_intake.DWGAnalysisError, match="Only .dwg"):
        dwg_intake.analyze_dwg_file(source)

    dwg = _source(tmp_path / "drawing.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: None)
    with pytest.raises(dwg_intake.DWGAnalysisError, match="not found"):
        dwg_intake.analyze_dwg_file(dwg)


def test_rejects_parser_failure_and_malformed_json(tmp_path, monkeypatch):
    source = _source(tmp_path / "drawing.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")

    monkeypatch.setattr(
        dwg_intake.subprocess,
        "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=2, stdout="", stderr="failure"),
    )
    with pytest.raises(dwg_intake.DWGAnalysisError, match="exit code 2"):
        dwg_intake.analyze_dwg_file(source)

    def malformed(command, **_kwargs):
        Path(command[command.index("-o") + 1]).write_text("{broken", encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dwg_intake.subprocess, "run", malformed)
    with pytest.raises(dwg_intake.DWGAnalysisError, match="valid UTF-8 JSON"):
        dwg_intake.analyze_dwg_file(source)


@pytest.mark.parametrize(
    "payload, message",
    [
        ([], "root must be an object"),
        ({"HEADER": {}, "OBJECTS": []}, "missing required sections"),
        ({"FILEHEADER": [], "HEADER": {}, "OBJECTS": []}, "FILEHEADER section"),
        ({"FILEHEADER": {}, "HEADER": {}, "OBJECTS": {}}, "OBJECTS section"),
        (
            {"FILEHEADER": {}, "HEADER": {}, "OBJECTS": [], "CLASSES": {}},
            "CLASSES section",
        ),
    ],
)
def test_rejects_invalid_libredwg_json_envelopes(payload, message):
    with pytest.raises(dwg_intake.DWGAnalysisError, match=message):
        dwg_intake._summarize_json(payload)


def test_rejects_empty_oversized_and_timed_out_inputs(tmp_path, monkeypatch):
    empty = tmp_path / "empty.dwg"
    empty.write_bytes(b"")
    with pytest.raises(dwg_intake.DWGAnalysisError, match="empty"):
        dwg_intake.analyze_dwg_file(empty)

    source = _source(tmp_path / "large.dwg")
    with pytest.raises(dwg_intake.DWGAnalysisError, match="intake limit"):
        dwg_intake.analyze_dwg_file(source, max_bytes=2)

    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")

    def timeout(*_args, **_kwargs):
        raise dwg_intake.subprocess.TimeoutExpired("dwgread", 1)

    monkeypatch.setattr(dwg_intake.subprocess, "run", timeout)
    with pytest.raises(dwg_intake.DWGAnalysisError, match="time limit"):
        dwg_intake.analyze_dwg_file(source, timeout_seconds=1)



def test_rejects_source_changed_during_staging(tmp_path, monkeypatch):
    source = _source(tmp_path / "changing.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")
    real_copyfile = dwg_intake.shutil.copyfile
    original_stat = source.stat()

    def copy_then_mutate(src, dst):
        result = real_copyfile(src, dst)
        source.write_bytes(b"BC1027-test-dwg")  # same size; restore mtime to exercise ctime/inode checks
        dwg_intake.os.utime(
            source, ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns),
        )
        return result

    monkeypatch.setattr(dwg_intake.shutil, "copyfile", copy_then_mutate)
    with pytest.raises(dwg_intake.DWGAnalysisError, match="changed while"):
        dwg_intake.analyze_dwg_file(source)



@pytest.mark.parametrize(
    "raw_value, expected_name",
    [
        (0, "unitless"), (1, "inches"), (4, "millimeters"),
        (6, "meters"), (21, "us_survey_feet"), (24, "us_survey_miles"),
    ],
)
def test_maps_declared_insunits_without_claiming_verified_units(raw_value, expected_name):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {"$INSUNITS": raw_value},
        "OBJECTS": [],
    }
    result = dwg_intake._summarize_json(payload)
    assert result["declared_insunits_raw"] == raw_value
    assert result["declared_insunits_name"] == expected_name
    assert result["declared_insunits_status"] == "declared_not_verified"


@pytest.mark.parametrize("raw_value", [None, "6", True, [6], 25, -1])
def test_preserves_unknown_insunits_without_guessing(raw_value):
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "HEADER": {"$INSUNITS": raw_value},
        "OBJECTS": [],
    }
    result = dwg_intake._summarize_json(payload)
    assert result["declared_insunits_raw"] == raw_value
    assert result["declared_insunits_name"] is None
    assert result["declared_insunits_status"] == "unknown_or_unavailable"


def test_reports_proxy_unknown_and_duplicate_handle_anomalies():
    payload = {
        "FILEHEADER": {"version": "AC1032"},
        "HEADER": {"$INSUNITS": 6},
        "OBJECTS": [
            {"entity": "LINE", "type": 19, "handle": [0, 1, 161]},
            {"entity": "PROXY_ENTITY", "type": 498, "handle": [0, 1, 162]},
            {"object": "PROXY_OBJECT", "type": 499, "handle": [0, 1, 163]},
            {"entity": "UNKNOWN_ENT", "type": 500, "handle": [0, 1, 161]},
            {"type": 777, "handle": [0, 1, 164]},
            None,
        ],
    }

    result = dwg_intake._summarize_json(payload)

    assert result["object_record_count"] == 6
    assert result["malformed_object_record_count"] == 1
    assert result["entity_record_count"] == 3
    assert result["object_record_kind_count"] == 1
    assert result["unclassified_record_count"] == 1
    assert result["records_missing_symbolic_type_count"] == 1
    assert result["proxy_record_count"] == 2
    assert result["unknown_record_count"] == 1
    assert result["duplicate_handle_count"] == 1
    assert result["declared_insunits_raw"] == 6


@pytest.mark.parametrize(
    "raw_json, detail",
    [
        (
            '{"FILEHEADER":{"version":"AC1027"},"HEADER":{},"OBJECTS":[],"x":NaN}',
            "non-standard JSON constant",
        ),
        (
            '{"FILEHEADER":{"version":"AC1027"},"HEADER":{},"OBJECTS":[],"HEADER":{}}',
            "duplicate JSON object key",
        ),
    ],
)
def test_rejects_non_strict_libredwg_json_output(
    tmp_path, monkeypatch, raw_json, detail
):
    source = _source(tmp_path / "strict-json.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")

    def emit_non_strict(command, **_kwargs):
        Path(command[command.index("-o") + 1]).write_text(raw_json, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dwg_intake.subprocess, "run", emit_non_strict)
    with pytest.raises(dwg_intake.DWGAnalysisError, match=detail):
        dwg_intake.analyze_dwg_file(source)


def test_rejects_excessively_nested_libredwg_json(tmp_path, monkeypatch):
    source = _source(tmp_path / "nested-json.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")
    nested = "[" * 1500 + "0" + "]" * 1500
    raw_json = (
        '{"FILEHEADER":{"version":"AC1027"},"HEADER":{},"OBJECTS":[],"extra":'
        + nested
        + "}"
    )

    def emit_deep_json(command, **_kwargs):
        Path(command[command.index("-o") + 1]).write_text(raw_json, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dwg_intake.subprocess, "run", emit_deep_json)
    with pytest.raises(dwg_intake.DWGAnalysisError, match="strict JSON validation"):
        dwg_intake.analyze_dwg_file(source)


def test_native_dwg_intake_cli_writes_json_receipt(tmp_path, monkeypatch, capsys):
    source = _source(tmp_path / "drawing.dwg")
    output = tmp_path / "drawing.intake.json"
    monkeypatch.setattr(
        "sys.argv",
        ["mehr-ai-studio-dwg-intake", str(source), "--output", str(output)],
    )
    monkeypatch.setattr(
        dwg_intake,
        "analyze_dwg_file",
        lambda path: {"ok": True, "source": {"file_name": Path(path).name}},
    )

    assert dwg_intake.main() == 0
    report = json.loads(output.read_text(encoding="utf-8"))
    assert report["ok"] is True
    assert report["source"]["file_name"] == source.name
    assert json.loads(capsys.readouterr().out)["ok"] is True


def test_native_dwg_intake_cli_refuses_to_overwrite_source(tmp_path, monkeypatch):
    source = _source(tmp_path / "drawing.dwg")
    original = source.read_bytes()
    monkeypatch.setattr(
        "sys.argv",
        ["mehr-ai-studio-dwg-intake", str(source), "--output", str(source)],
    )
    monkeypatch.setattr(
        dwg_intake,
        "analyze_dwg_file",
        lambda _path: {"ok": True},
    )

    with pytest.raises(SystemExit) as exc:
        dwg_intake.main()

    assert exc.value.code == 2
    assert source.read_bytes() == original


def test_preserves_known_libredwg_subclass_chain_without_losing_values(
    tmp_path, monkeypatch
):
    source = _source(tmp_path / "subclass-chain.dwg")
    monkeypatch.setattr(dwg_intake.shutil, "which", lambda _name: "/usr/bin/dwgread")
    raw = (
        '{"FILEHEADER":{"version":"AC1027"},"HEADER":{},'
        '"OBJECTS":[{"entity":"CIRCLE","_subclass":"AcDbEntity",'
        '"_subclass":"AcDbCircle","center":[1,2,0],"radius":3}]}'
    )

    def emit(command, **_kwargs):
        Path(command[command.index("-o") + 1]).write_text(raw, encoding="utf-8")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(dwg_intake.subprocess, "run", emit)
    result = dwg_intake.analyze_dwg_file(source)

    assert result["ok"] is True
    assert result["geometry_inventory"]["extracted_record_count"] == 1
    parsed = json.loads(raw, object_pairs_hook=dwg_intake._libredwg_object_pairs)
    assert parsed["OBJECTS"][0]["_subclass"] == ["AcDbEntity", "AcDbCircle"]


@pytest.mark.parametrize(
    "raw, expected",
    [
        ('{"_subclass":"AcDbEntity","_subclass":"AcDbCircle"}', ["AcDbEntity", "AcDbCircle"]),
        ('{"_subclass":"AcDbEntity","_subclass":"NotACadClass"}', "unsupported subclass chain"),
        ('{"_subclass":"AcDbEntity","_subclass":"AcDbCircle","_subclass":"AcDbLine"}', "duplicate JSON object key"),
        ('{"name":"a","name":"b"}', "duplicate JSON object key"),
    ],
)
def test_libredwg_pair_hook_only_accepts_known_subclass_duplicate(raw, expected):
    if isinstance(expected, list):
        parsed = json.loads(raw, object_pairs_hook=dwg_intake._libredwg_object_pairs)
        assert parsed["_subclass"] == expected
    else:
        with pytest.raises(ValueError, match=expected):
            json.loads(raw, object_pairs_hook=dwg_intake._libredwg_object_pairs)
