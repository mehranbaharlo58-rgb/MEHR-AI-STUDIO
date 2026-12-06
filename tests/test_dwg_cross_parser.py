from pathlib import Path

import pytest

import mehr_ai_studio.dwg_cross_parser as cross_parser
from mehr_ai_studio.dwg_cross_parser import compare_parser_inventories

SHA = "a" * 64


def _reports(libredwg_count=5, acadsharp_count=5, *, left_sha=SHA, right_sha=SHA):
    return (
        {
            "ok": True,
            "audit_type": "existing_libredwg_json_export",
            "source": {"sha256": "c" * 64},
            "original_dwg": {"sha256": left_sha},
            "inventory": {"entity_record_count": libredwg_count},
        },
        {
            "schema": "mehr-acadsharp-probe-v1",
            "parserVersion": "3.8.67.0",
            "source": {"sha256": right_sha},
            "blockEntityOccurrenceCount": acadsharp_count,
        },
    )


def test_cross_parser_comparison_matches_total_entity_counts():
    left, right = _reports()

    report = compare_parser_inventories(left, right)

    assert report["ok"] is True
    assert report["source"]["identity_verified"] is True
    assert report["source"]["dwg_sha256"] == SHA
    assert report["source"]["libredwg_json_sha256"] == "c" * 64
    assert report["summary"]["counts_match"] is True
    assert report["summary"]["libredwg_entity_count"] == 5
    assert report["summary"]["acadsharp_entity_occurrence_count"] == 5
    assert report["summary"]["delta_acadsharp_minus_libredwg"] == 0


def test_cross_parser_comparison_reports_total_count_difference():
    left, right = _reports(7, 5)

    report = compare_parser_inventories(left, right)

    assert report["summary"]["counts_match"] is False
    assert report["summary"]["delta_acadsharp_minus_libredwg"] == -2


def test_cross_parser_comparison_rejects_different_source_files():
    left, right = _reports(left_sha=SHA, right_sha="b" * 64)

    with pytest.raises(ValueError, match="different source DWG"):
        compare_parser_inventories(left, right)


@pytest.mark.parametrize("bad_count", [True, -1, "2", 1.5, None])
def test_cross_parser_comparison_rejects_invalid_counts(bad_count):
    left, right = _reports(bad_count, 1)

    with pytest.raises(ValueError, match="non-negative integer"):
        compare_parser_inventories(left, right)


def test_cross_parser_comparison_rejects_unknown_report_schema():
    left, right = _reports()
    right["schema"] = "unknown"

    with pytest.raises(ValueError, match="schema"):
        compare_parser_inventories(left, right)


def test_cross_parser_comparison_accepts_current_acadsharp_v2_schema():
    left, right = _reports()
    right["schema"] = "mehr-acadsharp-probe-v2"

    report = compare_parser_inventories(left, right)

    assert report["ok"] is True
    assert report["summary"]["counts_match"] is True


def test_cross_parser_comparison_rejects_invalid_source_hash():
    left, right = _reports(left_sha="not-a-hash")

    with pytest.raises(ValueError, match="SHA-256"):
        compare_parser_inventories(left, right)


def test_cross_parser_comparison_rejects_unverified_libredwg_report():
    left, right = _reports()
    left["ok"] = False

    with pytest.raises(ValueError, match="not marked ok"):
        compare_parser_inventories(left, right)



def test_cross_parser_comparison_requires_original_dwg_fingerprint():
    left, right = _reports()
    left.pop("original_dwg")

    with pytest.raises(ValueError, match="LibreDWG report is missing a valid source SHA-256"):
        compare_parser_inventories(left, right)


def test_cross_parser_report_loader_rechecks_size_after_read(tmp_path, monkeypatch):
    report_path = tmp_path / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cross_parser, "MAX_REPORT_BYTES", 7)
    original_read_bytes = Path.read_bytes

    def oversized_read(path):
        if path == report_path:
            return b'{"x": 1}'
        return original_read_bytes(path)

    monkeypatch.setattr(Path, "read_bytes", oversized_read)

    with pytest.raises(ValueError, match="exceeds"):
        cross_parser._load_report(report_path)


def test_cross_parser_report_loader_rejects_file_changed_during_read(tmp_path, monkeypatch):
    report_path = tmp_path / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    original_read_bytes = Path.read_bytes

    def mutating_read(path):
        data = original_read_bytes(path)
        if path == report_path:
            path.write_text("{} ", encoding="utf-8")
        return data

    monkeypatch.setattr(Path, "read_bytes", mutating_read)

    with pytest.raises(ValueError, match="changed while being read"):
        cross_parser._load_report(report_path)
