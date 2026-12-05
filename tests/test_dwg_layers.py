from mehr_ai_studio.dwg_layers import audit_layer_references


def href(handle):
    return [5, 1, int(handle, 16), int(handle, 16)]


def test_resolves_entity_layer_names_and_counts_by_layer_and_type():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "LAYER", "handle": [0, 1, 0x20], "name": "WALLS"},
            {"object": "LAYER", "handle": [0, 1, 0x21], "name": "GRID"},
            {"entity": "LINE", "handle": [0, 1, 0x30], "layer": href("20")},
            {"entity": "ARC", "handle": [0, 1, 0x31], "layer": href("20")},
            {"entity": "CIRCLE", "handle": [0, 1, 0x32], "layer": href("21")},
        ],
    }

    result = audit_layer_references(payload)

    assert result["status"] == "ok"
    assert result["layer_record_count"] == 2
    assert result["entity_count"] == 3
    assert result["resolved_entity_count"] == 3
    assert result["unresolved_entity_count"] == 0
    assert result["layer_entity_counts"] == {"GRID": 1, "WALLS": 2}
    assert result["layer_entity_type_counts"] == {
        "GRID::CIRCLE": 1, "WALLS::ARC": 1, "WALLS::LINE": 1,
    }
    assert result["rendering_performed"] is False


def test_reports_unresolved_ambiguous_and_non_layer_references():
    payload = {
        "FILEHEADER": {"version": "AC1027"},
        "OBJECTS": [
            {"object": "LAYER", "handle": [0, 1, 0x20], "name": "DUP"},
            {"object": "LAYER", "handle": [0, 1, 0x20], "name": "DUP2"},
            {"object": "BLOCK_HEADER", "handle": [0, 1, 0x40]},
            {"entity": "LINE", "handle": [0, 1, 0x30], "layer": href("20")},
            {"entity": "ARC", "handle": [0, 1, 0x31], "layer": href("99")},
            {"entity": "POINT", "handle": [0, 1, 0x32], "layer": href("40")},
        ],
    }

    result = audit_layer_references(payload)

    assert result["ambiguous_entity_count"] == 1
    assert result["unresolved_entity_count"] == 3
    assert result["resolution_status_counts"] == {
        "ambiguous_duplicate_target": 1,
        "target_is_not_layer": 1,
        "unresolved": 1,
    }


def test_unknown_version_fails_closed_and_diagnostics_are_bounded():
    payload = {
        "FILEHEADER": {"version": "UNKNOWN"},
        "OBJECTS": [
            {"entity": "LINE", "handle": [0, 1, 0x30], "layer": href("20")},
            {"entity": "ARC", "handle": [0, 1, 0x31], "layer": href("21")},
        ],
    }

    result = audit_layer_references(payload, diagnostic_limit=1)

    assert result["resolved_entity_count"] == 0
    assert result["unresolved_entity_count"] == 2
    assert result["diagnostics_truncated"] is True
    assert len(result["diagnostics"]) == 1
