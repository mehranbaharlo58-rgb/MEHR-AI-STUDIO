"""Conservative extraction of primitive geometry from LibreDWG JSON.

Coordinates remain in source-serialized coordinates. LWPOLYLINE bulges are
expanded into planar XY line/arc segment parameters only. OCS/WCS transforms,
units, block transforms, and engineering quantities are not applied.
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


def _finite(value: float, field: str) -> float:
    if not math.isfinite(value):
        raise GeometryRecordError(f"{field} is outside the finite numeric range")
    return value


def _vector(value: Any, field: str, dimensions: tuple[int, ...] = (2, 3)) -> list[float]:
    if not isinstance(value, list) or len(value) not in dimensions:
        raise GeometryRecordError(f"{field} must be a coordinate array")
    return [_number(item, f"{field}[{index}]") for index, item in enumerate(value)]


def _handle(record: dict[str, Any]) -> Any:
    # Preserve LibreDWG's serialized handle representation without guessing
    # which tuple member is the canonical handle value.
    return record.get("handle")


def _polyline_segments(
    points: list[list[float]], bulges: list[float], closed: bool,
) -> list[dict[str, Any]]:
    segment_count = len(points) if closed else max(0, len(points) - 1)
    segments: list[dict[str, Any]] = []
    for index in range(segment_count):
        start = points[index]
        end = points[(index + 1) % len(points)]
        bulge = bulges[index]
        dx = end[0] - start[0]
        dy = end[1] - start[1]
        chord = _finite(math.hypot(dx, dy), f"segments[{index}].chord")
        if chord == 0:
            if bulge != 0:
                raise GeometryRecordError(
                    f"bulges[{index}] cannot define an arc with coincident vertices"
                )
            segments.append({
                "index": index, "type": "degenerate", "start": start,
                "end": end, "length": 0.0, "bulge": 0.0,
            })
            continue
        if bulge == 0:
            segments.append({
                "index": index, "type": "line", "start": start,
                "end": end, "length": chord, "bulge": 0.0,
            })
            continue

        sweep = 4.0 * math.atan(bulge)
        abs_bulge = abs(bulge)
        radius = _finite(
            (chord / 4.0) * (abs_bulge + 1.0 / abs_bulge),
            f"segments[{index}].radius",
        )
        midpoint_x = start[0] + dx / 2.0
        midpoint_y = start[1] + dy / 2.0
        center_offset = _finite(
            (chord / 4.0) * (1.0 / bulge - bulge),
            f"segments[{index}].center_offset",
        )
        left_x = -dy / chord
        left_y = dx / chord
        center = [
            _finite(midpoint_x + left_x * center_offset, f"segments[{index}].center_x"),
            _finite(midpoint_y + left_y * center_offset, f"segments[{index}].center_y"),
        ]
        arc_length = _finite(radius * abs(sweep), f"segments[{index}].arc_length")
        segments.append({
            "index": index,
            "type": "arc",
            "start": start,
            "end": end,
            "center_xy": center,
            "radius": radius,
            "included_angle_rad": sweep,
            "direction": "counterclockwise" if bulge > 0 else "clockwise",
            "length": arc_length,
            "bulge": bulge,
        })
    return segments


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
        geometry = {
            "start": start,
            "end": end,
            "raw_thickness": record.get("thickness"),
            "raw_extrusion": record.get("extrusion"),
        }

    elif entity == "CIRCLE":
        center = _vector(record.get("center"), "center")
        radius = _number(record.get("radius"), "radius")
        if radius <= 0:
            raise GeometryRecordError("CIRCLE radius must be positive")
        geometry = {
            "center": center,
            "radius": radius,
            "raw_thickness": record.get("thickness"),
            "raw_extrusion": record.get("extrusion"),
        }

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
            "raw_thickness": record.get("thickness"),
            "raw_extrusion": record.get("extrusion"),
        }

    elif entity == "POINT":
        x = _number(record.get("x"), "x")
        y = _number(record.get("y"), "y")
        point = [x, y]
        if "z" in record:
            point.append(_number(record["z"], "z"))
        geometry = {
            "point": point,
            "raw_thickness": record.get("thickness"),
            "raw_extrusion": record.get("extrusion"),
        }

    elif entity == "LWPOLYLINE":
        raw_points = record.get("points")
        if not isinstance(raw_points, list) or not raw_points:
            raise GeometryRecordError("LWPOLYLINE points must be a non-empty array")
        points = [
            _vector(point, f"points[{index}]", dimensions=(2,))
            for index, point in enumerate(raw_points)
        ]
        raw_bulges = record.get("bulges")
        raw_flag = record.get("flag")
        flag_is_integer = isinstance(raw_flag, int) and not isinstance(raw_flag, bool)
        raw_flag_semantics_known = flag_is_integer and not record.get("flag_is_synthetic", False)
        has_num_bulges_flag = (
            bool(raw_flag & 16) if raw_flag_semantics_known else None
        )
        raw_num_bulges = record.get("num_bulges")
        no_declared_bulges = (
            raw_num_bulges is None
            or (
                isinstance(raw_num_bulges, int)
                and not isinstance(raw_num_bulges, bool)
                and raw_num_bulges == 0
            )
        )
        bulges: list[float] | None = None
        effective_bulges: list[float] | None = None
        bulge_alignment_status = "unavailable"
        if raw_bulges is None:
            if (
                raw_flag_semantics_known
                and not has_num_bulges_flag
                and no_declared_bulges
            ):
                # LibreDWG's FLAG_LWPOLYLINE_HAS_NUM_BULGES bit is 16.
                # When it is clear and no count is declared, absent bulges
                # mean straight segments; preserve the absent raw array.
                effective_bulges = [0.0] * len(points)
                bulge_alignment_status = "absent_by_flag_zero"
            else:
                status = "partial_curve_metadata"
        elif not isinstance(raw_bulges, list):
            raise GeometryRecordError("LWPOLYLINE bulges must be an array when present")
        else:
            bulges = [
                _number(value, f"bulges[{index}]")
                for index, value in enumerate(raw_bulges)
            ]
            if (
                not bulges
                and raw_flag_semantics_known
                and not has_num_bulges_flag
                and no_declared_bulges
            ):
                effective_bulges = [0.0] * len(points)
                bulge_alignment_status = "absent_by_flag_zero"
            elif (
                len(bulges) == len(points)
                and (
                    raw_num_bulges is None
                    or (
                        isinstance(raw_num_bulges, int)
                        and not isinstance(raw_num_bulges, bool)
                        and raw_num_bulges == len(bulges)
                    )
                )
            ):
                effective_bulges = bulges
                bulge_alignment_status = "count_matches_vertices"
            else:
                status = "partial_curve_metadata"
                bulge_alignment_status = "count_differs_from_vertices_unverified"

        # LibreDWG raw flags: HAS_NUM_BULGES=16 and CLOSED=512.
        # These are not DXF group-code 70's translated bit values.
        closed = bool(raw_flag & 512) if flag_is_integer else None
        if closed is None:
            status = "partial_curve_metadata"
        segments = None
        if effective_bulges is not None and closed is not None:
            segments = _polyline_segments(points, effective_bulges, closed)
        geometry = {
            "points": points,
            "bulges": bulges,
            "effective_bulges": effective_bulges,
            "closed": closed,
            "segments": segments,
            "segment_count": len(segments) if segments is not None else None,
            "raw_flag": raw_flag,
            "raw_flag_is_synthetic": bool(record.get("flag_is_synthetic", False)),
            "raw_elevation": record.get("elevation"),
            "raw_extrusion": record.get("extrusion"),
            "raw_thickness": record.get("thickness"),
            "raw_constant_width": record.get("const_width"),
            "raw_widths": record.get("widths"),
            "raw_vertexids": record.get("vertexids"),
            "raw_num_points": record.get("num_points"),
            "raw_num_bulges": raw_num_bulges,
            "bulge_alignment_status": bulge_alignment_status,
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
    record_limit: int = 20,
) -> dict[str, Any]:
    """Extract supported primitive fields and report unsupported/malformed rows.

    The output intentionally contains no transformed coordinates, unit
    conversion, or engineering quantities.
    """
    if not isinstance(objects, list):
        raise TypeError("objects must be a list")
    if (
        isinstance(diagnostic_limit, bool)
        or not isinstance(diagnostic_limit, int)
        or diagnostic_limit < 0
    ):
        raise ValueError("diagnostic_limit must be a non-negative integer")
    if (
        isinstance(record_limit, bool)
        or not isinstance(record_limit, int)
        or record_limit < 0
    ):
        raise ValueError("record_limit must be a non-negative integer")

    records: list[dict[str, Any]] = []
    bulge_status_counts: Counter[str] = Counter()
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
            extracted[entity] += 1
            if entity == "LWPOLYLINE":
                status = extracted_record["geometry"]["bulge_alignment_status"]
                bulge_status_counts[status] += 1
            if len(records) < record_limit:
                records.append(extracted_record)

    extracted_count = sum(extracted.values())
    return {
        "coordinate_space": "source_serialized_coordinates_unverified",
        "transforms_applied": False,
        "units_verified": False,
        "quantity_calculations_performed": False,
        "supported_entity_types": sorted(supported),
        "extracted_record_count": extracted_count,
        "extracted_type_counts": dict(sorted(extracted.items())),
        "record_preview_limit": record_limit,
        "record_preview_truncated": extracted_count > len(records),
        "lwpolyline_bulge_status_counts": dict(sorted(bulge_status_counts.items())),
        "malformed_type_counts": dict(sorted(malformed.items())),
        "unsupported_type_counts": dict(sorted(unsupported.items())),
        "diagnostic_count": sum(malformed.values()) + sum(unsupported.values()),
        "diagnostics_truncated": (
            sum(malformed.values()) + sum(unsupported.values()) > len(diagnostics)
        ),
        "diagnostics": diagnostics,
        "records": records,
    }
