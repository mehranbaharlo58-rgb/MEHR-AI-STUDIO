import math

import pytest

from mehr_ai_studio.dwg_coordinates import CoordinateTransformError
from mehr_ai_studio.dwg_insert_transform import (
    build_insert_matrix,
    compose_affine,
    transform_point,
)


def test_identity_insert_preserves_block_coordinates_and_offsets_insertion():
    matrix = build_insert_matrix([10.0, 20.0, 3.0])
    assert transform_point(matrix, [1.0, 2.0, 4.0]) == [11.0, 22.0, 7.0]


def test_insert_rotation_and_non_uniform_scale_are_applied_in_local_axes():
    matrix = build_insert_matrix(
        [10.0, 0.0, 0.0],
        scale=[2.0, 3.0, 4.0],
        rotation_rad=math.pi / 2.0,
    )
    result = transform_point(matrix, [1.0, 1.0, 1.0])
    assert result == pytest.approx([7.0, 2.0, 4.0])


def test_insert_block_base_point_is_translated_to_insertion_point():
    matrix = build_insert_matrix(
        [100.0, 200.0, 0.0],
        block_base_point=[10.0, 20.0, 5.0],
    )
    assert transform_point(matrix, [10.0, 20.0, 5.0]) == pytest.approx(
        [100.0, 200.0, 0.0]
    )


def test_insert_negative_scale_mirrors_geometry():
    matrix = build_insert_matrix([5.0, 7.0, 0.0], scale=[-2.0, 1.0, 1.0])
    assert transform_point(matrix, [3.0, 4.0, 0.0]) == pytest.approx(
        [-1.0, 11.0, 0.0]
    )


def test_insert_oblique_extrusion_maps_local_plane_into_wcs():
    matrix = build_insert_matrix(
        [0.0, 0.0, 0.0],
        extrusion=[1.0, 0.0, 0.0],
    )
    assert transform_point(matrix, [2.0, 3.0, 4.0]) == pytest.approx(
        [4.0, 2.0, 3.0]
    )


def test_nested_transform_composition_applies_child_then_parent():
    parent = build_insert_matrix([100.0, 0.0, 0.0], scale=[2.0, 2.0, 2.0])
    child = build_insert_matrix([10.0, 0.0, 0.0])
    combined = compose_affine(parent, child)
    assert transform_point(combined, [1.0, 0.0, 0.0]) == pytest.approx(
        [122.0, 0.0, 0.0]
    )


def test_rejects_non_finite_scale_and_invalid_affine_matrix():
    with pytest.raises(CoordinateTransformError):
        build_insert_matrix([0.0, 0.0, 0.0], scale=[1.0, float("inf"), 1.0])
    with pytest.raises(CoordinateTransformError):
        transform_point([[1.0, 0.0], [0.0, 1.0]], [1.0, 2.0])



def test_minsert_spacing_is_rotated_but_not_scaled():
    from mehr_ai_studio.dwg_insert_transform import build_minsert_cell_matrix

    matrix = build_minsert_cell_matrix(
        [0.0, 0.0, 0.0],
        [2.0, 3.0, 1.0],
        math.pi / 2.0,
        [0.0, 0.0, 0.0],
        row=0,
        column=1,
        row_spacing=7.0,
        column_spacing=5.0,
    )
    assert transform_point(matrix, [0.0, 0.0, 0.0]) == pytest.approx([0.0, 5.0, 0.0])
    assert transform_point(matrix, [1.0, 0.0, 0.0]) == pytest.approx([0.0, 7.0, 0.0])


def test_minsert_row_spacing_uses_rotated_unscaled_frame():
    from mehr_ai_studio.dwg_insert_transform import build_minsert_cell_matrix

    matrix = build_minsert_cell_matrix(
        [0.0, 0.0, 0.0],
        [2.0, 3.0, 1.0],
        math.pi / 2.0,
        [0.0, 0.0, 0.0],
        row=1,
        column=0,
        row_spacing=7.0,
        column_spacing=5.0,
    )
    assert transform_point(matrix, [0.0, 0.0, 0.0]) == pytest.approx([-7.0, 0.0, 0.0])


def test_minsert_cell_rejects_negative_or_non_integer_indices():
    from mehr_ai_studio.dwg_insert_transform import build_minsert_cell_matrix

    with pytest.raises(CoordinateTransformError):
        build_minsert_cell_matrix(
            [0.0, 0.0, 0.0], [1.0, 1.0, 1.0], 0.0, [0.0, 0.0, 0.0],
            row=-1, column=0, row_spacing=1.0, column_spacing=1.0,
        )


def test_minsert_cell_matches_rotated_ocs_offset_before_insert_transform():
    from mehr_ai_studio.dwg_insert_transform import build_minsert_cell_matrix

    insertion = [10.0, 20.0, 3.0]
    scale = [2.0, 3.0, 1.5]
    angle = math.pi / 2.0
    base = [1.0, 2.0, 0.5]
    extrusion = [1.0, 2.0, 3.0]

    cell = build_minsert_cell_matrix(
        insertion,
        scale,
        angle,
        base,
        row=1,
        column=2,
        row_spacing=4.0,
        column_spacing=5.0,
        extrusion=extrusion,
    )

    # Independent reference: rotate the unscaled grid offset in OCS, move
    # the insertion point, then apply the ordinary INSERT transformation.
    expected = build_insert_matrix(
        [6.0, 30.0, 3.0],
        scale=scale,
        rotation_rad=angle,
        block_base_point=base,
        extrusion=extrusion,
    )

    for actual_row, expected_row in zip(cell, expected):
        assert actual_row == pytest.approx(expected_row)
