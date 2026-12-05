from mehr_ai_studio.dwg_handles import audit_handle_references


def test_audits_r13_plus_absolute_handle_references_without_guessing_coordinates():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {
                "entity": "LINE",
                "handle": [0, 1, 16],
                "ownerhandle": [4, 1, 32, 32],
                "layer": [5, 1, 48, 48],
                "start": [1.0, 2.0, 3.0],
            },
            {"object": "BLOCK_HEADER", "handle": [0, 1, 32]},
            {"object": "LAYER", "handle": [0, 1, 48], "name": "Walls"},
            {"entity": "INSERT", "handle": [0, 1, 64],
             "block_header": [4, 1, 999, 999]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["object_handle_index_count"] == 4
    assert result["handle_reference_count"] == 3
    assert result["resolved_handle_reference_count"] == 2
    assert result["unresolved_handle_reference_count"] == 1
    layer_ref = next(item for item in result["handle_references"] if item["field"] == "layer")
    assert layer_ref["resolution_status"] == "resolved"
    assert layer_ref["target_object_kind"] == "LAYER"
    assert layer_ref["target_name"] == "Walls"
    assert result["unresolved_handle_references"][0]["target_handle"] == "3E7"
    assert result["handle_reference_version_mode"] == "R13b1+-four-element"


def test_audits_r11_r12_reference_encoding():
    payload = {
        "FILEHEADER": {"version": "AC1009"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 16],
             "ownerhandle": [1, 7, 32]},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 32]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 1
    assert result["resolved_handle_reference_count"] == 1
    assert result["handle_reference_version_mode"] == "pre-R13b1-three-element"


def test_ignores_null_and_malformed_references_and_reports_missing_handles():
    payload = {
        "FILEHEADER": {"version": "AC1032"},
        "OBJECTS": [
            {"entity": "LINE", "ownerhandle": [0, 0, 0, 0],
             "layer": [5, 1, "not-an-integer", 12]},
            {"entity": "CIRCLE", "handle": [0, 1, 17],
             "layer": [5, 1, 18, 18]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["records_without_object_handle_count"] == 1
    assert result["handle_reference_count"] == 1
    assert result["unresolved_handle_reference_count"] == 1
    assert result["unresolved_handle_references"][0]["target_handle"] == "12"


def test_pre_r13b1_beta_versions_use_legacy_reference_encoding():
    payload = {
        "FILEHEADER": {"version": "AC1007"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 16],
             "ownerhandle": [7, 3, 32]},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 32]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 1
    assert result["resolved_handle_reference_count"] == 1
    assert result["handle_reference_version_mode"] == "pre-R13b1-three-element"


def test_unknown_version_does_not_guess_reference_encoding():
    payload = {
        "FILEHEADER": {"version": "UNRECOGNIZED"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 16],
             "ownerhandle": [4, 1, 32, 32]},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 32]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 0
    assert result["unresolved_handle_reference_count"] == 0
    assert result["handle_reference_version_mode"] == "unknown-version-no-reference-decoding"


def test_duplicate_target_handle_is_reported_as_ambiguous():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 16],
             "layer": [5, 1, 32, 32]},
            {"object": "LAYER", "handle": [0, 1, 32], "name": "A"},
            {"object": "LAYER", "handle": [0, 1, 32], "name": "B"},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 1
    assert result["resolved_handle_reference_count"] == 0
    assert result["ambiguous_handle_reference_count"] == 1
    assert result["handle_references"][0]["resolution_status"] == "ambiguous_duplicate_target"
    assert result["handle_references"][0]["target_object_index"] is None


def test_resolves_block_header_owned_entity_and_insert_handle_vectors():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 100],
                "block_entity": [3, 1, 101, 101],
                "first_entity": [4, 1, 102, 102],
                "last_entity": [4, 1, 103, 103],
                "entities": [
                    [3, 1, 104, 104],
                    [3, 1, 105, 105],
                ],
                "endblk_entity": [3, 1, 106, 106],
                "inserts": [[4, 1, 107, 107]],
                "layout": [5, 1, 108, 108],
            },
            {"entity": "BLOCK", "handle": [0, 1, 101]},
            {"entity": "LINE", "handle": [0, 1, 102]},
            {"entity": "LINE", "handle": [0, 1, 103]},
            {"entity": "LINE", "handle": [0, 1, 104]},
            {"entity": "ARC", "handle": [0, 1, 105]},
            {"entity": "ENDBLK", "handle": [0, 1, 106]},
            {"entity": "INSERT", "handle": [0, 1, 107]},
            {"object": "LAYOUT", "handle": [0, 1, 108]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 8
    assert result["resolved_handle_reference_count"] == 8
    assert result["unresolved_handle_reference_count"] == 0
    fields = {item["field"] for item in result["handle_references"]}
    assert {
        "block_entity",
        "first_entity",
        "last_entity",
        "entities[0]",
        "entities[1]",
        "endblk_entity",
        "inserts[0]",
        "layout",
    } <= fields


def test_block_member_reference_vector_preserves_unresolved_handles():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {
                "object": "BLOCK_HEADER",
                "handle": [0, 1, 100],
                "entities": [
                    [3, 1, 200, 200],
                    [3, 1, 201, 201],
                ],
            },
            {"entity": "LINE", "handle": [0, 1, 200]},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 2
    assert result["resolved_handle_reference_count"] == 1
    assert result["unresolved_handle_reference_count"] == 1
    assert result["unresolved_handle_references"][0]["target_handle"] == "C9"
    assert result["unresolved_handle_references"][0]["field"] == "entities[1]"


def test_handle_audit_bounds_reference_previews_without_losing_counts():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {
                "entity": "LINE",
                "handle": [0, 1, index + 1],
                "layer": [5, 1, 999999, 999999],
            }
            for index in range(600)
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 600
    assert result["unresolved_handle_reference_count"] == 600
    assert len(result["handle_references"]) == 500
    assert result["handle_reference_list_truncated"] is True
    assert len(result["unresolved_handle_references"]) == 200
    assert result["unresolved_reference_list_truncated"] is True


def test_handle_audit_uses_iterative_walk_for_deep_nested_json():
    nested = {}
    cursor = nested
    for _ in range(1500):
        child = {}
        cursor["child"] = child
        cursor = child
    cursor["layer"] = [5, 1, 999, 999]
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 16], "metadata": nested},
        ],
    }

    result = audit_handle_references(payload)

    assert result["handle_reference_count"] == 1
    assert result["unresolved_handle_reference_count"] == 1
    assert result["unresolved_handle_references"][0]["target_handle"] == "F423F"
