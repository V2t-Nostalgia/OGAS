import json
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import (
    NATIVE_RUNTIME_BUILD_ID,
    NativeRecoveredCommandCatalog,
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeOutcome,
    NativeRuntimeResponse,
)


@pytest.fixture
def fixture():
    catalog = NativeRecoveredCommandCatalog(
        schema_version="iag.recovered_command_catalog.v1",
        build_id=NATIVE_RUNTIME_BUILD_ID,
        process_id=5,
        instance_id=6,
        probe_revision=46,
        commands=(),
        sdk_fingerprint="a" * 64,
        native_navigation_query_version=1,
        native_object_output_modes=("hash",),
        native_object_response_budget=524288,
        native_object_frozen_time_budget_us=2_000_000,
    )
    arguments = {
        "request_id": "navigation-test",
        "country_id": 0,
        "catalog": catalog,
        "expected_world": 7,
        "expected_date": 8,
        "token": "b" * 64,
        "fleet_id": 16777217,
        "destination_system_id": 16777218,
    }
    payload = {
        "schema": "ogas.native_navigation.v1",
        "native_type": "CFleet",
        "reference": 16777217,
        "operation": "navigation",
        "accessor": "16777218",
        "sdk_fingerprint": "a" * 64,
        "resolved": True,
        "submitted": False,
        "origin_system_id": 3,
        "destination_system_id": 16777218,
        "native_path_found": True,
        "estimated_days_raw": 1200000,
        "estimated_days_scale": 100000,
        "nodes": [
            {
                "system_id": 16777218,
                "native_method": 0,
                "bypass_ref": 4294967295,
                "cumulative_before_node_days_raw": 0,
            }
        ],
        "active_jump_included": False,
        "catapult_included": False,
        "execution_authorized": False,
        "world_identity": 7,
        "instance_id": 6,
        "game_date_before": 8,
        "game_date_after": 8,
        "tick": 9,
        "actor_country_id": 0,
        "frozen_date_required": True,
        "authorization": "research",
    }
    return NativeRuntimeClient("unused"), arguments, payload


def response(payload):
    return NativeRuntimeResponse(
        request_id="navigation-test",
        action="inspect_native_object",
        outcome=NativeRuntimeOutcome.CONFIRMED,
        build_id=NATIVE_RUNTIME_BUILD_ID,
        country_id=0,
        target_echo=json.dumps(payload),
        detail="native_navigation_non_submitting",
    )


def test_native_path_uses_existing_actor_bound_lane_without_writes(fixture):
    client, arguments, payload = fixture
    with patch.object(client, "_request", return_value=response(payload)) as request:
        result = client.inspect_native_navigation(**arguments)
    assert result.estimated_days_raw / result.estimated_days_scale == 12
    assert not result.execution_authorized
    assert result.nodes[0].cumulative_before_node_days_raw == 0
    assert request.call_count == 1
    assert request.call_args.kwargs["action"] == "inspect_native_object"
    assert "navigation" in request.call_args.kwargs["target_fields"]


def test_454_navigation_preserves_exact_response_build_binding(fixture):
    client, arguments, payload = fixture
    build = "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46"
    arguments["catalog"] = arguments["catalog"].model_copy(update={"build_id": build})
    current = response(payload).model_copy(update={"build_id": build})
    with patch.object(client, "_request", return_value=current) as request:
        result = client.inspect_native_navigation(**arguments)
    assert request.call_count == 1
    assert result.reference == arguments["fleet_id"]
    assert not result.submitted and not result.execution_authorized
    with patch.object(client, "_request", return_value=response(payload)):
        with pytest.raises(NativeRuntimeError, match="Native navigation rejected"):
            client.inspect_native_navigation(**arguments)


def test_unreviewed_navigation_build_never_reaches_runtime(fixture):
    client, arguments, _ = fixture
    arguments["catalog"] = arguments["catalog"].model_copy(update={"build_id": "f" * 40})
    with patch.object(client, "_request") as request:
        with pytest.raises(NativeRuntimeError, match="Unqualified native navigation context"):
            client.inspect_native_navigation(**arguments)
        request.assert_not_called()


