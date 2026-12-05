"""Conservative Object Coordinate System (OCS) basis and point transforms.

This module implements the Autodesk arbitrary-axis basis math only. It does
not decide which DWG entity fields are OCS versus WCS, apply elevation,
translate INSERT base points, compose block transforms, or normalize units.
Callers must establish entity coordinate semantics from version-pinned source
serialization before using these helpers on extracted records.
"""
from __future__ import annotations

import math
from typing import Any


class CoordinateTransformError(ValueError):
    """Raised when an OCS vector or point cannot be transformed safely."""


def _finite_vector(value: Any, field: str, dimensions: tuple[int, ...]) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) not in dimensions:
        raise CoordinateTransformError(f"{field} must contain {dimensions} coordinates")
    result: list[float] = []
    for index, item in enumerate(value):
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise CoordinateTransformError(f"{field}[{index}] must be a number")
        try:
            number = float(item)
        except OverflowError as exc:
            raise CoordinateTransformError(f"{field}[{index}] is outside the finite range") from exc
        if not math.isfinite(number):
            raise CoordinateTransformError(f"{field}[{index}] must be finite")
        result.append(number)
    return result


def _cross(a: list[float], b: list[float]) -> list[float]:
    return [
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    ]


def _unit(vector: list[float], field: str) -> list[float]:
    length = math.hypot(*vector)
    if not math.isfinite(length) or length == 0.0:
        raise CoordinateTransformError(f"{field} must be a non-zero finite vector")
    return [component / length for component in vector]


def ocs_basis(extrusion: Any = None) -> dict[str, list[float]]:
    """Return the right-handed OCS axes for a WCS extrusion/normal vector.

    The default extrusion is +Z. Axes follow Autodesk's arbitrary-axis
    algorithm, including its 1/64 polar-cap threshold.
    """
    raw = [0.0, 0.0, 1.0] if extrusion is None else _finite_vector(
        extrusion, "extrusion", (3,)
    )
    az = _unit(raw, "extrusion")
    if abs(az[0]) < 1.0 / 64.0 and abs(az[1]) < 1.0 / 64.0:
        ax = _unit(_cross([0.0, 1.0, 0.0], az), "OCS X axis")
    else:
        ax = _unit(_cross([0.0, 0.0, 1.0], az), "OCS X axis")
    ay = _unit(_cross(az, ax), "OCS Y axis")
    return {"x_axis": ax, "y_axis": ay, "z_axis": az}


def _point3(point: Any, field: str) -> list[float]:
    values = _finite_vector(point, field, (2, 3))
    if len(values) == 2:
        values.append(0.0)
    return values


def ocs_to_wcs(point: Any, extrusion: Any = None) -> list[float]:
    """Transform a 2D/3D OCS point to WCS; a 2D point has OCS z=0."""
    x, y, z = _point3(point, "point")
    basis = ocs_basis(extrusion)
    result = [
        x * basis["x_axis"][i] + y * basis["y_axis"][i] + z * basis["z_axis"][i]
        for i in range(3)
    ]
    if not all(math.isfinite(value) for value in result):
        raise CoordinateTransformError("transformed WCS point is not finite")
    return result


def wcs_to_ocs(point: Any, extrusion: Any = None) -> list[float]:
    """Transform a 2D/3D WCS point to OCS; a 2D point has WCS z=0."""
    values = _point3(point, "point")
    basis = ocs_basis(extrusion)
    result = [
        sum(values[i] * basis[axis][i] for i in range(3))
        for axis in ("x_axis", "y_axis", "z_axis")
    ]
    if not all(math.isfinite(value) for value in result):
        raise CoordinateTransformError("transformed OCS point is not finite")
    return result
