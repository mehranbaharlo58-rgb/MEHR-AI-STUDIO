"""Explicit 3D affine transforms for DXF/DWG INSERT records.

The matrix convention is column-vector affine form. An INSERT maps block
coordinates to WCS as:
T(OCS insertion point in WCS) * OCS basis * Rz(rotation) * S(scale) *
T(-block base point).

This helper does not parse serialized LibreDWG records or infer field
coordinate semantics. Callers must validate the source schema/version first.
"""
from __future__ import annotations

import math
from typing import Any

from .dwg_coordinates import (
    CoordinateTransformError,
    _finite_vector,
    ocs_basis,
    ocs_to_wcs,
)

Matrix4 = list[list[float]]


def _finite_number(value: Any, field: str) -> float:
    values = _finite_vector([value], field, (1,))
    return values[0]


def _identity() -> Matrix4:
    return [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]


def _multiply(left: Matrix4, right: Matrix4) -> Matrix4:
    result = [
        [
            sum(left[row][k] * right[k][column] for k in range(4))
            for column in range(4)
        ]
        for row in range(4)
    ]
    if not all(math.isfinite(value) for row in result for value in row):
        raise CoordinateTransformError("affine matrix multiplication overflowed")
    return result


def compose_affine(parent: Matrix4, child: Matrix4) -> Matrix4:
    """Compose transforms so the child is applied first, then the parent."""
    _validate_matrix(parent, "parent")
    _validate_matrix(child, "child")
    return _multiply(parent, child)


def _validate_matrix(matrix: Any, field: str) -> None:
    if not isinstance(matrix, list) or len(matrix) != 4:
        raise CoordinateTransformError(f"{field} matrix must be 4x4")
    for row_index, row in enumerate(matrix):
        if not isinstance(row, list) or len(row) != 4:
            raise CoordinateTransformError(f"{field}[{row_index}] must have 4 values")
        for column_index, value in enumerate(row):
            _finite_number(value, f"{field}[{row_index}][{column_index}]")
    if matrix[3] != [0.0, 0.0, 0.0, 1.0]:
        raise CoordinateTransformError(f"{field} must be an affine 4x4 matrix")


def build_insert_matrix(
    insertion_point: Any,
    scale: Any = (1.0, 1.0, 1.0),
    rotation_rad: Any = 0.0,
    block_base_point: Any = (0.0, 0.0, 0.0),
    extrusion: Any = None,
) -> Matrix4:
    """Build block-local to WCS matrix for one INSERT with explicit fields."""
    insertion = _finite_vector(insertion_point, "insertion_point", (2, 3))
    if len(insertion) == 2:
        insertion.append(0.0)
    scales = _finite_vector(scale, "scale", (3,))
    base = _finite_vector(block_base_point, "block_base_point", (3,))
    angle = _finite_number(rotation_rad, "rotation_rad")

    basis = ocs_basis(extrusion)
    c, s = math.cos(angle), math.sin(angle)
    rotation = [
        [c, -s, 0.0, 0.0],
        [s, c, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    scaling = [
        [scales[0], 0.0, 0.0, 0.0],
        [0.0, scales[1], 0.0, 0.0],
        [0.0, 0.0, scales[2], 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    orientation = [
        [basis["x_axis"][0], basis["y_axis"][0], basis["z_axis"][0], 0.0],
        [basis["x_axis"][1], basis["y_axis"][1], basis["z_axis"][1], 0.0],
        [basis["x_axis"][2], basis["y_axis"][2], basis["z_axis"][2], 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    origin = ocs_to_wcs(insertion, extrusion)
    translation = _identity()
    translation[0][3], translation[1][3], translation[2][3] = origin
    base_offset = _identity()
    base_offset[0][3], base_offset[1][3], base_offset[2][3] = (
        -base[0], -base[1], -base[2]
    )

    result = _multiply(translation, orientation)
    result = _multiply(result, rotation)
    result = _multiply(result, scaling)
    result = _multiply(result, base_offset)
    return result


def transform_point(matrix: Matrix4, point: Any) -> list[float]:
    """Apply a validated affine matrix to a 2D/3D point."""
    _validate_matrix(matrix, "matrix")
    values = _finite_vector(point, "point", (2, 3))
    if len(values) == 2:
        values.append(0.0)
    result = [
        sum(matrix[row][column] * values[column] for column in range(3))
        + matrix[row][3]
        for row in range(3)
    ]
    if not all(math.isfinite(value) for value in result):
        raise CoordinateTransformError("transformed point is not finite")
    return result



def build_minsert_cell_matrix(
    insertion_point: Any,
    scale: Any,
    rotation_rad: Any,
    block_base_point: Any,
    *,
    row: int,
    column: int,
    row_spacing: Any,
    column_spacing: Any,
    extrusion: Any = None,
) -> Matrix4:
    """Build one MINSERT cell transform; spacing is rotated but not scaled."""
    for value, field in ((row, "row"), (column, "column")):
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise CoordinateTransformError(f"{field} index must be a non-negative integer")
    row_step = _finite_number(row_spacing, "row_spacing")
    column_step = _finite_number(column_spacing, "column_spacing")
    offset = [column * column_step, row * row_step, 0.0]
    if not all(math.isfinite(value) for value in offset):
        raise CoordinateTransformError("MINSERT array offset overflowed")

    # INSERT base transform is T(ins) * OCS * R * S * T(-base).
    # MINSERT cell spacing belongs in the rotated, unscaled frame:
    # T(ins) * OCS * R * T(offset) * S * T(-base).
    base = build_insert_matrix(
        insertion_point=insertion_point,
        scale=scale,
        rotation_rad=rotation_rad,
        block_base_point=block_base_point,
        extrusion=extrusion,
    )
    scales = _finite_vector(scale, "scale", (3,))
    angle = _finite_number(rotation_rad, "rotation_rad")
    basis = ocs_basis(extrusion)
    c, s = math.cos(angle), math.sin(angle)
    rotation = [
        [c, -s, 0.0, 0.0],
        [s, c, 0.0, 0.0],
        [0.0, 0.0, 1.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    orientation = [
        [basis["x_axis"][0], basis["y_axis"][0], basis["z_axis"][0], 0.0],
        [basis["x_axis"][1], basis["y_axis"][1], basis["z_axis"][1], 0.0],
        [basis["x_axis"][2], basis["y_axis"][2], basis["z_axis"][2], 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    array_translation = _identity()
    array_translation[0][3], array_translation[1][3], array_translation[2][3] = offset
    scaling = [
        [scales[0], 0.0, 0.0, 0.0],
        [0.0, scales[1], 0.0, 0.0],
        [0.0, 0.0, scales[2], 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ]
    base_values = _finite_vector(block_base_point, "block_base_point", (3,))
    base_translation = _identity()
    base_translation[0][3], base_translation[1][3], base_translation[2][3] = (
        -base_values[0], -base_values[1], -base_values[2]
    )
    origin = _finite_vector(insertion_point, "insertion_point", (2, 3))
    if len(origin) == 2:
        origin.append(0.0)
    world_origin = ocs_to_wcs(origin, extrusion)
    translation = _identity()
    translation[0][3], translation[1][3], translation[2][3] = world_origin

    result = _multiply(translation, orientation)
    result = _multiply(result, rotation)
    result = _multiply(result, array_translation)
    result = _multiply(result, scaling)
    result = _multiply(result, base_translation)
    # Keep the reference base matrix calculation exercised for finite checks.
    _validate_matrix(base, "base")
    return result