@pytest.mark.parametrize(
    "key,value",
    [
        ("reference", 1),
        ("world_identity", 9),
        ("instance_id", 7),
        ("actor_country_id", 1),
        ("game_date_before", 9),
        ("game_date_after", 9),
        ("sdk_fingerprint", "c" * 64),
        ("destination_system_id", 20),
        ("submitted", True),
        ("native_path_found", False),
        ("execution_authorized", True),
        ("authorization", "read_only"),
    ],
)
def test_navigation_rejects_context_or_contract_changes(fixture, key, value):
    client, arguments, payload = fixture
    payload[key] = value
    with (
        patch.object(client, "_request", return_value=response(payload)),
        pytest.raises((NativeRuntimeError, ValueError)),
    ):
        client.inspect_native_navigation(**arguments)


@pytest.mark.parametrize(
    "key,value",
    [
        ("fleet_id", -1),
        ("fleet_id", True),
        ("destination_system_id", 4294967295),
        ("destination_system_id", "3"),
        ("expected_world", 0),
        ("token", "invalid"),
    ],
)
def test_invalid_navigation_never_reaches_runtime(fixture, key, value):
    client, arguments, _ = fixture
    arguments[key] = value
    with patch.object(client, "_request") as request:
        with pytest.raises(NativeRuntimeError):
            client.inspect_native_navigation(**arguments)
        request.assert_not_called()


def test_old_runtime_is_not_assumed_to_support_navigation(fixture):
    client, arguments, _ = fixture
    arguments["catalog"] = arguments["catalog"].model_copy(
        update={"native_navigation_query_version": 0}
    )
    with patch.object(client, "_request") as request:
        with pytest.raises(NativeRuntimeError):
            client.inspect_native_navigation(**arguments)
        request.assert_not_called()


def test_native_modes_are_not_assumed_from_hyperlane_graph(fixture):
    client, arguments, payload = fixture
    payload["native_path_access"] = True
    payload["nodes"][0].update(
        native_method=1,
        bypass_ref=12,
        bypass={"type": "lgate", "active": True, "pathfind_usable": True},
    )
    payload["active_moves"] = {
        "status": "native_predicates",
        "execution_authorized": False,
        "jump_drive": {
            "fleet_ready": False,
            "target_possible": True,
            "command_valid": True,
            "available_now": False,
            "fleet_reason": "cooldown",
        },
        "quantum_catapult": {
            "source_available": False,
            "available_now": False,
            "reason": "native_no_usable_catapult_in_current_system",
        },
    }
    with patch.object(client, "_request", return_value=response(payload)):
        result = client.inspect_native_navigation(**arguments)
    assert result.nodes[0].bypass.type == "lgate"
    assert result.active_moves.jump_drive.target_possible
    assert not result.active_moves.jump_drive.available_now
    assert not result.active_jump_included and not result.catapult_included
    assert not result.execution_authorized


@pytest.mark.parametrize(
    "patches",
    [
        {
            "available_now": True,
            "fleet_ready": False,
            "target_possible": True,
            "command_valid": True,
        },
        {"available_now": True, "fleet_ready": True, "target_possible": True},
        {
            "available_now": True,
            "fleet_ready": True,
            "target_possible": True,
            "command_valid": True,
            "source_available": False,
        },
        {"available_now": False, "source_available": True},
    ],
)
def test_active_movement_requires_complete_native_checks(patches):
    from iag.stellaris.execution.native_navigation import NativeMovementAvailability

    with pytest.raises(ValueError):
        NativeMovementAvailability.model_validate(patches)


def test_null_source_reference_is_not_a_catapult():
    from iag.stellaris.execution.native_navigation import NativeMovementAvailability

    with pytest.raises(ValueError):
        NativeMovementAvailability(
            source_available=True, source_ref=0xFFFFFFFF, available_now=False
        )


@pytest.mark.parametrize('days', [0, 1, 200])
def test_current_native_cooldown_days_are_preserved(days):
    from iag.stellaris.execution.native_navigation import NativeMovementAvailability

    observed = NativeMovementAvailability(
        available_now=False, cooldown_active=True, cooldown_remaining_days=days
    )
    assert observed.cooldown_remaining_days == days
    assert observed.combat_effect is None


@pytest.mark.parametrize('active,days', [(None, 4), (False, 4), (True, None), (True, -1)])
def test_cooldown_observation_requires_consistent_native_semantics(active, days):
    from iag.stellaris.execution.native_navigation import NativeMovementAvailability

    with pytest.raises(ValueError):
        NativeMovementAvailability(
            available_now=False, cooldown_active=active, cooldown_remaining_days=days
        )


