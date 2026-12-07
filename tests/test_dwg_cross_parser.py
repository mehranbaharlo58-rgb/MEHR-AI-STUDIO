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
            "inventory": {"entity_record_count": libredwg_count, "explicit_type_counts": {"LINE": 2, "LWPOLYLINE": 3}, "entity_handle_inventory": ["A", "B", "C"]},
        },
        {
            "schema": "mehr-acadsharp-probe-v1",
            "parserVersion": "3.8.67.0",
            "source": {"sha256": right_sha},
            "blockEntityOccurrenceCount": acadsharp_count,
            "entityTypeCounts": {"Line": 2, "LwPolyline": 3},
            "entityHandleInventory": ["A", "B", "D"],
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


def test_cross_parser_report_loader_uses_bounded_read_and_detects_growth(
    tmp_path, monkeypatch
):
    report_path = tmp_path / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    monkeypatch.setattr(cross_parser, "MAX_REPORT_BYTES", 7)
    original_open = Path.open
    requested_sizes = []

    class GrowingReader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            requested_sizes.append(size)
            data = self.stream.read(size)
            with original_open(report_path, "ab") as append_stream:
                append_stream.write(b"12345678")
            return data

    def growing_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        return GrowingReader(stream) if path == report_path else stream

    monkeypatch.setattr(Path, "open", growing_open)

    with pytest.raises(ValueError, match="changed while being read"):
        cross_parser._load_report(report_path)

    assert requested_sizes == [8]


def test_cross_parser_report_loader_rejects_same_size_mutation_during_read(
    tmp_path, monkeypatch
):
    report_path = tmp_path / "report.json"
    report_path.write_text("{}", encoding="utf-8")
    original_open = Path.open

    class MutatingReader:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size=-1):
            data = self.stream.read(size)
            with original_open(report_path, "wb") as replacement_stream:
                replacement_stream.write(b"[]")
            return data

    def mutating_open(path, *args, **kwargs):
        stream = original_open(path, *args, **kwargs)
        return MutatingReader(stream) if path == report_path else stream

    monkeypatch.setattr(Path, "open", mutating_open)

    with pytest.raises(ValueError, match="changed while being read"):
        cross_parser._load_report(report_path)


def test_cross_parser_type_inventory_is_diagnostic_and_keeps_raw_labels():
    left, right = _reports()
    diagnostic = compare_parser_inventories(left, right)["type_inventory_diagnostic"]
    assert diagnostic["libredwg_raw_type_counts"] == {"LINE": 2, "LWPOLYLINE": 3}
    assert diagnostic["acadsharp_raw_type_counts"] == {"Line": 2, "LwPolyline": 3}
    assert diagnostic["exact_label_overlap"] == []
    assert diagnostic["libredwg_only_labels"] == ["LINE", "LWPOLYLINE"]
    assert diagnostic["acadsharp_only_labels"] == ["Line", "LwPolyline"]
    assert diagnostic["counts_compared"] is False


@pytest.mark.parametrize("counts, message", [
    ({"LINE": True}, "non-negative integer"),
    ({"LINE": -1}, "non-negative integer"),
    ({"": 1}, "non-empty strings"),
    ([], "must be an object"),
])
def test_cross_parser_type_inventory_rejects_malformed_counts(counts, message):
    left, right = _reports()
    right["entityTypeCounts"] = counts
    with pytest.raises((ValueError, TypeError), match=message):
        compare_parser_inventories(left, right)


def test_cross_parser_handle_inventory_reports_exact_raw_overlap():
    left, right = _reports()
    diagnostic = compare_parser_inventories(left, right)["handle_inventory_diagnostic"]
    assert diagnostic["libredwg_unique_handle_count"] == 3
    assert diagnostic["acadsharp_unique_handle_count"] == 3
    assert diagnostic["exact_handle_overlap_count"] == 2
    assert diagnostic["libredwg_only_handles"] == ["C"]
    assert diagnostic["acadsharp_only_handles"] == ["D"]
    assert diagnostic["full_handle_sets_match"] is False
    assert diagnostic["counts_compared"] is False


