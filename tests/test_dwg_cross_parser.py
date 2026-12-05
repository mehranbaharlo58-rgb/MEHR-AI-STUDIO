import pytest

from mehr_ai_studio.dwg_cross_parser import compare_parser_inventories


SHA = "a" * 64


def _reports(libredwg_counts=None, acadsharp_counts=None, *, left_sha=SHA, right_sha=SHA):
    return (
        {
            "ok": True,
            "audit_type": "existing_libredwg_json_export",
            "source": {"sha256": left_sha},
            "inventory": {"explicit_type_counts": libredwg_counts or {}},
        },
        {
            "schema": "mehr-acadsharp-probe-v1",
            "parserVersion": "3.8.67.0",
            "source": {"sha256": right_sha},
            "blocks": [
                {"name": "*Model_Space", "entityTypeCounts": acadsharp_counts or {}},
            ],
        },
    )


def test_cross_parser_comparison_matches_common_type_names_and_case():
    left, right = _reports(
        {"LINE": 2, "CIRCLE": 1, "LWPOLYLINE": 3},
        {"Line": 2, "Circle": 1, "LwPolyline": 3},
    )

    report = compare_parser_inventories(left, right)

    assert report["ok"] is True
    assert report["source"]["identity_verified"] is True
    assert report["summary"]["counts_match"] is True
    assert report["summary"]["matching_entity_type_count"] == 3
    assert report["summary"]["mismatching_entity_type_count"] == 0


def test_cross_parser_comparison_reports_count_differences_and_one_sided_types():
    left, right = _reports(
        {"LINE": 4, "TEXT": 1},
        {"Line": 3, "Circle": 2},
    )

    report = compare_parser_inventories(left, right)

    assert report["summary"]["counts_match"] is False
    assert report["summary"]["libredwg_only_entity_types"] == ["TEXT"]
    assert report["summary"]["acadsharp_only_entity_types"] == ["CIRCLE"]
    by_type = {item["entity_type"]: item for item in report["entity_type_counts"]}
    assert by_type["LINE"]["delta_acadsharp_minus_libredwg"] == -1
    assert by_type["CIRCLE"]["status"] == "mismatch"


def test_cross_parser_comparison_rejects_different_source_files():
    left, right = _reports(left_sha=SHA, right_sha="b" * 64)

    with pytest.raises(ValueError, match="different source DWG"):
        compare_parser_inventories(left, right)


@pytest.mark.parametrize("bad_count", [True, -1, "2", 1.5])
def test_cross_parser_comparison_rejects_invalid_counts(bad_count):
    left, right = _reports({"LINE": bad_count}, {"Line": 1})

    with pytest.raises(ValueError, match="count"):
        compare_parser_inventories(left, right)


def test_cross_parser_comparison_rejects_unknown_report_schema():
    left, right = _reports()
    right["schema"] = "unknown"

    with pytest.raises(ValueError, match="schema"):
        compare_parser_inventories(left, right)


def test_cross_parser_comparison_rejects_invalid_source_hash():
    left, right = _reports(left_sha="not-a-hash")

    with pytest.raises(ValueError, match="SHA-256"):
        compare_parser_inventories(left, right)
