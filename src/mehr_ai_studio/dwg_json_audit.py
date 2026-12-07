"""Offline audit of an existing LibreDWG JSON export.

This command is intended to validate the exact JSON file produced on the
operator's machine without rerunning the DWG parser. It emits bounded evidence
and never computes engineering quantities.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter
from pathlib import Path
from typing import Any

from .dwg_blocks import audit_block_insert_graph
from .dwg_geometry import extract_geometry_records
from .dwg_handles import audit_handle_references
from .dwg_insert_audit import audit_insert_transforms
from .dwg_intake import _libredwg_object_pairs, _summarize_json
from .dwg_layers import audit_layer_references
from .dwg_nested_line_geometry import audit_nested_line_geometry
from .dwg_nested_transforms import audit_nested_insert_transforms

MAX_JSON_AUDIT_BYTES = 100 * 1024 * 1024

_FIELD_NAMES = (
    "handle", "layer", "start", "end", "center", "radius",
    "start_angle", "end_angle", "x", "y", "z", "points", "bulges",
    "flag", "elevation", "extrusion", "thickness", "const_width",
    "widths", "vertexids", "num_points", "num_bulges",
    "ins_pt", "scale", "rotation", "base_pt",
    "num_cols", "num_rows", "col_spacing", "row_spacing",
    "control_points", "fit_points", "knots", "weights", "vertices",
    "major_axis", "minor_axis", "start_point", "end_point", "normal",
    "boundary_paths", "loops", "text", "text_height", "style",
    "num_control_points", "num_fit_points", "num_knots", "degree",
    "start_width", "end_width", "bulge", "flags",
)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"non-standard JSON constant is not allowed: {value}")


def _unique_object_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON object key: {key}")
        result[key] = value
    return result


def _shape(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, dict):
        return "object"
    if isinstance(value, list):
        if not value:
            return "array:empty"

        def item_kind(item: Any) -> str:
            if item is None:
                return "null"
            if isinstance(item, bool):
                return "boolean"
            if isinstance(item, dict):
                return "object"
            if isinstance(item, list):
                return "nested"
            return type(item).__name__

        kinds = sorted({item_kind(item) for item in value})
        if len(kinds) > 1:
            return f"array:mixed[{','.join(kinds)}]"
        if kinds[0] == "nested":
            return "array:nested"
        if kinds[0] == "object":
            return "array:objects"
        return f"array:{kinds[0]}"
    return type(value).__name__


def _field_shapes(objects: list[Any]) -> tuple[dict[str, dict[str, int]], int]:
    """Inventory observed serializer fields with a bounded name catalogue."""
    field_names = set(_FIELD_NAMES)
    eligible_records: list[dict[str, Any]] = []
    omitted_field_name_occurrences = 0
    for record in objects:
        if not isinstance(record, dict):
            continue
        entity = record.get("entity")
        object_kind = record.get("object")
        has_entity_type = isinstance(entity, str)
        is_block_header = (
            isinstance(object_kind, str) and object_kind == "BLOCK_HEADER"
        )
        if not (has_entity_type or is_block_header):
            continue
        eligible_records.append(record)
        for name in record:
            if not isinstance(name, str) or not 0 < len(name) <= 128:
                continue
            if name in field_names:
                continue
            if len(field_names) < 512:
                field_names.add(name)
            else:
                omitted_field_name_occurrences += 1

    selected_names = sorted(field_names)
    counts: dict[str, Counter[str]] = {
        name: Counter() for name in selected_names
    }
    for record in eligible_records:
        for name, value in record.items():
            if name in counts:
                counts[name][_shape(value)] += 1
    shapes = {
        name: dict(sorted(counter.items()))
        for name, counter in counts.items()
        if counter
    }
    return shapes, omitted_field_name_occurrences


def audit_dwg_json_file(path: str | Path, *, preview_limit: int = 5) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise ValueError("JSON export path must be an existing file")
    if (
        isinstance(preview_limit, bool)
        or not isinstance(preview_limit, int)
        or not 0 <= preview_limit <= 20
    ):
        raise ValueError("preview_limit must be between 0 and 20")
    try:
        path_before = source.stat()
        with source.open("rb") as stream:
            opened = os.fstat(stream.fileno())
            size = opened.st_size
            if size > MAX_JSON_AUDIT_BYTES:
                raise ValueError(
                    f"JSON export exceeds the {MAX_JSON_AUDIT_BYTES}-byte audit limit"
                )
            if size <= 0:
                raise ValueError("JSON export is empty")
            # Read at most cap + 1 bytes. A concurrent file growth can never
            # cause an unbounded allocation before the post-read checks.
            raw = stream.read(MAX_JSON_AUDIT_BYTES + 1)
            after = os.fstat(stream.fileno())
        path_after = source.stat()
    except OSError as exc:
        raise ValueError("JSON export could not be read safely") from exc
    path_before_identity = (
        path_before.st_dev, path_before.st_ino, path_before.st_size,
        path_before.st_mtime_ns, path_before.st_ctime_ns,
    )
    opened_identity = (
        opened.st_dev, opened.st_ino, opened.st_size,
        opened.st_mtime_ns, opened.st_ctime_ns,
    )
    after_identity = (
        after.st_dev, after.st_ino, after.st_size,
        after.st_mtime_ns, after.st_ctime_ns,
    )
    path_after_identity = (
        path_after.st_dev, path_after.st_ino, path_after.st_size,
        path_after.st_mtime_ns, path_after.st_ctime_ns,
    )
    if len(raw) > MAX_JSON_AUDIT_BYTES:
        raise ValueError(f"JSON export exceeds the {MAX_JSON_AUDIT_BYTES}-byte audit limit")
    if (
        path_before_identity != opened_identity
        or opened_identity != after_identity
        or opened_identity != path_after_identity
        or len(raw) != size
    ):
        raise ValueError("JSON export changed while it was being read")
    try:
        parsed = json.loads(
            raw.decode("utf-8"),
            parse_constant=_reject_json_constant,
            object_pairs_hook=_libredwg_object_pairs,
        )
    except (UnicodeError, json.JSONDecodeError, ValueError, RecursionError) as exc:
        raise ValueError(f"JSON export is not valid UTF-8 JSON (strict validation): {exc}") from exc
    inventory = _summarize_json(parsed)
    objects = parsed["OBJECTS"]
    geometry = extract_geometry_records(objects, record_limit=preview_limit)
    handles = audit_handle_references(parsed)
    block_graph = audit_block_insert_graph(parsed)
    layers = audit_layer_references(parsed)
    insert_transforms = audit_insert_transforms(parsed, preview_limit=preview_limit)
    nested_transforms = audit_nested_insert_transforms(parsed)
    nested_line_geometry = audit_nested_line_geometry(parsed)
    field_shapes, omitted_field_shape_name_occurrences = _field_shapes(objects)
    return {
        "ok": True,
        "audit_type": "existing_libredwg_json_export",
        "source": {
            "file_name": source.name,
            "size_bytes": size,
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
        "original_dwg": None,
        "inventory": inventory,
        "block_insert_graph_audit": block_graph,
        "insert_transform_audit": insert_transforms,
        "nested_insert_transform_audit": nested_transforms,
        "nested_line_geometry_audit": nested_line_geometry,
        "layer_audit": layers,
        "handle_audit": {
            key: value for key, value in handles.items()
            if key not in {"handle_references", "unresolved_handle_references", "ambiguous_handle_references"}
        },
        "geometry_inventory": {
            key: value for key, value in geometry.items()
            if key not in {"records", "diagnostics"}
        },
        "lwpolyline_bulge_status_counts": geometry["lwpolyline_bulge_status_counts"],
        "supported_field_shapes": field_shapes,
        "omitted_field_shape_name_occurrences": omitted_field_shape_name_occurrences,
        "geometry_previews": geometry["records"],
        "geometry_diagnostics": geometry["diagnostics"][:preview_limit],
        "limitations": [
            "This audits an existing JSON export; it does not prove source DWG entity completeness.",
            "Entity coordinate semantics and drawing units remain unverified; nested LINE geometry expansion is disabled pending external coordinate validation.",
            "Bulge arrays are never padded, aligned, or inferred; planar segments are derived only when vertex, bulge, and closed-flag metadata are complete.",
            "No lengths, areas, volumes, BOQ, or engineering conclusions are calculated.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Audit an existing LibreDWG JSON export without modifying it."
    )
    parser.add_argument("json_file", help="Path to the JSON export")
    parser.add_argument("--preview-limit", type=int, default=5, choices=range(21))
    parser.add_argument("--output", help="Optional path for the JSON audit report")
    parser.add_argument(
        "--source-dwg",
        help="Original DWG file associated with this JSON export; its SHA-256 is recorded for cross-parser identity checks",
    )
    args = parser.parse_args()
    try:
        report = audit_dwg_json_file(args.json_file, preview_limit=args.preview_limit)
        if args.source_dwg:
            dwg_path = Path(args.source_dwg)
            before = dwg_path.stat()
            if dwg_path.suffix.lower() != ".dwg":
                raise ValueError("source DWG path must use the .dwg extension")
            if not dwg_path.is_file() or before.st_size <= 0 or before.st_size > 100 * 1024 * 1024:
                raise ValueError("source DWG must be a non-empty file no larger than 100 MiB")
            digest = hashlib.sha256()
            with dwg_path.open("rb") as stream:
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(chunk)
            after = dwg_path.stat()
            if (
                before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns
            ) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
            ):
                raise ValueError("source DWG changed while its SHA-256 was being computed")
            report["original_dwg"] = {
                "file_name": dwg_path.name,
                "size_bytes": before.st_size,
                "sha256": digest.hexdigest(),
                "identity_source": "operator_supplied_source_dwg_path",
            }
    except (OSError, ValueError) as exc:
        parser.exit(2, f"DWG JSON audit failed: {exc}\n")
    rendered = json.dumps(report, ensure_ascii=False, indent=2)
    if args.output:
        output_path = Path(args.output)
        protected_sources = [Path(args.json_file)]
        if args.source_dwg:
            protected_sources.append(Path(args.source_dwg))
        try:
            same_resolved_path = any(
                output_path.resolve() == source_path.resolve()
                for source_path in protected_sources
            )
            same_file = any(
                output_path.exists()
                and source_path.exists()
                and os.path.samefile(output_path, source_path)
                for source_path in protected_sources
            )
            if same_resolved_path or same_file:
                parser.error("--output must not overwrite the source JSON export or original DWG")
        except OSError as exc:
            parser.error(f"could not validate output path: {exc}")
        output_path.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
