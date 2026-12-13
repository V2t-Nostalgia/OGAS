import json
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_runtime import (
    NativeCurrentFleetFacts, NativeRuntimeClient, NativeRuntimeError,
    WINDOWS_462_NATIVE_RUNTIME_BUILD_ID as BUILD,
)


def facts(**updates):
    value = dict(schema_version='iag.current_fleet_facts.v1', read_only=True,
        build_id=BUILD, sdk_fingerprint='a' * 64, world_identity=10,
        instance_id=11, actor_country_id=7, native_date=12, fleet_id=8,
        requested_destination_system_id=9, owner_country_id=3, controller_country_id=7,
        current_system_id=4, has_current_order=True, current_order_type=50,
        current_order_is_move=True, is_moving=None, current_order_target_system_id=6,
        queued_order_count=2, unavailable={'is_moving': 'physical_movement_state_not_recovered'})
    value.update(updates)
    return value


def wire(value=None, action='validate_move_fleet', outcome='confirmed'):
    line = f'IAG1\tr1\t{action}\t{outcome}\t{BUILD}\t7\t8:9\twitness'
    return line if value is None else line + '\t' + json.dumps(value)


def call(value=None, *, validate=True, origin=None):
    client = NativeRuntimeClient('ignored')
    action = 'validate_move_fleet' if validate else 'submit_bound_move_fleet'
    outcome = 'confirmed' if validate else 'pending'
    with patch.object(client, '_exchange', return_value=wire(value, action, outcome)) as exchange:
        response = client.bound_move_fleet(request_id='r1', country_id=7, fleet_id=8,
            destination_system_id=9, world_identity=10, instance_id=11, game_date=12,
            token='b' * 64, validate_only=validate, expected_origin=origin)
    expected = f'IAG1\tr1\t{action}\t7\t8\t9\t10\t11\t12\t' + 'b' * 64
    expected += '' if origin is None else '\t' + str(origin)
    exchange.assert_called_once_with((expected + '\n').encode('ascii'))
    assert response.target_echo == '8:9'
    return response


def test_reply_addition_does_not_change_request_or_submission():
    assert call().current_fleet is None  # Old runtime.
    assert call(validate=False).current_fleet is None
    assert call(facts(), origin=4).current_fleet.current_system_id == 4


def test_distinct_owner_controller_and_current_target_are_preserved():
    current = call(facts()).current_fleet
    assert (current.owner_country_id, current.controller_country_id) == (3, 7)
    assert (current.current_system_id, current.current_order_target_system_id,
            current.requested_destination_system_id) == (4, 6, 9)
    assert current.current_order_is_move is True and current.queued_order_count == 2
    assert current.is_moving is None


def test_missing_owner_is_explicit_and_never_replaced_by_controller():
    current = call(facts(owner_country_id=None, unavailable={
        'owner_country_id': 'owner_source_unavailable',
        'is_moving': 'physical_movement_state_not_recovered'})).current_fleet
    assert current.owner_country_id is None
    assert current.controller_country_id == 7
    assert current.unavailable['owner_country_id'] == 'owner_source_unavailable'


def test_known_no_order_differs_from_unknown_target():
    idle = call(facts(has_current_order=False, current_order_type=None, current_order_is_move=False,
        current_order_target_system_id=None, queued_order_count=0)).current_fleet
    assert idle.current_order_target_system_id is None
    assert 'current_order_target_system_id' not in idle.unavailable
    other = call(facts(current_order_is_move=False, current_order_target_system_id=None, unavailable={
        'current_order_target_system_id': 'target_for_current_order_not_recovered',
        'is_moving': 'physical_movement_state_not_recovered'})).current_fleet
    assert other.current_order_target_system_id is None
    assert 'current_order_target_system_id' in other.unavailable


@pytest.mark.parametrize('updates', [
    {'actor_country_id': 2}, {'fleet_id': 2}, {'requested_destination_system_id': 2},
    {'world_identity': 2}, {'instance_id': 2}, {'native_date': 2},
    {'build_id': 'sha256:' + 'c' * 64},
])
def test_facts_cannot_claim_another_validation(updates):
    with pytest.raises(NativeRuntimeError, match='Current fleet facts belong'):
        call(facts(**updates))


def test_missing_date_is_unavailable_not_request_date():
    current = call(facts(native_date=None, unavailable={
        'native_date': 'current_native_date_unavailable',
        'is_moving': 'physical_movement_state_not_recovered'})).current_fleet
    assert current.native_date is None


def test_dto_is_typed_and_extensions_are_validation_only():
    for update in ({'owner_country_id': 0xFFFFFFFF}, {'queued_order_count': -1},
                   {'has_current_order': 'false'}, {'surprise': 1}):
        with pytest.raises(ValueError):
            NativeCurrentFleetFacts.model_validate(facts(**update))
    for action, outcome in [('submit_bound_move_fleet', 'pending'), ('validate_move_fleet', 'rejected')]:
        with pytest.raises(NativeRuntimeError, match='Unexpected current fleet facts'):
            NativeRuntimeClient._parse_response(wire(facts(), action, outcome),
                request_id='r1', action=action, country_id=7, target_echo='8:9')
