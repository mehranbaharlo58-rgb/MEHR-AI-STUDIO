"""Adapter for the normalized entity records emitted by MEHRAN-DWG-Android.

This ports the project's viewer-entity field mapping as an interoperability
adapter; it does not import the Android app, LibreDWG, or WASM engine.
Coordinates remain unverified viewer coordinates. In particular, the Android
viewer mapping omits LWPOLYLINE bulges and maps MTEXT to TEXT, so this adapter
must not be treated as a lossless DWG interchange format.
"""
from __future__ import annotations

import math
from collections import Counter
from typing import Any

from .dwg_geometry import extract_geometry_records

ADAPTER_SCHEMA = "mehran-dwg-viewer-entity-adapter-v1"
DEFAULT_MAX_ENTITIES = 2_000_000


def _xy_or_xyz(value: Any) -> list[Any] | None:
    if isinstance(value, dict):
        if "x" not in value or "y" not in value:
            return None
        result = [value["x"], value["y"]]
        if "z" in value:
            result.append(value["z"])
        return result
    if isinstance(value, list) and len(value) in (2, 3):
        return list(value)
    return None


def _polyline_xy(value: Any) -> list[Any] | None:
    point = _xy_or_xyz(value)
    return point[:2] if point is not None else None


def _degrees_to_radians(value: Any) -> Any:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return value
    try:
        numeric = float(value)
    except OverflowError:
        return value
    if not math.isfinite(numeric):
        return value
    return math.radians(numeric)


def _viewer_record(entity: dict[str, Any]) -> tuple[dict[str, Any] | None, int]:
    raw_type = entity.get("type")
    if not isinstance(raw_type, str) or not raw_type.strip():
        return None, 0
    kind = raw_type.strip().upper()
    record: dict[str, Any] = {
        "entity": kind,
        "handle": entity.get("handle"),
        "layer": entity.get("layer"),
    }
    nonzero_polyline_z = 0

    if kind == "LINE":
        record["start"] = _xy_or_xyz(entity.get("start"))
        record["end"] = _xy_or_xyz(entity.get("end"))
    elif kind == "CIRCLE":
        record["center"] = _xy_or_xyz(entity.get("center"))
        record["radius"] = entity.get("radius")
    elif kind == "ARC":
        record["center"] = _xy_or_xyz(entity.get("center"))
        record["radius"] = entity.get("radius")
        # MEHRAN-DWG-Android's worker converts LibreDWG radians to viewer degrees.
        record["start_angle"] = _degrees_to_radians(entity.get("startAngle"))
        record["end_angle"] = _degrees_to_radians(entity.get("endAngle"))
    elif kind == "POINT":
        point = _xy_or_xyz(entity.get("point"))
        if point is not None and len(point) >= 2:
            record["x"], record["y"] = point[:2]
            if len(point) == 3:
                record["z"] = point[2]
    elif kind in {"LWPOLYLINE", "POLYLINE"}:
        raw_points = entity.get("points")
        if isinstance(raw_points, list):
            points = []
            for item in raw_points:
                full_point = _xy_or_xyz(item)
                if full_point is None:
                    points.append(None)
                    continue
                if len(full_point) == 3:
                    z = full_point[2]
                    if isinstance(z, (int, float)) and not isinstance(z, bool):
                        try:
                            nonzero_polyline_z += int(math.isfinite(float(z)) and float(z) != 0.0)
                        except OverflowError:
                            nonzero_polyline_z += 1
                    else:
                        nonzero_polyline_z += 1
                points.append(_polyline_xy(item))
            record["points"] = points
        if isinstance(entity.get("closed"), bool):
            # This flag is synthesized from viewer metadata, not copied from
            # LibreDWG's raw DWG flag word. Keep that provenance explicit so
            # the geometry extractor does not infer absent bulges from it.
            record["flag"] = 512 if entity["closed"] else 0
            record["flag_is_synthetic"] = True
    else:
        # Keep the symbolic type so the shared geometry inventory counts it
        # as unsupported rather than silently dropping it.
        pass

    return record, nonzero_polyline_z


def adapt_viewer_entities(
    entities: list[Any],
    *,
    diagnostic_limit: int = 100,
    record_limit: int = 20,
    max_entities: int = DEFAULT_MAX_ENTITIES,
) -> dict[str, Any]:
    """Adapt Android viewer entities into MEHR's conservative geometry inventory."""
    if not isinstance(entities, list):
        raise TypeError("entities must be a list")
    for name, value in (
        ("diagnostic_limit", diagnostic_limit),
        ("record_limit", record_limit),
        ("max_entities", max_entities),
    ):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if max_entities == 0:
        raise ValueError("max_entities must be greater than zero")
    if len(entities) > max_entities:
        raise ValueError(f"viewer entity count exceeds the {max_entities}-entity limit")

    records: list[dict[str, Any]] = []
    input_type_counts: Counter[str] = Counter()
    diagnostics: list[dict[str, Any]] = []
    diagnostic_count = 0
    nonzero_polyline_z_count = 0

    for index, entity in enumerate(entities):
        if not isinstance(entity, dict):
            diagnostic_count += 1
            if len(diagnostics) < diagnostic_limit:
                diagnostics.append({
                    "source_index": index,
                    "status": "invalid_viewer_entity_record",
                })
            continue
        kind = entity.get("type")
        if isinstance(kind, str) and kind.strip():
            input_type_counts[kind.strip().upper()] += 1
        record, z_count = _viewer_record(entity)
        nonzero_polyline_z_count += z_count
        if record is None:
            diagnostic_count += 1
            if len(diagnostics) < diagnostic_limit:
                diagnostics.append({
                    "source_index": index,
                    "status": "missing_or_invalid_entity_type",
                })
            continue
        records.append(record)

    geometry = extract_geometry_records(
        records,
        diagnostic_limit=diagnostic_limit,
        record_limit=record_limit,
    )
    return {
        "ok": True,
        "schema": ADAPTER_SCHEMA,
        "source_project": "MEHRAN-DWG-Android",
        "source_mapping": "mehran-dwg/src/dwg.worker.js::toViewerEntity",
        "input_entity_count": len(entities),
        "adapted_record_count": len(records),
        "input_entity_type_counts": dict(sorted(input_type_counts.items())),
        "coordinate_semantics": "viewer_normalized_coordinates_unverified",
        "arc_angle_conversion": "degrees_to_radians",
        "polyline_bulges_preserved": False,
        "nonzero_or_unverified_polyline_z_vertex_count": nonzero_polyline_z_count,
        "source_mapping_diagnostic_count": diagnostic_count,
        "source_mapping_diagnostics": diagnostics,
        "source_mapping_diagnostics_truncated": diagnostic_count > len(diagnostics),
        "geometry_inventory": geometry,
        "engineering_quantities_calculated": False,
        "native_dwg_write_performed": False,
    }
