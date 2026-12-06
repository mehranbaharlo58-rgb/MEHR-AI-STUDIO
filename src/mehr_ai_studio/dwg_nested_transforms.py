"""Bounded nested BLOCK_HEADER transform-path audit.

Matrices map each referenced child block into its containing block, then
compose toward a root block. This is transform-path evidence only: entities
are not expanded and MINSERT array cells are not replicated here.
"""
from __future__ import annotations

from typing import Any

from .dwg_handles import _object_handle, _reference_target
from .dwg_insert_transform import build_insert_matrix, compose_affine


def audit_nested_insert_transforms(
    parsed: dict[str, Any],
    *,
    max_depth: int = 64,
    max_instances: int = 10_000,
) -> dict[str, Any]:
    """Compose nested INSERT matrices from root blocks to referenced blocks."""
    if isinstance(max_depth, bool) or not isinstance(max_depth, int) or not 1 <= max_depth <= 256:
        raise ValueError("max_depth must be between 1 and 256")
    if isinstance(max_instances, bool) or not isinstance(max_instances, int) or not 1 <= max_instances <= 100_000:
        raise ValueError("max_instances must be between 1 and 100000")

    header = parsed.get("FILEHEADER")
    version = header.get("version") if isinstance(header, dict) else None
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "status": "invalid_objects_collection",
            "root_block_count": 0,
            "nested_instance_count": 0,
            "instances": [],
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

    blocks = {
        handle: record
        for handle, record in index.items()
        if handle not in duplicates and record.get("object") == "BLOCK_HEADER"
    }
    diagnostics: list[dict[str, Any]] = []
    diagnostic_count = 0

    def add_diagnostic(item: dict[str, Any]) -> None:
        nonlocal diagnostic_count
        diagnostic_count += 1
        if len(diagnostics) < max_instances:
            diagnostics.append(item)
    adjacency: dict[str, list[tuple[str, str, list[list[float]], str]]] = {
        handle: [] for handle in blocks
    }
    child_blocks: set[str] = set()

    for parent_handle, block in blocks.items():
        members = block.get("entities")
        if not isinstance(members, list):
            continue
        for member_index, raw_member in enumerate(members):
            insert_handle = _reference_target(raw_member, version)
            if insert_handle is None:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "member_index": member_index,
                    "status": "malformed_member_reference",
                })
                continue
            if insert_handle in duplicates:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "status": "ambiguous_duplicate_insert_handle",
                })
                continue
            insert = index.get(insert_handle)
            insert_kind = insert.get("entity") if isinstance(insert, dict) else None
            if not isinstance(insert_kind, str) or insert_kind not in {"INSERT", "MINSERT"}:
                continue
            target = _reference_target(insert.get("block_header"), version)
            if target is None:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "status": "missing_or_malformed_block_header_reference",
                })
                continue
            if target in duplicates:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "target_block_handle": target,
                    "status": "ambiguous_duplicate_block_header",
                })
                continue
            child = blocks.get(target)
            if child is None:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "target_block_handle": target,
                    "status": "unresolved_or_non_block_header_target",
                })
                continue
            required = ("ins_pt", "scale", "rotation")
            missing = [field for field in required if field not in insert]
            if missing:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "target_block_handle": target,
                    "status": "missing_transform_fields",
                    "missing_fields": missing,
                })
                continue
            if "base_pt" not in child:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "target_block_handle": target,
                    "status": "missing_block_base_point",
                })
                continue
            try:
                local_matrix = build_insert_matrix(
                    insertion_point=insert["ins_pt"],
                    scale=insert["scale"],
                    rotation_rad=insert["rotation"],
                    block_base_point=child["base_pt"],
                    extrusion=insert.get("extrusion"),
                )
            except (TypeError, ValueError, OverflowError) as exc:
                add_diagnostic({
                    "parent_block_handle": parent_handle,
                    "insert_handle": insert_handle,
                    "target_block_handle": target,
                    "status": "invalid_transform_fields",
                    "error": str(exc)[:240],
                })
                continue
            adjacency[parent_handle].append(
                (insert_handle, target, local_matrix, insert["entity"])
            )
            child_blocks.add(target)

    roots = sorted(set(blocks) - child_blocks)
    instances: list[dict[str, Any]] = []
    depth_limit_hits: list[dict[str, Any]] = []
    depth_limit_hit_count = 0
    cycle_paths: list[list[str]] = []
    cycle_path_count = 0
    recorded_cycles: set[tuple[str, ...]] = set()
    visited_paths = 0
    instance_limit_reached = False
    traversed_blocks: set[str] = set()
    orphan_component_roots: list[str] = []

    def walk(
        root: str,
        current: str,
        parent_matrix: list[list[float]],
        block_path: list[str],
        insert_path: list[str],
    ) -> None:
        nonlocal visited_paths, instance_limit_reached, depth_limit_hit_count, cycle_path_count
        traversed_blocks.add(current)
        for insert_handle, child_handle, local_matrix, entity_type in adjacency.get(current, []):
            if child_handle in block_path:
                start = block_path.index(child_handle)
                ring = block_path[start:]
                rotations = [tuple(ring[index:] + ring[:index]) for index in range(len(ring))]
                canonical = min(rotations) if rotations else ()
                if canonical and canonical not in recorded_cycles:
                    recorded_cycles.add(canonical)
                    cycle_path_count += 1
                    if len(cycle_paths) < max_instances:
                        cycle_paths.append(list(canonical) + [canonical[0]])
                continue
            if len(insert_path) >= max_depth:
                depth_limit_hit_count += 1
                if len(depth_limit_hits) < max_instances:
                    depth_limit_hits.append({
                        "root_block_handle": root,
                        "current_block_handle": current,
                        "insert_handle": insert_handle,
                        "child_block_handle": child_handle,
                        "depth": len(insert_path),
                    })
                continue
            try:
                composed = compose_affine(parent_matrix, local_matrix)
            except (TypeError, ValueError, OverflowError) as exc:
                add_diagnostic({
                    "root_block_handle": root,
                    "insert_handle": insert_handle,
                    "status": "matrix_composition_failed",
                    "error": str(exc)[:240],
                })
                continue
            if visited_paths >= max_instances:
                instance_limit_reached = True
                return
            visited_paths += 1
            instances.append({
                "root_block_handle": root,
                "parent_block_handle": current,
                "insert_handle": insert_handle,
                "insert_entity_type": entity_type,
                "child_block_handle": child_handle,
                "block_path": block_path + [child_handle],
                "insert_path": insert_path + [insert_handle],
                "root_to_child_matrix_4x4": composed,
                "array_cells_expanded": False,
            })
            walk(
                root,
                child_handle,
                composed,
                block_path + [child_handle],
                insert_path + [insert_handle],
            )

    identity = [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    for root in roots:
        walk(root, root, identity, [root], [])
    for component_root in sorted(blocks):
        if component_root in traversed_blocks:
            continue
        orphan_component_roots.append(component_root)
        walk(component_root, component_root, identity, [component_root], [])

    status = (
        "partial_instance_limit_reached" if instance_limit_reached
        else "partial_depth_limit_reached" if depth_limit_hit_count
        else "partial_cycle_detected" if cycle_path_count
        else "partial_diagnostics" if diagnostic_count
        else "ok"
    )
    return {
        "status": status,
        "file_version": version,
        "block_header_count": len(blocks),
        "root_block_count": len(roots),
        "root_block_handles": roots,
        "orphan_component_roots": orphan_component_roots,
        "nested_instance_count": len(instances),
        "instances": instances,
        "diagnostic_count": diagnostic_count,
        "diagnostics": diagnostics[:max_instances],
        "diagnostics_truncated": diagnostic_count > len(diagnostics),
        "cycle_path_count": cycle_path_count,
        "cycle_paths": cycle_paths,
        "cycle_paths_truncated": cycle_path_count > len(cycle_paths),
        "depth_limit": max_depth,
        "depth_limit_hit_count": depth_limit_hit_count,
        "depth_limit_hits": depth_limit_hits,
        "depth_limit_diagnostics_truncated": depth_limit_hit_count > len(depth_limit_hits),
        "instance_limit": max_instances,
        "instance_limit_reached": instance_limit_reached,
        "geometry_expansion_performed": False,
        "engineering_quantities_calculated": False,
    }
