"""Native route presentation reuses the existing read lane, never an offer lane."""

import json
import threading
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from iag.applications.native_discovery import query_fleet_navigation
from iag.applications.native_tools import navigation_schema
from iag.stellaris.execution.native_navigation import NativeNavigation
from iag.stellaris.execution.tests.test_native_navigation import (
    fixture as navigation_fixture,  # noqa: F401
)


@pytest.fixture
def service(tmp_path, request):
    _, arguments, payload = request.getfixturevalue("navigation_fixture")
    frame = {
        "world_identity": 7,
        "instance_id": 6,
        "country_id": 0,
        "game_date": 8,
        "post_invocations": 0,
        "paused": True,
    }
    provider = SimpleNamespace(
        output=tmp_path,
        context={"token": arguments["token"]},
        native_domain_provider=SimpleNamespace(
            _candidate_catalog=lambda: arguments["catalog"]
        ),
    )
    result = NativeNavigation.model_validate(payload)
    return SimpleNamespace(
        _lock=threading.RLock(),
        provider=provider,
        authority=SimpleNamespace(actor_country_id=0),
        capabilities=Mock(return_value=[{"action_type": "move_fleet"}]),
        client=SimpleNamespace(inspect_native_navigation=Mock(return_value=result)),
        _frame=lambda: dict(frame),
        frame=frame,
    )


def query(service):
    with patch(
        "iag.applications.native_discovery._window",
        return_value=nullcontext((None, dict(service.frame))),
    ):
        return query_fleet_navigation(
            service, fleet_id=16777217, destination_system_id=16777218
        )


def test_one_native_query_no_selector_or_post(service):
    result = query(service)
    service.client.inspect_native_navigation.assert_called_once()
    assert result["status"] == "native_observation"
    assert result["route"][0]["cumulative_before_node_days"] == 0
    assert result["estimated_travel_days"] == 12
    assert result["execution_authorized"] is False
    assert (
        not {
            "instance_id",
            "sdk_fingerprint",
            "world_identity",
            "offset",
            "continuation",
        }
        & result.keys()
    )
    assert "a" * 64 not in json.dumps(result)
    raw = list(service.provider.output.glob("navigation-query-*/native-result-*.json"))
    assert (
        len(raw) == 1 and json.loads(raw[0].read_text())["sdk_fingerprint"] == "a" * 64
    )


def test_unavailable_route_preserves_target_for_exact_movement_check(service):
    service.provider.native_domain_provider._candidate_catalog = lambda: SimpleNamespace(
        native_navigation_query_version=0)
    result = query(service)
    assert result["status"] == "capability_gap"
    assert result["movement_checks"] == [{
        "tool": "fleet_operations__inspect_native_instances",
        "arguments": {"action_type": "move_fleet",
                      "target": {"fleet_id": 16777217, "destination_system_id": 16777218}}}]
    service.client.inspect_native_navigation.assert_not_called()


def test_unauthorized_query_never_contacts_native(service):
    service.capabilities.return_value = [{"action_type": "build_building"}]
    with pytest.raises(ValueError, match="authority"):
        query(service)
    service.client.inspect_native_navigation.assert_not_called()
    assert navigation_schema(service.capabilities()) is None


def test_schema_has_only_semantic_target_and_no_paging():
    schema = navigation_schema([{"action_type": "move_fleet"}])["function"]
    assert set(schema["parameters"]["properties"]) == {
        "fleet_id",
        "fleet_ids",
        "destination_system_id",
    }
    assert schema["parameters"]["additionalProperties"] is False
    assert len(schema['parameters']['oneOf']) == 2


