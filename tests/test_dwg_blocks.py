from mehr_ai_studio.dwg_blocks import audit_block_insert_graph


def href(handle):
    return [4, 1, int(handle, 16), int(handle, 16)]


def test_resolves_nested_insert_topology_without_claiming_geometry():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200")},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "entities": []},
        ],
    }

    result = audit_block_insert_graph(payload)

    assert result["status"] == "ok"
    assert result["block_header_count"] == 2
    assert result["insert_count"] == 1
    assert result["resolved_insert_target_count"] == 1
    assert result["nested_insert_edges"] == [{
        "parent_block_handle": "100",
        "insert_handle": "101",
        "child_block_handle": "200",
    }]
    assert result["geometry_expansion_performed"] is False
    assert result["transforms_applied"] is False


def test_reports_unresolved_insert_target_without_identity_fallback():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("999")},
        ],
    }

    result = audit_block_insert_graph(payload)

    assert result["resolved_insert_target_count"] == 0
    assert result["unresolved_insert_targets"] == [{
        "insert_handle": "101",
        "target_block_handle": "999",
        "status": "unresolved",
    }]


def test_reports_duplicate_target_as_ambiguous():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200")},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200]},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200]},
        ],
    }

    result = audit_block_insert_graph(payload)

    assert result["ambiguous_insert_targets"] == [{
        "insert_handle": "101",
        "target_block_handle": "200",
        "status": "ambiguous_duplicate_target",
    }]
    assert result["resolved_insert_target_count"] == 0


def test_detects_nested_block_cycles():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "entities": [href("101")]},
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200")},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "entities": [href("201")]},
            {"entity": "INSERT", "handle": [0, 1, 0x201],
             "block_header": href("100")},
        ],
    }

    result = audit_block_insert_graph(payload)

    assert result["cycle_paths"] == [["100", "200", "100"]]


def test_non_ac10_or_unknown_version_does_not_guess_references():
    payload = {
        "FILEHEADER": {"version": "UNKNOWN"},
        "OBJECTS": [
            {"entity": "INSERT", "handle": [0, 1, 0x101],
             "block_header": href("200")},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200]},
        ],
    }

    result = audit_block_insert_graph(payload)

    assert result["resolved_insert_target_count"] == 0
    assert result["unresolved_insert_targets"][0]["status"] == "missing_or_malformed"


def test_bounds_extreme_nested_graph_depth():
    objects = []
    first_block = 0x100
    depth = 260
    for offset in range(depth):
        block_handle = first_block + offset
        members = [href(format(0x1000 + offset, "X"))] if offset < depth - 1 else []
        objects.append({
            "object": "BLOCK_HEADER",
            "handle": [0, 1, block_handle],
            "entities": members,
        })
        if offset < depth - 1:
            objects.append({
                "entity": "INSERT",
                "handle": [0, 1, 0x1000 + offset],
                "block_header": href(format(block_handle + 1, "X")),
            })

    result = audit_block_insert_graph({
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": objects,
    })

    assert result["graph_depth_limit"] == 256
    assert result["depth_limit_hits"]
    assert result["geometry_expansion_performed"] is False



def test_includes_minsert_in_nested_block_graph():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "entities": [href("101")]},
            {"entity": "MINSERT", "handle": [0, 1, 0x101],
             "block_header": href("200")},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x200],
             "entities": []},
        ],
    }
    result = audit_block_insert_graph(payload)
    assert result["insert_count"] == 1
    assert result["resolved_insert_target_count"] == 1
    assert result["nested_insert_edges"] == [{
        "parent_block_handle": "100",
        "insert_handle": "101",
        "child_block_handle": "200",
    }]


def test_reports_per_block_resolved_member_handle_inventory():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "name": "*Model_Space", "entities": [href("300"), href("300"), href("999")]},
            {"entity": "LINE", "handle": [0, 1, 0x300]},
        ],
    }

    result = audit_block_insert_graph(payload)
    inventory = result["block_membership_inventory"][0]

    assert inventory["block_handle"] == "100"
    assert inventory["block_name"] == "*Model_Space"
    assert inventory["member_occurrence_count"] == 3
    assert inventory["resolved_member_occurrence_count"] == 2
    assert inventory["unique_resolved_member_handle_count"] == 1
    assert inventory["member_handle_inventory"] == ["300"]
    assert inventory["duplicate_member_reference_count"] == 1
    assert inventory["unresolved_member_reference_count"] == 1
    assert inventory["member_type_counts"] == {"LINE": 2}
    assert inventory["inventory_status"] == "ok"
    assert result["geometry_expansion_performed"] is False


def test_block_without_entities_field_is_marked_unavailable_not_empty():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100], "name": "BLOCK_A"},
        ],
    }

    inventory = audit_block_insert_graph(payload)["block_membership_inventory"][0]

    assert inventory["member_occurrence_count"] is None
    assert inventory["member_handle_inventory"] == []
    assert inventory["inventory_status"] == "unavailable"


def test_block_member_inventory_cap_does_not_claim_complete_unique_count(monkeypatch):
    import mehr_ai_studio.dwg_blocks as blocks

    monkeypatch.setattr(blocks, "BLOCK_MEMBER_HANDLE_LIMIT", 1)
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x100],
             "name": "BLOCK_A", "entities": [href("300"), href("301"), href("302")]},
            {"entity": "LINE", "handle": [0, 1, 0x300]},
            {"entity": "CIRCLE", "handle": [0, 1, 0x301]},
            {"entity": "ARC", "handle": [0, 1, 0x302]},
        ],
    }

    inventory = blocks.audit_block_insert_graph(payload)["block_membership_inventory"][0]

    assert inventory["member_handle_inventory"] == ["300"]
    assert inventory["member_handle_inventory_truncated"] is True
    assert inventory["unique_resolved_member_handle_count"] is None
    assert inventory["duplicate_member_reference_count_complete"] is False
    assert inventory["resolved_member_occurrence_count"] == 3
