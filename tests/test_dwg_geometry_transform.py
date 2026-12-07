import importlib
import math

import pytest

geometry_transform = importlib.import_module("mehr_ai_studio.dwg_geometry_transform")
GeometryTransformError = geometry_transform.GeometryTransformError
transform_primitive_record = geometry_transform.transform_primitive_record


IDENTITY = [
    [1.0, 0.0, 0.0, 0.0],
    [0.0, 1.0, 0.0, 0.0],
    [0.0, 0.0, 1.0, 0.0],
    [0.0, 0.0, 0.0, 1.0],
]


def translated(x, y, z):
    matrix = [row[:] for row in IDENTITY]
    matrix[0][3], matrix[1][3], matrix[2][3] = x, y, z
    return matrix


def test_transforms_line_only_after_explicit_semantic_gate():
    source = {
        "entity": "LINE", "handle": [0, 1, 25],
        "start": [1.0, 2.0, 3.0], "end": [4.0, 5.0, 6.0],
    }
    result = transform_primitive_record(
        source, translated(10.0, -2.0, 1.0),
        file_version="AC1027", coordinate_semantics="block_local_wcs",
    )
    assert result["geometry"]["start"] == [11.0, 0.0, 4.0]
    assert result["geometry"]["end"] == [14.0, 3.0, 7.0]
    assert result["coordinate_space"] == "transformed_parent_block_wcs"
    assert result["transform_status"] == "applied"
    assert source["start"] == [1.0, 2.0, 3.0]


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"file_version": "UNKNOWN", "coordinate_semantics": "block_local_wcs"},
         "unsupported_or_unverified_file_version"),
        ({"file_version": "AC1027", "coordinate_semantics": "unknown"},
         "coordinate_semantics_not_explicitly_verified"),
    ],
)
def test_fails_closed_when_version_or_coordinate_semantics_are_unverified(kwargs, message):
    record = {"entity": "LINE", "start": [0, 0, 0], "end": [1, 1, 1]}
    with pytest.raises(GeometryTransformError, match=message):
        transform_primitive_record(record, IDENTITY, **kwargs)


def test_rejects_non_line_entities_until_entity_specific_adapters_exist():
    record = {"entity": "CIRCLE", "center": [0, 0, 0], "radius": 2}
    with pytest.raises(GeometryTransformError, match="unsupported_entity"):
        transform_primitive_record(
            record, IDENTITY, file_version="AC1027",
            coordinate_semantics="block_local_wcs",
        )


@pytest.mark.parametrize(
    "record",
    [
        {"entity": "LINE", "start": [0, 0], "end": [1, 1, 1]},
        {"entity": "LINE", "start": [0, 0, 0], "end": [1, True, 1]},
        {"entity": "LINE", "start": [0, 0, math.nan], "end": [1, 1, 1]},
    ],
)
def test_rejects_malformed_line_coordinates(record):
    with pytest.raises(GeometryTransformError):
        transform_primitive_record(
            record, IDENTITY, file_version="AC1027",
            coordinate_semantics="block_local_wcs",
        )