@pytest.mark.parametrize("handles, message", [
    ("A", "must be an array"),
    ([1], "non-empty strings"),
    (["A", "A"], "must not contain duplicates"),
])
def test_cross_parser_handle_inventory_rejects_malformed_values(handles, message):
    left, right = _reports()
    right["entityHandleInventory"] = handles
    with pytest.raises((ValueError, TypeError), match=message):
        compare_parser_inventories(left, right)


def test_cross_parser_truncated_handle_inventory_is_not_claimed_as_full_match():
    left, right = _reports()
    left["inventory"]["entity_handle_inventory_truncated"] = True
    left["inventory"]["entity_handle_count"] = 100_001
    diagnostic = compare_parser_inventories(left, right)["handle_inventory_diagnostic"]
    assert diagnostic["inventory_complete"] is False
    assert diagnostic["libredwg_inventory_truncated"] is True
    assert diagnostic["full_handle_sets_match"] is None
    assert diagnostic["libredwg_unique_handle_count"] == 100_001


def test_legacy_reports_without_optional_inventories_are_marked_unavailable():
    left, right = _reports()
    left["inventory"].pop("entity_handle_inventory")
    left["inventory"].pop("entity_handle_count", None)
    right.pop("entityHandleInventory")
    right.pop("entityHandleCount", None)
    right.pop("entityTypeCounts")
    report = compare_parser_inventories(left, right)
    handles = report["handle_inventory_diagnostic"]
    types = report["type_inventory_diagnostic"]
    assert handles["libredwg_inventory_available"] is False
    assert handles["acadsharp_inventory_available"] is False
    assert handles["inventory_complete"] is False
    assert handles["exact_handle_overlap_count"] is None
    assert handles["full_handle_sets_match"] is None
    assert types["acadsharp_inventory_available"] is False


def test_cross_parser_compares_per_block_member_handles_by_exact_unique_name():
    left, right = _reports()
    left["block_insert_graph_audit"] = {
        "block_membership_inventory": [{
            "block_handle": "100",
            "block_name": "BLOCK_A",
            "member_handle_inventory": ["A", "B", "C"],
            "member_handle_inventory_truncated": False,
            "unique_resolved_member_handle_count": 3,
            "inventory_status": "ok",
        }]
    }
    right["blocks"] = [{
        "name": "BLOCK_A",
        "handle": "200",
        "entityHandleInventory": ["A", "B", "D"],
        "entityHandleCount": 3,
        "entityHandleInventoryTruncated": False,
    }]

    diagnostic = compare_parser_inventories(left, right)["block_membership_diagnostic"]

    assert diagnostic["shared_unique_block_name_count"] == 1
    comparison = diagnostic["comparisons"][0]
    assert comparison["block_name_exact"] == "BLOCK_A"
    assert comparison["exact_member_handle_overlap_count"] == 2
    assert comparison["libredwg_only_member_handles"] == ["C"]
    assert comparison["acadsharp_only_member_handles"] == ["D"]
    assert comparison["full_member_handle_sets_match"] is False
    assert comparison["inventory_complete"] is True
    assert diagnostic["counts_compared"] is False


def test_cross_parser_does_not_compare_duplicate_or_truncated_block_inventories():
    left, right = _reports()
    left["block_insert_graph_audit"] = {
        "block_membership_inventory": [
            {
                "block_handle": "100", "block_name": "DUP",
                "member_handle_inventory": ["A"],
                "member_handle_inventory_truncated": False,
                "unique_resolved_member_handle_count": 1,
                "inventory_status": "ok",
            },
            {
                "block_handle": "101", "block_name": "DUP",
                "member_handle_inventory": ["B"],
                "member_handle_inventory_truncated": False,
                "unique_resolved_member_handle_count": 1,
                "inventory_status": "ok",
            },
            {
                "block_handle": "102", "block_name": "TRUNC",
                "member_handle_inventory": ["C"],
                "member_handle_inventory_truncated": True,
                "unique_resolved_member_handle_count": None,
                "inventory_status": "ok",
            },
        ]
    }
    right["blocks"] = [
        {
            "name": "DUP", "handle": "200",
            "entityHandleInventory": ["A"],
            "entityHandleCount": 1,
            "entityHandleInventoryTruncated": False,
        },
        {
            "name": "TRUNC", "handle": "201",
            "entityHandleInventory": ["C"],
            "entityHandleCount": 100001,
            "entityHandleInventoryTruncated": True,
        },
    ]

    diagnostic = compare_parser_inventories(left, right)["block_membership_diagnostic"]

    assert diagnostic["libredwg_duplicate_block_names"] == ["DUP"]
    assert diagnostic["comparisons"][0]["block_name_exact"] == "TRUNC"
    assert diagnostic["comparisons"][0]["full_member_handle_sets_match"] is None
    assert diagnostic["comparisons"][0]["inventory_complete"] is False