def test_group_estimates_share_one_frame_and_do_not_promise_arrival(service):
    original = service.client.inspect_native_navigation.return_value
    def result(**kw):
        return original.model_copy(update={'reference':kw['fleet_id'],
            'native_path_access':True,
            'estimated_days_raw':(12 if kw['fleet_id']==16777217 else 20)*100000})
    service.client.inspect_native_navigation.side_effect = result
    with patch('iag.applications.native_discovery._window',return_value=nullcontext((None,dict(service.frame)))) as window:
        value = query_fleet_navigation(service,fleet_ids=[16777217,16777219],destination_system_id=16777218)
    window.assert_called_once()
    assert service.client.inspect_native_navigation.call_count == 2
    assert value['coordination']['latest_estimated_arrival_days'] == 20
    assert value['coordination']['estimated_arrival_spread_days'] == 8
    assert not value['coordination']['arrival_guaranteed']
    assert value['coordination']['combat_risk'] == 'unknown'
    assert value['coordination']['ordinary_departure_delay_days'] == {'16777217': 8, '16777219': 0}
    assert value['coverage'] == {'requested':2,'observed':2,'same_frozen_state':True}
    assert 'a'*64 not in json.dumps(value)


def test_group_unknown_access_does_not_fabricate_timing(service):
    value = service.client.inspect_native_navigation.return_value
    service.client.inspect_native_navigation.return_value = value.model_copy(update={'native_path_access':False})
    with patch('iag.applications.native_discovery._window',return_value=nullcontext((None,dict(service.frame)))):
        result = query_fleet_navigation(service,fleet_ids=[16777217],destination_system_id=16777218)
    assert not result['coordination']['all_automatic_routes_accessible']
    assert result['coordination']['latest_estimated_arrival_days'] is None


@pytest.mark.parametrize('args', [{'fleet_ids':[]},{'fleet_ids':[1,1]},{'fleet_ids':list(range(9))},
                                {'fleet_ids':[True]},{'fleet_id':1,'fleet_ids':[1]},{}])
def test_group_bad_selectors_never_call_native(service,args):
    with pytest.raises(ValueError):
        query_fleet_navigation(service,destination_system_id=16777218,**args)
    service.client.inspect_native_navigation.assert_not_called()


@pytest.mark.parametrize(
    "field",
    [
        "world_identity",
        "instance_id",
        "country_id",
        "game_date",
        "post_invocations",
        "paused",
    ],
)
def test_changed_frame_does_not_escape_as_evidence(service, field):
    value = service.client.inspect_native_navigation.return_value

    def change(**_kwargs):
        service.frame[field] = False if field == "paused" else 99
        return value

    service.client.inspect_native_navigation.side_effect = change
    with pytest.raises(ValueError, match="boundary"):
        query(service)


def test_old_runtime_reports_gap_not_hyperlane_fallback(service):
    service.provider.native_domain_provider._candidate_catalog = lambda: (
        SimpleNamespace(native_navigation_query_version=0)
    )
    result = query(service)
    assert result["status"] == "capability_gap"
    service.client.inspect_native_navigation.assert_not_called()


def test_comparison_exposes_only_granted_actions_and_qualified_active_adapter(service):
    result = query(service)
    assert [row['mode'] for row in result['movement_options']] == ['ordinary']
    service.capabilities.return_value.append({'action_type': 'native_queue_fleet_order_command'})
    result = query(service)
    assert [row['mode'] for row in result['movement_options']] == ['ordinary', 'jump', 'catapult']
    for row in result['movement_options'][1:]:
        assert not row['available_now']
        assert row['estimated_travel_days'] is None
        assert row['combat_effect'] == row['destination_risk'] == 'unknown'


def test_within_system_terminal_node_is_not_an_extra_hyperlane(navigation_fixture):
    _, _, payload = navigation_fixture
    node = payload['nodes'][0]
    payload['nodes'] = [dict(node, native_method=1, bypass_ref=4,
        bypass={'type': 'gateway', 'active': True, 'pathfind_usable': True}), node]
    native = NativeNavigation.model_validate(payload)
    option = native.planning_options({'move_fleet'}, active_adapter_qualified=False)[0]
    assert option['channels'] == ['gateway']