def test_absent_cooldown_is_distinct_from_unqualified_query():
    from iag.stellaris.execution.native_navigation import NativeMovementAvailability

    absent = NativeMovementAvailability(available_now=False, cooldown_active=False)
    unknown = NativeMovementAvailability(available_now=False)
    assert absent.cooldown_active is False and unknown.cooldown_active is None
    assert absent.cooldown_remaining_days is None and unknown.cooldown_remaining_days is None


def test_empty_path_access_is_not_reachability(fixture):
    from iag.stellaris.execution.native_navigation import NativeNavigation

    _, _, payload = fixture
    payload.update(nodes=[], native_path_found=False, native_path_access=True)
    summary = NativeNavigation.model_validate(payload).decision_summary()
    assert summary["route_access"] is None
    assert summary["estimated_travel_days"] is None


def test_same_system_points_are_not_additional_hyperlane_hops(fixture):
    from iag.stellaris.execution.native_navigation import NativeNavigation

    _, _, payload = fixture
    payload["nodes"].append(dict(payload["nodes"][-1]))
    summary = NativeNavigation.model_validate(payload).decision_summary()
    assert summary["route"][-1]["method"] == "within_system"


@pytest.mark.parametrize('radius,source,scale,expected', [
    (1383688, True, 100000, 13.83688), (0, True, 100000, 0),
    (-1, True, 100000, None), (None, True, 100000, None),
    (1383688, False, 100000, None), (1383688, True, None, None),
])
def test_native_target_circle_is_semantic_but_not_arrival_probability(fixture, radius, source, scale, expected):
    from iag.stellaris.execution.native_navigation import NativeNavigation

    _, _, payload = fixture
    payload["active_moves"] = {
        "status": "native_predicates",
        "execution_authorized": False,
        "jump_drive": {"available_now": False},
        "quantum_catapult": {
            "available_now": False,
            "source_available": source,
            "source_ref": 564 if source else None,
            "scatter_radius_raw": radius,
            "scatter_scale": scale,
        },
    }
    navigation = NativeNavigation.model_validate(payload)
    assert navigation.active_moves.quantum_catapult.scatter_radius_raw == radius
    summary = navigation.decision_summary()["active_movement"]["quantum_catapult"]
    assert "scatter_radius_raw" not in summary and "scatter_scale" not in summary
    assert summary["arrival_uncertainty"] == "not_quantified"
    circle = summary['native_target_search_radius']
    if expected is None:
        assert circle is None
    else:
        assert circle['value'] == expected
        assert circle['unit'] == 'galactic_coordinate_units'
        assert 'search circle' in circle['meaning']
    assert summary['available_now'] is False
    assert summary['combat_effect'] is None


def test_catapult_positive_requires_source_even_when_all_predicates_are_true():
    from iag.stellaris.execution.native_navigation import NativeActiveMoves

    with pytest.raises(ValueError, match="current native source"):
        NativeActiveMoves.model_validate({
            "status": "native_predicates", "execution_authorized": False,
            "jump_drive": {"available_now": False},
            "quantum_catapult": {
                "available_now": True, "fleet_ready": True,
                "target_possible": True, "command_valid": True,
            },
        })


def test_relay_entry_and_arrival_points_preserve_native_evidence(fixture):
    from iag.stellaris.execution.native_navigation import NativeNavigation

    _, _, payload = fixture
    payload.update(origin_system_id=413, destination_system_id=110, accessor="110",
                   estimated_days_raw=5441947, native_path_access=True)
    # Shape and times observed in the isolated late S2 native query. This is a
    # projection regression, not a substitute for the archived live experiment.
    payload["nodes"] = [
        {"system_id": system, "native_method": method, "bypass_ref": ref,
         "cumulative_before_node_days_raw": elapsed,
         "bypass": {"type": "relay_bypass", "active": True, "pathfind_usable": True}
         if method == 1 else None}
        for system, method, ref, elapsed in (
            (413, 1, 360, 0), (110, 1, 137, 1469986), (110, 0, 4294967295, 2469986)
        )
    ]
    result = NativeNavigation.model_validate(payload).decision_summary()
    assert [row["method"] for row in result["route"]] == ["within_system", "bypass", "within_system"]
    assert result["route"][1]["bypass"]["type"] == "relay_bypass"
    assert result["route"][1]["cumulative_before_node_days"] == 14.69986
    assert result["estimated_travel_days"] == 54.41947
    assert not result["execution_authorized"]
