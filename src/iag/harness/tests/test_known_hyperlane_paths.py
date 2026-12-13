from iag.harness.military_state import HyperlanePair, known_hyperlane_paths


def test_path_checks_authorized_edges_direction_ties_and_unknown_endpoints():
    tables = {
        "military.systems": [{"system_id": i} for i in (0, 2, 4, 365, 371, 90)],
        "military.connections": [
            {"source": 365, "target": 0, "kind": "hyperlane", "direction": "both"},
            {"source": 0, "target": 4, "kind": "hyperlane", "direction": "both"},
            {"source": 0, "target": 2, "kind": "hyperlane", "direction": "both"},
            {"source": 4, "target": 371, "kind": "hyperlane", "direction": "forward"},
            {"source": 2, "target": 371, "kind": "hyperlane", "direction": "forward"},
            {"source": 365, "target": 371, "kind": "wormhole", "direction": "both"},
        ],
    }
    pairs = [HyperlanePair(source_system_id=a, target_system_id=b)
             for a, b in ((365, 371), (371, 365), (365, 999), (365, 90))]
    path, reverse, outside, isolated = known_hyperlane_paths(tables, pairs)
    assert path["path"] == [365, 0, 2, 371] and path["direct_neighbors"] == [0]
    assert reverse["status"] == isolated["status"] == "no_path_in_known_graph"
    assert outside["status"] == "endpoint_unknown"
    assert all(row["path"] is None for row in (reverse, outside, isolated))
