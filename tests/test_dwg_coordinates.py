import math

import pytest

from mehr_ai_studio.dwg_coordinates import (
    CoordinateTransformError,
    ocs_basis,
    ocs_to_wcs,
    wcs_to_ocs,
)


def test_default_extrusion_is_identity_basis():
    assert ocs_basis() == {
        "x_axis": [1.0, 0.0, 0.0],
        "y_axis": [0.0, 1.0, 0.0],
        "z_axis": [0.0, 0.0, 1.0],
    }
    assert ocs_to_wcs([2.0, 3.0]) == [2.0, 3.0, 0.0]
    assert wcs_to_ocs([2.0, 3.0]) == [2.0, 3.0, 0.0]


def test_arbitrary_axis_for_positive_world_x_normal():
    basis = ocs_basis([1.0, 0.0, 0.0])
    assert basis["x_axis"] == [0.0, 1.0, 0.0]
    assert basis["y_axis"] == [0.0, 0.0, 1.0]
    assert basis["z_axis"] == [1.0, 0.0, 0.0]
    assert ocs_to_wcs([2.0, 3.0, 4.0], [1.0, 0.0, 0.0]) == [4.0, 2.0, 3.0]


def test_negative_world_z_normal_uses_polar_cap_branch():
    basis = ocs_basis([0.0, 0.0, -1.0])
    assert basis["x_axis"] == [-1.0, 0.0, 0.0]
    assert basis["y_axis"] == [0.0, 1.0, 0.0]
    assert basis["z_axis"] == [0.0, 0.0, -1.0]
    assert ocs_to_wcs([2.0, 3.0, 4.0], [0.0, 0.0, -1.0]) == [-2.0, 3.0, -4.0]


def test_arbitrary_ocs_round_trip_and_basis_is_orthonormal():
    extrusion = [1.0, 2.0, 3.0]
    basis = ocs_basis(extrusion)
    axes = [basis["x_axis"], basis["y_axis"], basis["z_axis"]]
    for i, axis in enumerate(axes):
        assert math.sqrt(sum(value * value for value in axis)) == pytest.approx(1.0)
        for other in axes[i + 1:]:
            assert sum(axis[j] * other[j] for j in range(3)) == pytest.approx(0.0)

    source = [12.5, -8.25, 3.75]
    world = ocs_to_wcs(source, extrusion)
    assert wcs_to_ocs(world, extrusion) == pytest.approx(source)


def test_arbitrary_axis_threshold_is_applied_to_normalized_extrusion():
    below = ocs_basis([0.0, 0.0, 100.0])
    tilted = ocs_basis([1.0 / 32.0, 0.0, 1.0])
    assert below["x_axis"] == [1.0, 0.0, 0.0]
    assert tilted["x_axis"] == pytest.approx([0.0, 1.0, 0.0])


@pytest.mark.parametrize(
    "extrusion",
    [
        [0.0, 0.0, 0.0],
        [1.0, 2.0],
        [1.0, 2.0, float("nan")],
        [1.0, float("inf"), 0.0],
        [1.0, True, 0.0],
        "0,0,1",
    ],
)
def test_rejects_invalid_extrusion_vectors(extrusion):
    with pytest.raises(CoordinateTransformError):
        ocs_basis(extrusion)


@pytest.mark.parametrize(
    "point",
    [
        [1.0],
        [1.0, 2.0, 3.0, 4.0],
        [1.0, True],
        [float("nan"), 0.0],
        [float("inf"), 0.0, 0.0],
    ],
)
def test_rejects_invalid_points(point):
    with pytest.raises(CoordinateTransformError):
        ocs_to_wcs(point)
    with pytest.raises(CoordinateTransformError):
        wcs_to_ocs(point)


@pytest.mark.parametrize(
    ("transform", "point"),
    [
        (ocs_to_wcs, [1.7e308, 1.7e308, 1.7e308]),
        (wcs_to_ocs, [1.7e308, 1.7e308, 1.7e308]),
    ],
)
def test_rejects_non_finite_transformed_coordinates(transform, point):
    with pytest.raises(CoordinateTransformError, match="transformed"):
        transform(point, [1.0, 1.0, 1.0])
