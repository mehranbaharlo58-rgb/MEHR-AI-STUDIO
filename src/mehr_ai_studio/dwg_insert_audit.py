"""Audit and calculate explicitly serialized LibreDWG INSERT transforms.

Only INSERT/MINSERT fields ins_pt, scale, rotation, extrusion and target
BLOCK_HEADER.base_pt are consumed. Missing/malformed fields are reported;
there is no identity fallback for missing INSERT values. Rotation is the
LibreDWG internal radian value. This module does not expand geometry.
"""
from __future__ import annotations

from typing import Any

from .dwg_handles import _object_handle, _reference_target
from .dwg_insert_transform import build_insert_matrix, build_minsert_cell_matrix


def audit_insert_transforms(parsed: dict[str, Any], *, preview_limit: int = 20) -> dict[str, Any]:
    """Build bounded block-local-to-parent transforms for INSERT/MINSERT records."""
    if isinstance(preview_limit, bool) or not isinstance(preview_limit, int) or not 0 <= preview_limit <= 100:
        raise ValueError("preview_limit must be between 0 and 100")
    fileheader = parsed.get("FILEHEADER")
    version = fileheader.get("version") if isinstance(fileheader, dict) else None
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "status": "invalid_objects_collection",
            "insert_count": 0,
            "transform_ready_count": 0,
            "transform_error_count": 0,
            "transforms": [],
            "diagnostics": [],
            "geometry_expansion_performed": False,
        }

    index: dict[str, dict[str, Any]] = {}
    duplicates: set[str] = set()
    for record in objects:
        if not isinstance(record, dict):
            continue
        handle = _object_handle(record)
        if handle is None:
            continue
        if handle in index:
            duplicates.add(handle)
        else:
            index[handle] = record

    inserts = [
        record for record in objects
        if isinstance(record, dict)
        and isinstance(record.get("entity"), str)
        and record.get("entity") in {"INSERT", "MINSERT"}
    ]
    transforms: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    diagnostic_count = 0
    ready = 0

    def add_diagnostic(item: dict[str, Any]) -> None:
        nonlocal diagnostic_count
        diagnostic_count += 1
        if len(diagnostics) < preview_limit:
            diagnostics.append(item)

    for record in inserts:
        insert_handle = _object_handle(record)
        target = _reference_target(record.get("block_header"), version)
        if insert_handle is None:
            add_diagnostic({"insert_handle": None, "status": "missing_insert_handle"})
            continue
        if insert_handle in duplicates:
            add_diagnostic({"insert_handle": insert_handle, "status": "ambiguous_duplicate_insert_handle"})
            continue
        if target is None:
            add_diagnostic({"insert_handle": insert_handle, "status": "missing_or_malformed_block_header_reference"})
            continue
        if target in duplicates:
            add_diagnostic({"insert_handle": insert_handle, "target_block_handle": target, "status": "ambiguous_duplicate_block_header"})
            continue
        block = index.get(target)
        if block is None:
            add_diagnostic({"insert_handle": insert_handle, "target_block_handle": target, "status": "unresolved_block_header"})
            continue
        if block.get("object") != "BLOCK_HEADER":
            add_diagnostic({"insert_handle": insert_handle, "target_block_handle": target, "status": "target_is_not_block_header"})
            continue
        required = ("ins_pt", "scale", "rotation")
        missing = [field for field in required if field not in record]
        if missing:
            add_diagnostic({
                "insert_handle": insert_handle,
                "target_block_handle": target,
                "status": "missing_transform_fields",
                "missing_fields": missing,
            })
            continue
        if "base_pt" not in block:
            add_diagnostic({
                "insert_handle": insert_handle,
                "target_block_handle": target,
                "status": "missing_block_base_point",
            })
            continue
        try:
            matrix = build_insert_matrix(
                insertion_point=record["ins_pt"],
                scale=record["scale"],
                rotation_rad=record["rotation"],
                block_base_point=block["base_pt"],
                extrusion=record.get("extrusion"),
            )
        except (TypeError, ValueError, OverflowError) as exc:
            add_diagnostic({
                "insert_handle": insert_handle,
                "target_block_handle": target,
                "status": "invalid_transform_fields",
                "error": str(exc)[:240],
            })
            continue
        ready += 1
        if len(transforms) < preview_limit:
            item = {
                "insert_handle": insert_handle,
                "insert_entity_type": record.get("entity"),
                "target_block_handle": target,
                "matrix_4x4": matrix,
            }
            if record.get("entity") == "MINSERT":
                array_fields = ("num_cols", "num_rows", "col_spacing", "row_spacing")
                item["array_metadata"] = {
                    field: record.get(field) for field in array_fields
                }
                item["array_expansion_performed"] = False
                array_required = ("num_cols", "num_rows", "col_spacing", "row_spacing")
                missing_array = [field for field in array_required if field not in record]
                if missing_array:
                    item["array_transform_status"] = "missing_array_fields"
                    item["missing_array_fields"] = missing_array
                else:
                    try:
                        raw_cols, raw_rows = record["num_cols"], record["num_rows"]
                        if any(
                            isinstance(value, bool)
                            or not isinstance(value, int)
                            or not 1 <= value <= 65_535
                            for value in (raw_cols, raw_rows)
                        ):
                            raise ValueError(
                                "MINSERT row/column counts must be integers between 1 and 65535"
                            )
                        cols = raw_cols
                        rows = raw_rows
                        item["array_cell_count"] = rows * cols
                        item["array_transform_status"] = "ok"
                        cell_preview = []
                        for cell_row in range(min(rows, 4)):
                            for cell_column in range(min(cols, 4)):
                                if len(cell_preview) >= 4:
                                    break
                                cell_matrix = build_minsert_cell_matrix(
                                    insertion_point=record["ins_pt"],
                                    scale=record["scale"],
                                    rotation_rad=record["rotation"],
                                    block_base_point=block["base_pt"],
                                    row=cell_row,
                                    column=cell_column,
                                    row_spacing=record["row_spacing"],
                                    column_spacing=record["col_spacing"],
                                    extrusion=record.get("extrusion"),
                                )
                                cell_preview.append({
                                    "row": cell_row,
                                    "column": cell_column,
                                    "matrix_4x4": cell_matrix,
                                })
                            if len(cell_preview) >= 4:
                                break
                        item["array_cell_transform_preview"] = cell_preview
                        item["array_cell_preview_truncated"] = item["array_cell_count"] > len(cell_preview)
                    except (TypeError, ValueError, OverflowError) as exc:
                        item["array_transform_status"] = "invalid_array_fields"
                        item["array_transform_error"] = str(exc)[:240]
            transforms.append(item)

    return {
        "status": "ok",
        "file_version": version,
        "insert_count": len(inserts),
        "insert_entity_type_counts": {
            kind: sum(record.get("entity") == kind for record in inserts)
            for kind in ("INSERT", "MINSERT")
            if any(record.get("entity") == kind for record in inserts)
        },
        "transform_ready_count": ready,
        "transform_error_count": diagnostic_count,
        "transforms": transforms,
        "transforms_truncated": ready > len(transforms),
        "diagnostics": diagnostics,
        "diagnostics_truncated": diagnostic_count > len(diagnostics),
        "geometry_expansion_performed": False,
        "engineering_quantities_calculated": False,
    }
