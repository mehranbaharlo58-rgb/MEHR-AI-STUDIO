"""Read-only DXF intake and deterministic geometry inventory.

This module extracts source metadata and basic geometric measurements. It is
not a BOQ engine: it does not infer construction meaning, scale, material,
reinforcement, or quantities from drawing conventions.
"""
from __future__ import annotations

import hashlib
import math
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

import ezdxf
from ezdxf import bbox

MAX_DXF_BYTES = 50 * 1024 * 1024

_UNIT_NAMES = {
    0: "unitless",
    1: "inch",
    2: "foot",
    3: "mile",
    4: "millimeter",
    5: "centimeter",
    6: "meter",
    7: "kilometer",
    8: "microinch",
    9: "mil",
    10: "yard",
    11: "angstrom",
    12: "nanometer",
    13: "micron",
    14: "decimeter",
    15: "decameter",
    16: "hectometer",
    17: "gigameter",
    18: "astronomical_unit",
    19: "light_year",
    20: "parsec",
}

_MEASURED_TYPES = {"LINE", "CIRCLE", "ARC", "LWPOLYLINE", "POLYLINE"}


class DXFAnalysisError(ValueError):
    """Raised when a DXF file cannot be safely analyzed."""


def _round(value: float) -> float:
    return round(float(value), 6)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _arc_length(entity: Any) -> float:
    radius = float(entity.dxf.radius)
    sweep = (float(entity.dxf.end_angle) - float(entity.dxf.start_angle)) % 360.0
    return radius * math.radians(sweep)


def _polyline_length(entity: Any) -> float:
    """Measure virtual LINE/ARC segments, including LWPOLYLINE bulges."""
    total = 0.0
    measured_segments = 0
    for segment in entity.virtual_entities():
        kind = segment.dxftype().upper()
        if kind == "LINE":
            total += segment.dxf.start.distance(segment.dxf.end)
            measured_segments += 1
        elif kind == "ARC":
            total += _arc_length(segment)
            measured_segments += 1
        else:
            raise ValueError(f"unsupported_polyline_segment:{kind}")
    if not measured_segments and len(entity):
        raise ValueError("polyline_has_no_measurable_segments")
    return total


def analyze_dxf_file(file_path: str | Path, *, max_bytes: int = MAX_DXF_BYTES) -> dict[str, Any]:
    """Return a read-only inventory of a DXF file and supported geometry.

    Lengths and areas remain in drawing units. Unitless or incorrectly declared
    drawings are never silently converted to metric quantities.
    """
    path = Path(file_path)
    if path.suffix.lower() != ".dxf":
        raise DXFAnalysisError("Only .dxf files are accepted by this intake stage.")
    try:
        stat = path.stat()
    except OSError as exc:
        raise DXFAnalysisError("The DXF file could not be accessed.") from exc
    if not path.is_file() or stat.st_size <= 0:
        raise DXFAnalysisError("The DXF file is empty or is not a regular file.")
    if isinstance(max_bytes, bool) or not isinstance(max_bytes, int) or max_bytes < 1:
        raise ValueError("max_bytes must be a positive integer")
    if stat.st_size > max_bytes:
        raise DXFAnalysisError(f"DXF file exceeds the {max_bytes}-byte intake limit.")

    try:
        doc = ezdxf.readfile(path)
    except (OSError, ezdxf.DXFStructureError) as exc:
        raise DXFAnalysisError("The file is not a readable DXF or its structure is invalid.") from exc

    modelspace = doc.modelspace()
    type_counts: Counter[str] = Counter()
    layer_counts: Counter[str] = Counter()
    length_totals: defaultdict[str, float] = defaultdict(float)
    circle_area_total = 0.0
    diagnostics: list[str] = []
    entity_total = 0

    for entity in modelspace:
        entity_total += 1
        kind = entity.dxftype().upper()
        layer = entity.dxf.get("layer", "0") or "0"
        type_counts[kind] += 1
        layer_counts[layer] += 1
        try:
            if kind == "LINE":
                length_totals["line_length"] += entity.dxf.start.distance(entity.dxf.end)
            elif kind == "CIRCLE":
                radius = float(entity.dxf.radius)
                if radius < 0:
                    diagnostics.append(f"negative_circle_radius:{entity.dxf.handle}")
                    continue
                length_totals["circle_circumference"] += 2.0 * math.pi * radius
                circle_area_total += math.pi * radius * radius
            elif kind == "ARC":
                length_totals["arc_length"] += _arc_length(entity)
            elif kind in {"LWPOLYLINE", "POLYLINE"}:
                length_totals["polyline_length"] += _polyline_length(entity)
        except (ArithmeticError, AttributeError, TypeError, ValueError) as exc:
            diagnostics.append(f"measurement_unavailable:{kind}:{entity.dxf.get('handle', 'unknown')}:{type(exc).__name__}")

    try:
        extents = bbox.extents(modelspace)
        if extents.has_data:
            bounds = {
                "min": [_round(v) for v in extents.extmin],
                "max": [_round(v) for v in extents.extmax],
            }
        else:
            bounds = None
    except Exception as exc:  # noqa: BLE001 - malformed/unsupported geometry must not hide the inventory
        bounds = None
        diagnostics.append(f"extents_unavailable:{type(exc).__name__}")

    unit_code = doc.header.get("$INSUNITS", 0)
    try:
        unit_code = int(unit_code)
    except (TypeError, ValueError):
        unit_code = 0
    unit_name = _UNIT_NAMES.get(unit_code, "unknown")

    layers = [
        {"name": layer.dxf.name, "entity_count": layer_counts.get(layer.dxf.name, 0)}
        for layer in doc.layers
    ]
    unsupported_types = sorted(set(type_counts) - _MEASURED_TYPES)

    return {
        "ok": True,
        "analysis_type": "dxf_geometry_inventory",
        "source": {
            "file_name": path.name,
            "size_bytes": stat.st_size,
            "sha256": _sha256(path),
            "dxf_version": doc.dxfversion,
        },
        "units": {"code": unit_code, "name": unit_name, "verified": unit_code != 0},
        "modelspace": {
            "entity_count": entity_total,
            "entity_types": dict(sorted(type_counts.items())),
            "layers": layers,
            "extents": bounds,
        },
        "geometry_totals": {
            **{key: _round(value) for key, value in sorted(length_totals.items())},
            "circle_area": _round(circle_area_total),
            "length_unit": unit_name,
            "area_unit": f"square_{unit_name}" if unit_name != "unitless" else "square_drawing_units",
        },
        "diagnostics": diagnostics,
        "limitations": [
            "This is a read-only DXF inventory, not a construction quantity takeoff or BOQ.",
            "Measurements are geometric totals in drawing units; scale, material, reinforcement, and construction meaning are not inferred.",
            "Only LINE, CIRCLE, ARC, LWPOLYLINE, and POLYLINE contribute to geometry totals.",
            "Blocks, dimensions, hatches, text, and other entities are counted but not expanded into quantities.",
            "A declared DXF unit is metadata and is not independently verified against the drawing.",
        ],
        "status": "partial" if diagnostics or unsupported_types else "inventory_complete",
        "unmeasured_entity_types": unsupported_types,
    }
