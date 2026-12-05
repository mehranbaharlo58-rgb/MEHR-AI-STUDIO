"""Version-aware handle indexing and reference audit for LibreDWG JSON.

Only known handle-reference field names are interpreted as references. Other
arrays (including coordinate arrays) are never guessed to be handles.
"""
from __future__ import annotations

from typing import Any

_REFERENCE_FIELDS = frozenset({
    "ownerhandle", "layer", "ltype", "material", "shadow", "plotstyle",
    "full_visualstyle", "face_visualstyle", "edge_visualstyle",
    "block_header", "xdicobjhandle",
    "block_entity", "first_entity", "last_entity", "endblk_entity",
    "layout", "entities", "inserts",
})

_REFERENCE_COLLECTION_FIELDS = frozenset({"entities", "inserts"})


def _object_handle(record: dict[str, Any]) -> str | None:
    raw = record.get("handle")
    if isinstance(raw, list) and len(raw) == 3:
        value = raw[2]
    elif isinstance(raw, (str, int)) and not isinstance(raw, bool):
        value = raw
    else:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return format(value, "X") if value >= 0 else None
    text = str(value).strip().upper()
    if not text:
        return None
    # String handles in LibreDWG JSON are hexadecimal identifiers.
    try:
        return format(int(text, 16), "X")
    except ValueError:
        return None


def _reference_target(value: Any, version: str | None) -> str | None:
    """Extract absolute target handle from a serialized reference.

    R13+ references use [code, size, value, absolute_ref]. R11/R12
    references use [size, r11_index, absolute_ref]. Null references are
    represented by zero absolute_ref and are ignored.
    """
    if not isinstance(value, list):
        return None
    # LibreDWG's JSON writer uses FORMAT_HREF11 under PRE(R_13b1),
    # and FORMAT_HREF for LATER_VERSIONS. The version enum maps AC1001
    # through AC1009 to pre-R13b1 releases; AC1010 is R13b1.
    legacy_pre_r13b1 = isinstance(version, str) and version in {
        "AC1001", "AC1002", "AC1003", "AC1004", "AC1005",
        "AC1006", "AC1007", "AC1008", "AC1009",
    }
    current_r13b1_or_later = isinstance(version, str) and version.startswith("AC10") and not legacy_pre_r13b1
    if legacy_pre_r13b1:
        if len(value) != 3 or any(
            isinstance(part, bool) or not isinstance(part, int) for part in value
        ):
            return None
        absolute = value[2]
    elif current_r13b1_or_later:
        if len(value) != 4 or any(
            isinstance(part, bool) or not isinstance(part, int) for part in value
        ):
            return None
        absolute = value[3]
    else:
        return None
    if absolute <= 0:
        return None
    return format(absolute, "X")


def audit_handle_references(parsed: dict[str, Any]) -> dict[str, Any]:
    """Index object handles and audit known serialized handle-reference fields."""
    fileheader = parsed.get("FILEHEADER")
    version = fileheader.get("version") if isinstance(fileheader, dict) else None
    objects = parsed.get("OBJECTS")
    if not isinstance(objects, list):
        return {
            "object_handle_index_count": 0,
            "records_without_object_handle_count": 0,
            "handle_reference_count": 0,
            "resolved_handle_reference_count": 0,
            "unresolved_handle_reference_count": 0,
            "unresolved_handle_references": [],
        }

    handle_index: dict[str, int] = {}
    records_without_handle = 0
    duplicate_handles: set[str] = set()
    for index, record in enumerate(objects):
        if not isinstance(record, dict):
            continue
        handle = _object_handle(record)
        if handle is None:
            records_without_handle += 1
            continue
        if handle in handle_index:
            duplicate_handles.add(handle)
        else:
            handle_index[handle] = index

    references: list[dict[str, Any]] = []

    def walk(value: Any, path: str, owner_index: int) -> None:
        if isinstance(value, dict):
            for key, child in value.items():
                child_path = f"{path}.{key}" if path else str(key)
                normalized_key = str(key).lower()
                if normalized_key in _REFERENCE_FIELDS:
                    candidates = (
                        enumerate(child)
                        if normalized_key in _REFERENCE_COLLECTION_FIELDS
                        and isinstance(child, list)
                        else [(None, child)]
                    )
                    for item_index, candidate in candidates:
                        target = _reference_target(candidate, version)
                        if target is None:
                            continue
                        target_index = handle_index.get(target)
                        ambiguous_target = target in duplicate_handles
                        target_record = (
                            objects[target_index]
                            if target_index is not None and not ambiguous_target
                            else None
                        )
                        reference = {
                            "source_object_index": owner_index,
                            "field": (
                                f"{child_path}[{item_index}]"
                                if item_index is not None else child_path
                            ),
                            "target_handle": target,
                            "target_object_index": (
                                target_index if target_record is not None else None
                            ),
                            "resolved": target_record is not None,
                            "resolution_status": (
                                "ambiguous_duplicate_target" if ambiguous_target
                                else "resolved" if target_record is not None
                                else "unresolved"
                            ),
                        }
                        if isinstance(target_record, dict):
                            target_kind = target_record.get("object") or target_record.get("entity")
                            target_name = target_record.get("name")
                            if isinstance(target_kind, str):
                                reference["target_object_kind"] = target_kind
                            if isinstance(target_name, str):
                                reference["target_name"] = target_name
                        references.append(reference)
                walk(child, child_path, owner_index)
        elif isinstance(value, list):
            for index, child in enumerate(value):
                walk(child, f"{path}[{index}]", owner_index)

    for index, record in enumerate(objects):
        if isinstance(record, dict):
            walk(record, "", index)

    unresolved = [item for item in references if item["resolution_status"] == "unresolved"]
    ambiguous = [
        item for item in references
        if item["resolution_status"] == "ambiguous_duplicate_target"
    ]
    return {
        "object_handle_index_count": len(handle_index),
        "records_without_object_handle_count": records_without_handle,
        "duplicate_object_handles": sorted(duplicate_handles),
        "handle_reference_count": len(references),
        "resolved_handle_reference_count": sum(item["resolved"] for item in references),
        "unresolved_handle_reference_count": len(unresolved),
        "ambiguous_handle_reference_count": len(ambiguous),
        "handle_references": references[:500],
        "handle_reference_list_truncated": len(references) > 500,
        "unresolved_handle_references": unresolved[:200],
        "unresolved_reference_list_truncated": len(unresolved) > 200,
        "ambiguous_handle_references": ambiguous[:200],
        "ambiguous_reference_list_truncated": len(ambiguous) > 200,
        "handle_reference_version_mode": (
            "pre-R13b1-three-element" if isinstance(version, str) and version in {
                "AC1001", "AC1002", "AC1003", "AC1004", "AC1005",
                "AC1006", "AC1007", "AC1008", "AC1009",
            }
            else "R13b1+-four-element" if isinstance(version, str) and version.startswith("AC10")
            and version not in {
                "AC1001", "AC1002", "AC1003", "AC1004", "AC1005",
                "AC1006", "AC1007", "AC1008", "AC1009",
            }
            else "unknown-version-no-reference-decoding"
        ),
    }
