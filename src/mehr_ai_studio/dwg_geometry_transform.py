"""Guarded primitive geometry transforms for nested DWG block instances.

Only LINE endpoints are currently supported. The caller must explicitly
establish that the endpoints are block-local WCS coordinates; this module
never infers coordinate semantics from an entity name or extrusion vector.
"""
from __future__ import annotations

import math
from typing import Any

from .dwg_insert_transform import transform_point


class GeometryTransformError(ValueError):
    """Raised when a primitive cannot be transformed without guessing."""


_SUPPORTED_VERSIONS = {"AC1015", "AC1018", "AC1021", "AC1024", "AC1027", "AC1032"}


def _point3(value: Any, field: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise GeometryTransformError(f"{field} must be a 3D coordinate")
    result: list[float] = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise GeometryTransformError(f"{field}[{index}] must be numeric")
        try:
            number = float(item)
        except OverflowError as exc:
            raise GeometryTransformError(f"{field}[{index}] is outside finite range") from exc
        if not math.isfinite(number):
            raise GeometryTransformError(f"{field}[{index}] must be finite")
        result.append(number)
    return result


def transform_primitive_record(
    record: dict[str, Any],
    matrix: list[list[float]],
    *,
    file_version: str,
    coordinate_semantics: str,
) -> dict[str, Any]:
    """Transform a LINE record only after explicit coordinate-semantic approval.

    The output is a derived preview. The input record is not mutated.
    Unsupported entities and uncertain semantics fail closed.
    """
    if not isinstance(record, dict):
        raise TypeError("record must be a dictionary")
    if not isinstance(file_version, str) or file_version not in _SUPPORTED_VERSIONS:
        raise GeometryTransformError("unsupported_or_unverified_file_version")
    if coordinate_semantics != "block_local_wcs":
        raise GeometryTransformError("coordinate_semantics_not_explicitly_verified")
    entity = record.get("entity")
    if entity != "LINE":
        raise GeometryTransformError(f"unsupported_entity_for_transform:{entity}")
    start = _point3(record.get("start"), "start")
    end = _point3(record.get("end"), "end")
    transformed_start = transform_point(matrix, start)
    transformed_end = transform_point(matrix, end)
    return {
        "source_handle": record.get("handle"),
        "entity_type": "LINE",
        "coordinate_space": "transformed_parent_block_wcs",
        "source_coordinate_semantics": coordinate_semantics,
        "file_version": file_version,
        "transform_status": "applied",
        "geometry": {
            "start": transformed_start,
            "end": transformed_end,
        },
        "source_geometry": {"start": start, "end": end},
    }
