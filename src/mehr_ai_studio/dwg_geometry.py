"""Conservative extraction of primitive geometry from LibreDWG JSON.

Coordinates remain exactly in the source-serialized coordinate space. This
module does not apply OCS/WCS transforms, units, block transforms, or scaling.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any


class GeometryRecordError(ValueError):
    """Raised internally when a supported entity lacks valid geometry fields."""


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GeometryRecordError(f"{field} must be a number")
    try:
        result = float(value)
    except OverflowError as exc:
        raise GeometryRecordError(f"{field} is outside the finite numeric range") from exc
    if not math.isfinite(result):
        raise GeometryRecordError(f"{field} must be finite")
    return result


def _vector(value: Any, field: str, dimensions: tuple[int, ...] = (2, 3)) -> list[float]:
    if not isinstance(value, list) or len(value) not in dimensions:
        raise GeometryRecordError(f"{field} must be a coordinate array")
    return [_number(item, f"{field}[{index}]") for index, item in enumerate(value)]


def _handle(record: dict[str, Any]) -> Any:
    raw = record.get("handle")
    if isinstance(raw, list) and len(raw) == 3:
        return raw[2]
    return raw


def _extract_record(record: dict[str, Any], source_index: int) -> dict[str, Any] | None:
    entity = record.get("entity")
    if not isinstance(entity, str):
        return None

    geometry: dict[str, Any]
    status = "source_values_extracted"
    if entity == "LINE":
        start = _vector(record.get("start"), "start")
        end = _vector(record.get("end"), "end")
        if len(start) != len(end):
            raise GeometryRecordError("LINE start/end dimensions differ")
        geometry = {"start": start, "end": end}

    elif entity == "CIRCLE":
        center = _vector(record.get("center"), "center")
        radius = _number(record.get("radius"), "radius")
        if radius <= 0:
            raise GeometryRecordError("CIRCLE radius must be positive")
        geometry = {"center": center, "radius": radius}

    elif entity == "ARC":
        center = _vector(record.get("center"), "center")
        radius = _number(record.get("radius"), "radius")
        start_angle = _number(record.get("start_angle"), "start_angle")
        end_angle = _number(record.get("end_angle"), "end_angle")
        if radius <= 0:
            raise GeometryRecordError("ARC radius must be positive")
        geometry = {
            "center": center,
            "radius": radius,
            "start_angle": start_angle,
            "end_angle": end_angle,
        }

    elif entity == "POINT":
        x = _number(record.get("x"), "x")
        y = _number(record.get("y"), "y")
        point = [x, y]
        if "z" in record:
            point.append(_number(record["z"], "z"))
        geometry = {"point": point}

    elif entity == "LWPOLYLINE":
        raw_points = record.get("points")
        if not isinstance(raw_points, list) or not raw_points:
            raise GeometryRecordError("LWPOLYLINE points must be a non-empty array")
        points = [
            _vector(point, f"points[{index}]", dimensions=(2,))
            for index, point in enumerate(raw_points)
        ]
        raw_bulges = record.get("bulges")
        bulges: list[float] | None = None
        if raw_bulges is None:
            status = "partial_curve_metadata"
        elif not isinstance(raw_bulges, list):
            raise GeometryRecordError("LWPOLYLINE bulges must be an array when present")
        elif len(raw_bulges) != len(points):
            raise GeometryRecordError("LWPOLYLINE bulge/vertex cardinality mismatch")
        else:
            bulges = [
                _number(value, f"bulges[{index}]")
                for index, value in enumerate(raw_bulges)
            ]
        raw_flag = record.get("flag")
        closed = (
            bool(raw_flag & 512)
            if isinstance(raw_flag, int) and not isinstance(raw_flag, bool)
            else None
        )
        geometry = {
            "points": points,
            "bulges": bulges,
            "closed": closed,
            "raw_flag": raw_flag,
            "raw_elevation": record.get("elevation"),
            "raw_extrusion": record.get("extrusion"),
        }

    else:
        return None

    return {
        "source_record_index": source_index,
        "source_handle": _handle(record),
        "entity_type": entity,
        "layer_reference": record.get("layer"),
        "coordinate_space": "source_serialized_coordinates_unverified",
        "transform_status": "not_applied",
        "unit_status": "not_verified",
        "geometry_status": status,
        "geometry": geometry,
    }


def extract_geometry_records(
    objects: list[Any],
    *,
    diagnostic_limit: int = 100,
) -> dict[str, Any]:
    """Extract supported primitive fields and report unsupported/malformed rows.

    The output intentionally contains no computed lengths, areas, angles,
    transformed coordinates, or engineering quantities.
    """
    if not isinstance(objects, list):
        raise TypeError("objects must be a list")
    if (
        isinstance(diagnostic_limit, bool)
        or not isinstance(diagnostic_limit, int)
        or diagnostic_limit < 0
    ):
        raise ValueError("diagnostic_limit must be a non-negative integer")

    records: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    unsupported: Counter[str] = Counter()
    malformed: Counter[str] = Counter()
    extracted: Counter[str] = Counter()
    supported = {"LINE", "CIRCLE", "ARC", "POINT", "LWPOLYLINE"}

    for index, source in enumerate(objects):
        if not isinstance(source, dict):
            continue
        entity = source.get("entity")
        if not isinstance(entity, str):
            continue
        if entity not in supported:
            unsupported[entity] += 1
            if len(diagnostics) < diagnostic_limit:
                diagnostics.append({
                    "source_record_index": index,
                    "entity_type": entity,
                    "status": "unsupported_entity_type",
                })
            continue
        try:
            extracted_record = _extract_record(source, index)
        except GeometryRecordError as exc:
            malformed[entity] += 1
            if len(diagnostics) < diagnostic_limit:
                diagnostics.append({
                    "source_record_index": index,
                    "source_handle": _handle(source),
                    "entity_type": entity,
                    "status": "malformed_geometry",
                    "reason": str(exc),
                })
            continue
        if extracted_record is not None:
            records.append(extracted_record)
            extracted[entity] += 1

    return {
        "coordinate_space": "source_serialized_coordinates_unverified",
        "transforms_applied": False,
        "units_verified": False,
        "quantity_calculations_performed": False,
        "supported_entity_types": sorted(supported),
        "extracted_record_count": len(records),
        "extracted_type_counts": dict(sorted(extracted.items())),
        "malformed_type_counts": dict(sorted(malformed.items())),
        "unsupported_type_counts": dict(sorted(unsupported.items())),
        "diagnostic_count": sum(malformed.values()) + sum(unsupported.values()),
        "diagnostics_truncated": (
            sum(malformed.values()) + sum(unsupported.values()) > len(diagnostics)
        ),
        "diagnostics": diagnostics,
        "records": records,
    }
