"""Conservative BLOCK_HEADER / INSERT topology audit for LibreDWG JSON.

This module resolves graph topology only. It deliberately does not calculate
coordinates, OCS/WCS bases, insertion matrices, or engineering quantities.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from .dwg_handles import _object_handle, _reference_target

BLOCK_MEMBER_HANDLE_LIMIT = 100_000


def audit_block_insert_graph(parsed: dict[str, Any]) -> dict[str, Any]:
    """Resolve INSERT-to-BLOCK_HEADER links and nested block membership.

    The graph is built only from the known serialized fields:
    INSERT.block_header and BLOCK_HEADER.entities. Missing or ambiguous
    references are reported; they are never replaced with identity links.
    """
    fileheader = parsed.get("FILEHEADER")
    version = fileheader.get("version") if isinstance(fileheader, dict) else None
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "status": "invalid_objects_collection",
            "block_header_count": 0,
            "insert_count": 0,
            "resolved_insert_target_count": 0,
            "unresolved_insert_targets": [],
            "ambiguous_insert_targets": [],
            "nested_insert_edges": [],
            "cycle_paths": [],
            "block_membership_inventory": [],
        }

    handle_to_index: dict[str, int] = {}
    duplicate_handles: set[str] = set()
    for index, record in enumerate(objects):
        if not isinstance(record, dict):
            continue
        handle = _object_handle(record)
        if handle is None:
            continue
        if handle in handle_to_index:
            duplicate_handles.add(handle)
        else:
            handle_to_index[handle] = index

    def unique_target(raw: Any) -> tuple[str | None, int | None, str]:
        target = _reference_target(raw, version)
        if target is None:
            return None, None, "missing_or_malformed"
        if target in duplicate_handles:
            return target, None, "ambiguous_duplicate_target"
        index = handle_to_index.get(target)
        if index is None:
            return target, None, "unresolved"
        return target, index, "resolved"

    block_headers: dict[str, int] = {}
    inserts: dict[str, int] = {}
    for index, record in enumerate(objects):
        if not isinstance(record, dict):
            continue
        handle = _object_handle(record)
        if handle is None or handle in duplicate_handles:
            continue
        kind = record.get("object") or record.get("entity")
        if not isinstance(kind, str):
            continue
        if kind == "BLOCK_HEADER":
            block_headers[handle] = index
        elif kind in {"INSERT", "MINSERT"}:
            inserts[handle] = index

    unresolved_insert_targets: list[dict[str, Any]] = []
    ambiguous_insert_targets: list[dict[str, Any]] = []
    resolved_insert_targets: dict[str, str] = {}
    for insert_handle, index in inserts.items():
        record = objects[index]
        target, target_index, status = unique_target(record.get("block_header"))
        item = {
            "insert_handle": insert_handle,
            "target_block_handle": target,
            "status": status,
        }
        if status == "resolved" and target_index is not None:
            target_record = objects[target_index]
            target_kind = (
                target_record.get("object") or target_record.get("entity")
                if isinstance(target_record, dict) else None
            )
            if target_kind != "BLOCK_HEADER":
                item["status"] = "target_is_not_block_header"
                unresolved_insert_targets.append(item)
            else:
                resolved_insert_targets[insert_handle] = target
        elif status == "ambiguous_duplicate_target":
            ambiguous_insert_targets.append(item)
        else:
            unresolved_insert_targets.append(item)

    # Build directed edges: containing BLOCK_HEADER -> referenced child block.
    nested_edges: list[dict[str, str]] = []
    adjacency: dict[str, list[str]] = {handle: [] for handle in block_headers}
    unresolved_members: list[dict[str, Any]] = []
    block_membership_inventory: list[dict[str, Any]] = []
    for block_handle, index in block_headers.items():
        record = objects[index]
        members = record.get("entities")
        member_handles: list[str] = []
        member_type_counts: Counter[str] = Counter()
        resolved_member_occurrences = 0
        duplicate_member_reference_count = 0
        unresolved_member_reference_count = 0
        member_inventory_truncated = False
        seen_member_handles: set[str] = set()
        if isinstance(members, list):
            for member_index, raw_member in enumerate(members):
                member_handle, member_index_in_objects, member_status = unique_target(raw_member)
                if member_status != "resolved" or member_index_in_objects is None:
                    unresolved_member_reference_count += 1
                    unresolved_members.append({
                        "block_handle": block_handle,
                        "member_index": member_index,
                        "member_handle": member_handle,
                        "status": member_status,
                    })
                    continue
                resolved_member_occurrences += 1
                if member_handle in seen_member_handles:
                    duplicate_member_reference_count += 1
                elif len(seen_member_handles) < BLOCK_MEMBER_HANDLE_LIMIT:
                    seen_member_handles.add(member_handle)
                    member_handles.append(member_handle)
                else:
                    member_inventory_truncated = True
                member_record = objects[member_index_in_objects]
                if not isinstance(member_record, dict):
                    continue
                member_kind = member_record.get("entity") or member_record.get("object")
                if isinstance(member_kind, str) and member_kind.strip():
                    member_type_counts[member_kind.strip()] += 1
                if not isinstance(member_kind, str) or member_kind not in {"INSERT", "MINSERT"}:
                    continue
                child_block = resolved_insert_targets.get(member_handle)
                if child_block is None:
                    continue
                nested_edges.append({
                    "parent_block_handle": block_handle,
                    "insert_handle": member_handle,
                    "child_block_handle": child_block,
                })
                adjacency[block_handle].append(child_block)

        sorted_member_handles = sorted(member_handles)
        block_name = record.get("name")
        block_membership_inventory.append({
            "block_handle": block_handle,
            "block_name": block_name if isinstance(block_name, str) else None,
            "member_occurrence_count": len(members) if isinstance(members, list) else None,
            "resolved_member_occurrence_count": resolved_member_occurrences,
            "unique_resolved_member_handle_count": (
                None if member_inventory_truncated else len(sorted_member_handles)
            ),
            "member_handle_inventory": sorted_member_handles,
            "member_handle_inventory_truncated": member_inventory_truncated,
            "duplicate_member_reference_count": duplicate_member_reference_count,
            "duplicate_member_reference_count_complete": not member_inventory_truncated,
            "unresolved_member_reference_count": unresolved_member_reference_count,
            "member_type_counts": dict(sorted(member_type_counts.items())),
            "inventory_status": "ok" if isinstance(members, list) else "unavailable",
        })

    # Detect directed cycles without expanding geometry or applying transforms.
    cycle_paths: list[list[str]] = []
    depth_limit_hits: list[str] = []
    graph_depth_limit = 256
    state: dict[str, int] = {}
    stack: list[str] = []
    recorded: set[tuple[str, ...]] = set()

    def visit(node: str) -> None:
        if len(stack) >= graph_depth_limit:
            depth_limit_hits.append(node)
            state[node] = 2
            return
        state[node] = 1
        stack.append(node)
        for child in adjacency.get(node, []):
            child_state = state.get(child, 0)
            if child_state == 0:
                visit(child)
            elif child_state == 1:
                start = stack.index(child)
                path = stack[start:] + [child]
                ring = path[:-1]
                rotations = [tuple(ring[i:] + ring[:i]) for i in range(len(ring))]
                canonical = min(rotations) if rotations else ()
                if canonical not in recorded:
                    recorded.add(canonical)
                    cycle_paths.append(list(canonical) + [canonical[0]])
        stack.pop()
        state[node] = 2

    for block_handle in sorted(adjacency):
        if state.get(block_handle, 0) == 0:
            visit(block_handle)

    return {
        "status": "ok",
        "file_version": version,
        "block_header_count": len(block_headers),
        "insert_count": len(inserts),
        "resolved_insert_target_count": len(resolved_insert_targets),
        "unresolved_insert_targets": unresolved_insert_targets,
        "ambiguous_insert_targets": ambiguous_insert_targets,
        "nested_insert_edge_count": len(nested_edges),
        "nested_insert_edges": nested_edges,
        "unresolved_block_members": unresolved_members,
        "block_membership_inventory": sorted(
            block_membership_inventory, key=lambda item: item["block_handle"]
        ),
        "block_member_handle_limit": BLOCK_MEMBER_HANDLE_LIMIT,
        "cycle_paths": cycle_paths,
        "graph_depth_limit": graph_depth_limit,
        "depth_limit_hits": depth_limit_hits,
        "geometry_expansion_performed": False,
        "transforms_applied": False,
        "coordinate_space": "not_computed",
    }
