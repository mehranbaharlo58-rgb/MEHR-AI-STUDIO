"""Compare total entity counts from LibreDWG and ACadSharp reports.

This is a parser-to-parser structural check only. It does not compare
coordinates, entity properties, OCS/WCS, units, or engineering quantities.
"""
from __future__ import annotations

import argparse
import json
import os
import stat
from pathlib import Path
from typing import Any

MAX_REPORT_BYTES = 100 * 1024 * 1024


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant is not allowed: {value}")


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _load_report(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        before = source.stat()
        if not stat.S_ISREG(before.st_mode):
            raise ValueError(f"report is not a regular file: {source}")
        if before.st_size > MAX_REPORT_BYTES:
            raise ValueError(f"report exceeds the {MAX_REPORT_BYTES}-byte limit: {source}")
        with source.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode):
                raise ValueError(f"report is not a regular file: {source}")
            if opened.st_size > MAX_REPORT_BYTES:
                raise ValueError(f"report exceeds the {MAX_REPORT_BYTES}-byte limit: {source}")
            raw = stream.read(MAX_REPORT_BYTES + 1)
            descriptor_after = os.fstat(stream.fileno())
        path_after = source.stat()
        def identity(info: os.stat_result) -> tuple[int, int, int, int, int]:
            return (
                info.st_dev, info.st_ino, info.st_size,
                info.st_mtime_ns, info.st_ctime_ns,
            )

        if (
            identity(before) != identity(opened)
            or identity(opened) != identity(descriptor_after)
            or identity(descriptor_after) != identity(path_after)
            or len(raw) != opened.st_size
            or len(raw) > MAX_REPORT_BYTES
        ):
            raise ValueError(f"report changed while being read: {source}")
        parsed = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_unique_object_pairs,
        )
    except (OSError, UnicodeError, json.JSONDecodeError, RecursionError, ValueError) as exc:
        raise ValueError(f"could not read valid bounded JSON report: {source}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise TypeError(f"report root must be an object: {source}")
    return parsed

def _source_sha256(
    report: dict[str, Any],
    parser_name: str,
    identity_field: str,
) -> str:
    source = report.get(identity_field)
    digest = source.get("sha256") if isinstance(source, dict) else None
    if not isinstance(digest, str) or len(digest) != 64:
        raise ValueError(f"{parser_name} report is missing a valid source SHA-256")
    try:
        int(digest, 16)
    except ValueError as exc:
        raise ValueError(f"{parser_name} report has an invalid source SHA-256") from exc
    return digest.lower()


def _nonnegative_count(value: Any, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{label} must be a non-negative integer")
    return value


def compare_parser_inventories(
    libredwg_report: dict[str, Any],
    acadsharp_report: dict[str, Any],
) -> dict[str, Any]:
    """Compare global entity occurrence counts after verifying source identity."""
    if libredwg_report.get("ok") is not True:
        raise ValueError("LibreDWG report is not marked ok")
    if libredwg_report.get("audit_type") != "existing_libredwg_json_export":
        raise ValueError("LibreDWG report type is not supported")
    acadsharp_schema = acadsharp_report.get("schema")
    if acadsharp_schema not in {"mehr-acadsharp-probe-v1", "mehr-acadsharp-probe-v2"}:
        raise ValueError("ACadSharp report schema is not supported")

    libredwg_sha = _source_sha256(
        libredwg_report, "LibreDWG", "original_dwg"
    )
    libredwg_json_sha = _source_sha256(
        libredwg_report, "LibreDWG JSON export", "source"
    )
    acadsharp_sha = _source_sha256(
        acadsharp_report, "ACadSharp", "source"
    )
    if libredwg_sha != acadsharp_sha:
        raise ValueError("parser reports refer to different source DWG SHA-256 values")

    libredwg_inventory = libredwg_report.get("inventory")
    if not isinstance(libredwg_inventory, dict):
        raise TypeError("LibreDWG report is missing its inventory")
    acadsharp_count = _nonnegative_count(
        acadsharp_report.get("blockEntityOccurrenceCount"),
        "ACadSharp blockEntityOccurrenceCount",
    )
    libredwg_count = _nonnegative_count(
        libredwg_inventory.get("entity_record_count"),
        "LibreDWG entity_record_count",
    )
    delta = acadsharp_count - libredwg_count

    libredwg_types = libredwg_inventory.get("explicit_type_counts")
    if not isinstance(libredwg_types, dict):
        raise TypeError("LibreDWG explicit_type_counts must be an object")
    acadsharp_type_inventory_available = isinstance(acadsharp_report.get("entityTypeCounts"), dict)
    acadsharp_types = acadsharp_report.get("entityTypeCounts", {})
    if not isinstance(acadsharp_types, dict):
        raise TypeError("ACadSharp entityTypeCounts must be an object")

    def validate_type_counts(counts: dict[str, Any], label: str) -> dict[str, int]:
        validated: dict[str, int] = {}
        for name, count in counts.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"{label} type names must be non-empty strings")
            validated[name] = _nonnegative_count(count, f"{label} type count for {name}")
        return dict(sorted(validated.items()))

    libredwg_types = validate_type_counts(libredwg_types, "LibreDWG")
    acadsharp_types = validate_type_counts(acadsharp_types, "ACadSharp")
    libredwg_labels = set(libredwg_types)
    acadsharp_labels = set(acadsharp_types)

    def validate_handles(value: Any, label: str) -> list[str]:
        if not isinstance(value, list):
            raise TypeError(f"{label} entity_handle_inventory must be an array")
        handles: list[str] = []
        for handle in value:
            if not isinstance(handle, str) or not handle.strip():
                raise ValueError(f"{label} entity handles must be non-empty strings")
            handles.append(handle.strip().upper())
        if len(handles) != len(set(handles)):
            raise ValueError(f"{label} entity_handle_inventory must not contain duplicates")
        return sorted(handles)

    libredwg_handles_available = isinstance(libredwg_inventory.get("entity_handle_inventory"), list)
    acadsharp_handles_available = isinstance(acadsharp_report.get("entityHandleInventory"), list)
    libredwg_handles = validate_handles(
        libredwg_inventory["entity_handle_inventory"] if libredwg_handles_available else [], "LibreDWG"
    )
    acadsharp_handles = validate_handles(
        acadsharp_report["entityHandleInventory"] if acadsharp_handles_available else [], "ACadSharp"
    )
    libredwg_handles_truncated = libredwg_inventory.get("entity_handle_inventory_truncated", False)
    acadsharp_handles_truncated = acadsharp_report.get("entityHandleInventoryTruncated", False)
    if not isinstance(libredwg_handles_truncated, bool) or not isinstance(acadsharp_handles_truncated, bool):
        raise TypeError("handle inventory truncated flags must be booleans")
    libredwg_handle_total = _nonnegative_count(
        libredwg_inventory.get("entity_handle_count", len(libredwg_handles)),
        "LibreDWG entity_handle_count",
    )
    acadsharp_handle_total = _nonnegative_count(
        acadsharp_report.get("entityHandleCount", len(acadsharp_handles)),
        "ACadSharp entityHandleCount",
    )
    libredwg_handle_set = set(libredwg_handles)
    acadsharp_handle_set = set(acadsharp_handles)
    return {
        "ok": True,
        "comparison_type": "cross_parser_total_entity_occurrence_count",
        "source": {
            "dwg_sha256": libredwg_sha,
            "libredwg_json_sha256": libredwg_json_sha,
            "identity_verified": True,
        },
        "parsers": {
            "libredwg": "existing LibreDWG JSON audit report",
            "acadsharp": acadsharp_report.get("parserVersion", "unknown"),
        },
        "summary": {
            "libredwg_entity_count": libredwg_count,
            "acadsharp_entity_occurrence_count": acadsharp_count,
            "delta_acadsharp_minus_libredwg": delta,
            "counts_match": delta == 0,
        },
        "type_inventory_diagnostic": {
            "libredwg_inventory_available": True,
            "acadsharp_inventory_available": acadsharp_type_inventory_available,
            "libredwg_raw_type_counts": libredwg_types,
            "acadsharp_raw_type_counts": acadsharp_types,
            "exact_label_overlap": sorted(libredwg_labels & acadsharp_labels),
            "libredwg_only_labels": sorted(libredwg_labels - acadsharp_labels),
            "acadsharp_only_labels": sorted(acadsharp_labels - libredwg_labels),
            "counts_compared": False,
            "reason": "Parser labels and record domains are not yet proven semantically equivalent.",
        },
        "handle_inventory_diagnostic": {
            "libredwg_unique_handle_count": libredwg_handle_total,
            "acadsharp_unique_handle_count": acadsharp_handle_total,
            "exact_handle_overlap_count": (
                len(libredwg_handle_set & acadsharp_handle_set)
                if libredwg_handles_available and acadsharp_handles_available else None
            ),
            "libredwg_only_handles": sorted(libredwg_handle_set - acadsharp_handle_set)[:200],
            "acadsharp_only_handles": sorted(acadsharp_handle_set - libredwg_handle_set)[:200],
            "difference_preview_limit": 200,
            "full_handle_sets_match": (
                libredwg_handle_set == acadsharp_handle_set
                if libredwg_handles_available and acadsharp_handles_available
                and not (libredwg_handles_truncated or acadsharp_handles_truncated)
                else None
            ),
            "libredwg_inventory_available": libredwg_handles_available,
            "acadsharp_inventory_available": acadsharp_handles_available,
            "libredwg_inventory_truncated": libredwg_handles_truncated,
            "acadsharp_inventory_truncated": acadsharp_handles_truncated,
            "inventory_complete": (
                libredwg_handles_available and acadsharp_handles_available
                and not (libredwg_handles_truncated or acadsharp_handles_truncated)
            )
            "counts_compared": False,
            "reason": "Raw handle IDs are compared diagnostically only; parser record domains and block membership are not yet reconciled.",
        },
        "limitations": [
            "Total entity occurrence counts are compared; type distributions are diagnostic only and their counts are not treated as equivalent.",
            "Type labels are reported verbatim; no aliases or semantic mappings are guessed.",
            "Raw handle IDs are compared diagnostically; handle ownership and block membership are not reconciled.",
            "Matching counts do not prove coordinate, geometry, property, visibility, or source-entity equivalence.",
            "No OCS/WCS transforms, units, INSERT expansion, lengths, areas, volumes, BOQ, or engineering conclusions are computed.",
            "A trusted CAD application review remains required before engineering use.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Compare total entity counts from matching LibreDWG and ACadSharp reports."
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
    except (OSError, ValueError, TypeError) as exc:
        parser.exit(2, f"DWG cross-parser comparison failed: {exc}\n")
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output = Path(args.output)
        inputs = [Path(args.libredwg_audit_json), Path(args.acadsharp_probe_json)]
        try:
            if any(
                output.resolve() == item.resolve()
                or (output.exists() and item.exists() and output.samefile(item))
                for item in inputs
            ):
                parser.error("--output must not overwrite either input report")
        except OSError as exc:
            parser.error(f"could not validate output path: {exc}")
        output.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
