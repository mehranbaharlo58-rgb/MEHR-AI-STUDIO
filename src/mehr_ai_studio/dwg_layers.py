"""Resolve entity layer references to serialized LAYER table records.

This module reports relationships only; it does not infer default layers or
interpret visibility, plotting, or rendering state.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .dwg_handles import _object_handle, _reference_target


def audit_layer_references(parsed: dict[str, Any], *, diagnostic_limit: int = 200) -> dict[str, Any]:
    """Resolve entity.layer references against unique LAYER object handles."""
    if isinstance(diagnostic_limit, bool) or not isinstance(diagnostic_limit, int) or diagnostic_limit < 0:
        raise ValueError("diagnostic_limit must be a non-negative integer")

    fileheader = parsed.get("FILEHEADER")
    version = fileheader.get("version") if isinstance(fileheader, dict) else None
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "status": "invalid_objects_collection",
            "layer_record_count": 0,
            "entity_count": 0,
            "resolved_entity_count": 0,
            "unresolved_entity_count": 0,
            "ambiguous_entity_count": 0,
            "layer_entity_counts": {},
            "diagnostics": [],
            "diagnostics_truncated": False,
        }

    handle_indices: dict[str, int] = {}
    duplicate_handles: set[str] = set()
    for index, record in enumerate(objects):
        if not isinstance(record, dict):
            continue
        handle = _object_handle(record)
        if handle is None:
            continue
        if handle in handle_indices:
            duplicate_handles.add(handle)
        else:
            handle_indices[handle] = index

    layer_records: dict[str, dict[str, Any]] = {}
    for handle, index in handle_indices.items():
        if handle in duplicate_handles:
            continue
        record = objects[index]
        if isinstance(record, dict) and record.get("object") == "LAYER":
            layer_records[handle] = record

    layer_counts: Counter[str] = Counter()
    entity_type_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()
    diagnostics: list[dict[str, Any]] = []
    entity_count = 0

    for source_index, record in enumerate(objects):
        if not isinstance(record, dict) or not isinstance(record.get("entity"), str):
            continue
        entity_count += 1
        entity_type = record["entity"]
        raw_layer = record.get("layer")
        target = _reference_target(raw_layer, version)
        status = "missing_or_null_or_malformed"
        layer_name: str | None = None

        if target is not None:
            if target in duplicate_handles:
                status = "ambiguous_duplicate_target"
            elif target not in handle_indices:
                status = "unresolved"
            else:
                target_record = objects[handle_indices[target]]
                target_kind = (
                    target_record.get("object") or target_record.get("entity")
                    if isinstance(target_record, dict) else None
                )
                if target_kind != "LAYER":
                    status = "target_is_not_layer"
                else:
                    candidate = target_record.get("name")
                    if isinstance(candidate, str) and candidate:
                        status = "resolved"
                        layer_name = candidate
                        layer_counts[layer_name] += 1
                        entity_type_counts[f"{layer_name}::{entity_type}"] += 1
                    else:
                        status = "layer_name_missing"

        status_counts[status] += 1
        if status != "resolved" and len(diagnostics) < diagnostic_limit:
            diagnostics.append({
                "source_record_index": source_index,
                "source_handle": _object_handle(record),
                "entity_type": entity_type,
                "target_layer_handle": target,
                "status": status,
            })

    unresolved = sum(count for status, count in status_counts.items() if status != "resolved")
    return {
        "status": "ok",
        "file_version": version,
        "layer_record_count": len(layer_records),
        "entity_count": entity_count,
        "resolved_entity_count": status_counts["resolved"],
        "unresolved_entity_count": unresolved,
        "ambiguous_entity_count": status_counts["ambiguous_duplicate_target"],
        "resolution_status_counts": dict(sorted(status_counts.items())),
        "layer_entity_counts": dict(sorted(layer_counts.items())),
        "layer_entity_type_counts": dict(sorted(entity_type_counts.items())),
        "diagnostics": diagnostics,
        "diagnostics_truncated": unresolved > len(diagnostics),
        "diagnostic_limit": diagnostic_limit,
        "layer_visibility_interpreted": False,
        "rendering_performed": False,
    }
