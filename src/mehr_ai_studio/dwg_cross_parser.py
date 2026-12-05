"""Compare structural entity inventories from LibreDWG and ACadSharp.

This is a parser-to-parser count check only. It does not compare coordinates,
entity properties, OCS/WCS, units, or engineering quantities.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any


def _load_report(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        raw = source.read_bytes()
        parsed = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise ValueError(f"could not read valid JSON report: {source}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"report root must be an object: {source}")
    return parsed


def _source_sha256(report: dict[str, Any], parser_name: str) -> str:
    source = report.get("source")
    digest = source.get("sha256") if isinstance(source, dict) else None
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError(f"{parser_name} report is missing a valid source SHA-256")
    try:
        int(digest, 16)
    except ValueError as exc:
        raise ValueError(f"{parser_name} report has an invalid source SHA-256") from exc
    return digest.lower()


def _normalize_type(name: str) -> str:
    compact = "".join(character for character in name if character.isalnum())
    return compact.upper()


def _libredwg_counts(report: dict[str, Any]) -> Counter[str]:
    inventory = report.get("inventory")
    raw_counts = inventory.get("explicit_type_counts") if isinstance(inventory, dict) else None
    if not isinstance(raw_counts, dict):
        raise ValueError("LibreDWG report is missing inventory.explicit_type_counts")
    counts: Counter[str] = Counter()
    for raw_name, raw_count in raw_counts.items():
        if not isinstance(raw_name, str) or not raw_name.strip():
            raise ValueError("LibreDWG report contains an invalid entity type name")
        if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0:
            raise ValueError(f"LibreDWG count for {raw_name!r} is invalid")
        counts[_normalize_type(raw_name)] += raw_count
    return counts


def _acadsharp_counts(report: dict[str, Any]) -> Counter[str]:
    if report.get("schema") != "mehr-acadsharp-probe-v1":
        raise ValueError("ACadSharp report schema is not supported")
    blocks = report.get("blocks")
    if not isinstance(blocks, list):
        raise ValueError("ACadSharp report is missing its blocks array")
    counts: Counter[str] = Counter()
    for block in blocks:
        if not isinstance(block, dict):
            raise ValueError("ACadSharp report contains a malformed block record")
        type_counts = block.get("entityTypeCounts")
        if not isinstance(type_counts, dict):
            raise ValueError("ACadSharp block is missing entityTypeCounts")
        for raw_name, raw_count in type_counts.items():
            if not isinstance(raw_name, str) or not raw_name.strip():
                raise ValueError("ACadSharp report contains an invalid entity type name")
            if isinstance(raw_count, bool) or not isinstance(raw_count, int) or raw_count < 0:
                raise ValueError(f"ACadSharp count for {raw_name!r} is invalid")
            counts[_normalize_type(raw_name)] += raw_count
    return counts


def compare_parser_inventories(
    libredwg_report: dict[str, Any],
    acadsharp_report: dict[str, Any],
) -> dict[str, Any]:
    """Compare global entity type counts after conservative name normalization."""
    if libredwg_report.get("ok") is not True:
        raise ValueError("LibreDWG report is not marked ok")
    if libredwg_report.get("audit_type") != "existing_libredwg_json_export":
        raise ValueError("LibreDWG report type is not supported")
    libredwg_sha = _source_sha256(libredwg_report, "LibreDWG")
    acadsharp_sha = _source_sha256(acadsharp_report, "ACadSharp")
    if libredwg_sha != acadsharp_sha:
        raise ValueError("parser reports refer to different source DWG SHA-256 values")

    left = _libredwg_counts(libredwg_report)
    right = _acadsharp_counts(acadsharp_report)
    all_types = sorted(set(left) | set(right))
    comparisons = [
        {
            "entity_type": entity_type,
            "libredwg_count": left.get(entity_type, 0),
            "acadsharp_count": right.get(entity_type, 0),
            "delta_acadsharp_minus_libredwg": right.get(entity_type, 0) - left.get(entity_type, 0),
            "status": "match" if left.get(entity_type, 0) == right.get(entity_type, 0) else "mismatch",
        }
        for entity_type in all_types
    ]
    mismatch_count = sum(item["status"] == "mismatch" for item in comparisons)
    libredwg_only = [name for name in all_types if left.get(name, 0) and not right.get(name, 0)]
    acadsharp_only = [name for name in all_types if right.get(name, 0) and not left.get(name, 0)]
    return {
        "ok": True,
        "comparison_type": "cross_parser_global_entity_type_counts",
        "source": {"sha256": libredwg_sha, "identity_verified": True},
        "parsers": {
            "libredwg": "existing LibreDWG JSON audit report",
            "acadsharp": acadsharp_report.get("parserVersion", "unknown"),
        },
        "summary": {
            "libredwg_entity_type_count": len(left),
            "acadsharp_entity_type_count": len(right),
            "compared_entity_type_count": len(comparisons),
            "matching_entity_type_count": len(comparisons) - mismatch_count,
            "mismatching_entity_type_count": mismatch_count,
            "libredwg_only_entity_types": libredwg_only,
            "acadsharp_only_entity_types": acadsharp_only,
            "counts_match": mismatch_count == 0,
        },
        "entity_type_counts": comparisons,
        "limitations": [
            "This compares global entity-type occurrence counts only; it does not compare entity handles or block membership.",
            "Matching counts do not prove coordinate, geometry, property, visibility, or source-entity equivalence.",
            "No OCS/WCS transforms, units, INSERT expansion, lengths, areas, volumes, BOQ, or engineering conclusions are computed.",
            "A trusted CAD application review remains required before engineering use.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare entity-type counts from matching LibreDWG and ACadSharp reports."
    )
    parser.add_argument("libredwg_audit_json", help="Output from mehr-ai-studio-dwg-json-audit")
    parser.add_argument("acadsharp_probe_json", help="JSON output from AcadSharpProbe")
    parser.add_argument("--output", help="Optional separate output report path")
    args = parser.parse_args()
    try:
        report = compare_parser_inventories(
            _load_report(args.libredwg_audit_json),
            _load_report(args.acadsharp_probe_json),
        )
    except (OSError, ValueError) as exc:
        parser.exit(2, f"DWG cross-parser comparison failed: {exc}\n")
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        inputs = [Path(args.libredwg_audit_json), Path(args.acadsharp_probe_json)]
        try:
            if any(output.resolve() == item.resolve() or (
                output.exists() and item.exists() and output.samefile(item)
            ) for item in inputs):
                parser.error("--output must not overwrite either input report")
        except OSError as exc:
            parser.error(f"could not validate output path: {exc}")
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