def test_cross_parser_accepts_legacy_acadsharp_blocks_without_handle_inventory():
    left, right = _reports()
    left["block_insert_graph_audit"] = {
        "block_membership_inventory": [{
            "block_handle": "100",
            "block_name": "BLOCK_A",
            "member_handle_inventory": ["A"],
            "member_handle_inventory_truncated": False,
            "unique_resolved_member_handle_count": 1,
            "inventory_status": "ok",
        }]
    }
    right["blocks"] = [{"name": "BLOCK_A", "entityOccurrenceCount": 1}]

    diagnostic = compare_parser_inventories(left, right)["block_membership_diagnostic"]

    assert diagnostic["shared_unique_block_name_count"] == 1
    assert diagnostic["comparisons"][0]["exact_member_handle_overlap_count"] is None
    assert diagnostic["comparisons"][0]["full_member_handle_sets_match"] is None
    assert diagnostic["comparisons"][0]["inventory_complete"] is False



@pytest.mark.parametrize(
    "side, count, truncated, message",
    [
        ("libredwg", 2, False, "complete block inventory count"),
        ("acadsharp", 2, False, "complete block inventory count"),
        ("libredwg", 1, True, "truncated block inventory count"),
        ("acadsharp", 1, True, "truncated block inventory count"),
    ],
)
def test_cross_parser_rejects_inconsistent_block_member_inventory_counts(
    side, count, truncated, message
):
    left, right = _reports()
    left["block_insert_graph_audit"] = {
        "block_membership_inventory": [{
            "block_handle": "100",
            "block_name": "BLOCK_A",
            "member_handle_inventory": ["A", "B", "C"],
            "member_handle_inventory_truncated": False,
            "unique_resolved_member_handle_count": 3,
            "inventory_status": "ok",
        }]
    }
    right["blocks"] = [{
        "name": "BLOCK_A",
        "handle": "200",
        "entityHandleInventory": ["A", "B", "C"],
        "entityHandleCount": 3,
        "entityHandleInventoryTruncated": False,
    }]
    if side == "libredwg":
        row = left["block_insert_graph_audit"]["block_membership_inventory"][0]
        row["unique_resolved_member_handle_count"] = count
        row["member_handle_inventory_truncated"] = truncated
    else:
        row = right["blocks"][0]
        row["entityHandleCount"] = count
        row["entityHandleInventoryTruncated"] = truncated

    with pytest.raises(ValueError, match=message):
        compare_parser_inventories(left, right)


@pytest.mark.parametrize(
    "side, count, truncated, message",
    [
        ("libredwg", 2, False, "complete entity handle inventory count"),
        ("acadsharp", 2, False, "complete entity handle inventory count"),
        ("libredwg", 3, True, "truncated entity handle inventory count"),
        ("acadsharp", 3, True, "truncated entity handle inventory count"),
    ],
)
def test_cross_parser_rejects_inconsistent_global_entity_handle_inventory_counts(
    side, count, truncated, message
):
    left, right = _reports()
    if side == "libredwg":
        inventory = left["inventory"]
        inventory["entity_handle_count"] = count
        inventory["entity_handle_inventory_truncated"] = truncated
    else:
        right["entityHandleCount"] = count
        right["entityHandleInventoryTruncated"] = truncated

    with pytest.raises(ValueError, match=message):
        compare_parser_inventories(left, right)
