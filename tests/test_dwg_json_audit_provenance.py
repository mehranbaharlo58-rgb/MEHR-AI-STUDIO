import hashlib
import json
import sys

from mehr_ai_studio.dwg_json_audit import main


def test_audit_cli_records_original_dwg_sha256_for_cross_parser_identity(
    tmp_path, monkeypatch, capsys
):
    source_json = tmp_path / "libredwg-export.json"
    source_dwg = tmp_path / "drawing.dwg"
    output = tmp_path / "audit-report.json"
    source_json.write_text(
        json.dumps({"FILEHEADER": {}, "HEADER": {}, "OBJECTS": []}),
        encoding="utf-8",
    )
    dwg_bytes = b"synthetic-dwg-fingerprint-fixture"
    source_dwg.write_bytes(dwg_bytes)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mehr-ai-studio-dwg-json-audit",
            str(source_json),
            "--source-dwg",
            str(source_dwg),
            "--output",
            str(output),
        ],
    )

    assert main() == 0

    report = json.loads(output.read_text(encoding="utf-8"))
    json.loads(capsys.readouterr().out)
    assert report["source"]["sha256"] == hashlib.sha256(
        source_json.read_bytes()
    ).hexdigest()
    assert report["original_dwg"]["sha256"] == hashlib.sha256(dwg_bytes).hexdigest()
    assert report["original_dwg"]["file_name"] == "drawing.dwg"
    assert report["original_dwg"]["identity_source"] == "operator_supplied_source_dwg_path"


def test_audit_cli_rejects_non_dwg_source_fingerprint_path(
    tmp_path, monkeypatch, capsys
):
    source_json = tmp_path / "libredwg-export.json"
    not_dwg = tmp_path / "source.bin"
    source_json.write_text(
        json.dumps({"FILEHEADER": {}, "HEADER": {}, "OBJECTS": []}),
        encoding="utf-8",
    )
    not_dwg.write_bytes(b"not-a-dwg")
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mehr-ai-studio-dwg-json-audit",
            str(source_json),
            "--source-dwg",
            str(not_dwg),
        ],
    )

    try:
        main()
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("non-DWG source fingerprint path was accepted")
    assert "must use the .dwg extension" in capsys.readouterr().err


def test_audit_cli_refuses_to_overwrite_original_dwg(tmp_path, monkeypatch, capsys):
    source_json = tmp_path / "libredwg-export.json"
    source_dwg = tmp_path / "drawing.dwg"
    original_dwg = b"preserve-original-dwg-bytes"
    source_json.write_text(
        json.dumps({"FILEHEADER": {}, "HEADER": {}, "OBJECTS": []}),
        encoding="utf-8",
    )
    source_dwg.write_bytes(original_dwg)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "mehr-ai-studio-dwg-json-audit",
            str(source_json),
            "--source-dwg",
            str(source_dwg),
            "--output",
            str(source_dwg),
        ],
    )

    try:
        main()
    except SystemExit as exc:
        assert exc.code == 2
    else:
        raise AssertionError("audit output overwrote the original DWG")

    assert "must not overwrite" in capsys.readouterr().err
    assert source_dwg.read_bytes() == original_dwg
