"""Opt-in expansion of LINE geometry through nested block instances.

No coordinate-semantic assumption is enabled by default. Callers must supply
an explicit, externally validated semantic assertion before any coordinates
are transformed.
"""
from __future__ import annotations

from typing import Any

from .dwg_geometry_transform import GeometryTransformError, transform_primitive_record
from .dwg_handles import _object_handle, _reference_target
from .dwg_nested_transforms import audit_nested_insert_transforms


def audit_nested_line_geometry(
    parsed: dict[str, Any],
    *,
    coordinate_semantics: str | None = None,
    max_lines: int = 20_000,
    max_depth: int = 64,
    max_instances: int = 10_000,
) -> dict[str, Any]:
    """Transform LINE members for each nested block instance, only when opted in."""
    if isinstance(max_lines, bool) or not isinstance(max_lines, int) or not 1 <= max_lines <= 100_000:
        raise ValueError("max_lines must be between 1 and 100000")
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or not 1 <= max_depth <= 256:
        raise ValueError("max_depth must be between 1 and 256")
    if isinstance(max_instances, bool) or not isinstance(max_instances, int) or not 1 <= max_instances <= 100_000:
        raise ValueError("max_instances must be between 1 and 100000")
    version_header = parsed.get("FILEHEADER")
    version = version_header.get("version") if isinstance(version_header, dict) else None
    if coordinate_semantics is None:
        return {
            "status": "disabled_pending_coordinate_validation",
            "coordinate_semantics": None,
            "nested_line_instance_count": 0,
            "transformed_lines": [],
            "diagnostics": [],
            "geometry_expansion_performed": False,
        }
    if coordinate_semantics != "block_local_wcs":
        return {
            "status": "rejected_unrecognized_coordinate_semantics",
            "coordinate_semantics": coordinate_semantics,
            "nested_line_instance_count": 0,
            "transformed_lines": [],
            "diagnostics": [{
                "status": "coordinate_semantics_not_explicitly_verified",
            }],
            "geometry_expansion_performed": False,
        }
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "status": "invalid_objects_collection",
            "coordinate_semantics": coordinate_semantics,
            "nested_line_instance_count": 0,
            "transformed_lines": [],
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
    nested = audit_nested_insert_transforms(
        parsed, max_depth=max_depth, max_instances=max_instances,
    )
    transformed: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    diagnostic_count = 0
    seen = 0

    def add_diagnostic(item: dict[str, Any]) -> None:
        nonlocal diagnostic_count
        diagnostic_count += 1
        if len(diagnostics) < max_lines:
            diagnostics.append(item)

    for instance in nested.get("instances", []):
        child_handle = instance["child_block_handle"]
        if child_handle in duplicates:
            add_diagnostic({
                "child_block_handle": child_handle,
                "status": "ambiguous_duplicate_block_header",
            })
            continue
        block = index.get(child_handle)
        if not isinstance(block, dict) or block.get("object") != "BLOCK_HEADER":
            continue
        members = block.get("entities")
        if not isinstance(members, list):
            add_diagnostic({
                "child_block_handle": child_handle,
                "status": "missing_block_member_list",
            })
            continue
        for member_index, raw_member in enumerate(members):
            member_handle = _reference_target(raw_member, version)
            if member_handle is None:
                add_diagnostic({
                    "child_block_handle": child_handle,
                    "member_index": member_index,
                    "status": "malformed_member_reference",
                })
                continue
            if member_handle in duplicates:
                add_diagnostic({
                    "child_block_handle": child_handle,
                    "member_handle": member_handle,
                    "status": "ambiguous_duplicate_member",
                })
                continue
            member = index.get(member_handle)
            if not isinstance(member, dict) or member.get("entity") != "LINE":
                continue
            if seen >= max_lines:
                return {
                    "status": "line_instance_limit_reached",
                    "coordinate_semantics": coordinate_semantics,
                    "nested_line_instance_count": seen,
                    "transformed_lines": transformed,
                    "diagnostics": diagnostics,
                    "diagnostic_count": diagnostic_count,
                    "diagnostics_truncated": diagnostic_count > len(diagnostics),
                    "geometry_expansion_performed": bool(transformed),
                    "line_instance_limit": max_lines,
                    "line_instance_limit_reached": True,
                    "nested_instance_limit_reached": nested.get("instance_limit_reached") is True,
                    "nested_depth_limit_reached": bool(nested.get("depth_limit_hits")),
                    "nested_instance_limit": max_instances,
                    "nested_depth_limit": max_depth,
                    "nested_transform_diagnostic_count": nested.get("diagnostic_count", 0),
                    "nested_transform_diagnostics": nested.get("diagnostics", []),
                }
            seen += 1
            try:
                result = transform_primitive_record(
                    member,
                    instance["root_to_child_matrix_4x4"],
                    file_version=version,
                    coordinate_semantics=coordinate_semantics,
                )
            except (GeometryTransformError, TypeError, ValueError) as exc:
                add_diagnostic({
                    "root_block_handle": instance["root_block_handle"],
                    "child_block_handle": child_handle,
                    "insert_path": instance["insert_path"],
                    "member_handle": member_handle,
                    "status": "line_transform_rejected",
                    "reason": str(exc)[:240],
                })
                continue
            result.update({
                "root_block_handle": instance["root_block_handle"],
                "child_block_handle": child_handle,
                "block_path": instance["block_path"],
                "insert_path": instance["insert_path"],
            })
            transformed.append(result)

    depth_limited = bool(nested.get("depth_limit_hits"))
    instance_limited = nested.get("instance_limit_reached") is True
    cycle_detected = nested.get("cycle_path_count", 0) > 0
    status = (
        "partial_nested_instance_limit_reached" if instance_limited
        else "partial_nested_depth_limit_reached" if depth_limited
        else "partial_nested_cycle_detected" if cycle_detected
        else "partial_nested_transform_diagnostics"
        if nested.get("diagnostic_count", 0) or diagnostic_count
        else "ok"
    )
    return {
        "status": status,
        "nested_instance_limit_reached": instance_limited,
        "nested_depth_limit_reached": depth_limited,
        "nested_instance_limit": max_instances,
        "nested_depth_limit": max_depth,
        "nested_transform_diagnostic_count": nested.get("diagnostic_count", 0),
        "nested_transform_diagnostics": nested.get("diagnostics", []),
        "nested_cycle_path_count": nested.get("cycle_path_count", 0),
        "nested_cycle_paths": nested.get("cycle_paths", []),
        "coordinate_semantics": coordinate_semantics,
        "nested_line_instance_count": seen,
        "transformed_line_count": len(transformed),
        "transformed_lines": transformed,
        "diagnostic_count": diagnostic_count,
        "diagnostics": diagnostics,
        "diagnostics_truncated": diagnostic_count > len(diagnostics),
        "geometry_expansion_performed": bool(transformed),
        "engineering_quantities_calculated": False,
        "line_instance_limit": max_lines,
        "line_instance_limit_reached": False,
    }
