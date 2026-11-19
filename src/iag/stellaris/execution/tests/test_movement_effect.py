from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.stellaris.execution.movement_effect import fleet_observation, movement_outcome
from iag.stellaris.execution.native_domain import NativeDomainProvider


def observation(system, order='', present=True):
    body = f'movement_manager={{ coordinate={{ x=0 y=0 origin={system} }} }}\ncurrent_order={{ {order} }}'
    return fleet_observation(7, body if present else None)


@pytest.fixture
def movement():
    target = {'fleet_id': 7, 'destination_system_id': 20}
    order = 'move_to_system_point_order={ coordinate={ x=0 y=0 origin=20 } order_id=99 }'
    return target, observation(10), observation(10, order), observation(20)


def test_arrival_requires_new_installed_order_and_clearance(movement):
    target, before, installed, arrived = movement
    assert movement_outcome(*movement)['verified']
    assert movement_outcome(target, before, installed, installed)['state'] == 'pending'
    assert not movement_outcome(target, installed, installed, arrived)['verified']
    assert not movement_outcome(target, before, before, arrived)['verified']


@pytest.mark.parametrize('change,reason', [
    (lambda r: r.update(fleet_id=8), 'fleet_identity_mismatch'),
    (lambda r: r.update(present=False), 'fleet_absent_from_complete_saved_state'),
    (lambda r: r.update(current_order='move_to_system_point_order={ coordinate={ origin=20 } order_id=101 }'),
     'installed_order_replaced'),
    (lambda r: r['movement'].update(current_system_id=15), 'order_cleared_away_from_destination'),
])
def test_missing_replaced_or_other_fleet_never_promoted(movement, change, reason):
    target, before, installed, current = movement
    change(current)
    result = movement_outcome(target, before, installed, current)
    assert not result['verified'] and result['reason'] == reason


def test_catapult_scatter_completion_is_distinct_from_requested_arrival():
    target = {'fleet_id': 7, 'destination_system_id': 20, 'movement_mode': 'catapult'}
    installed = observation(10, 'quantum_catapult_order={ actual_target=21 '
        'sub_order={ move_to_system_point_order={ order_id=123 coordinate={ origin=10 } } } order_id=99 }')
    result = movement_outcome(target, observation(10), installed, observation(21))
    assert result['verified'] and result['order_id'] == 99
    assert result['actual_system_id'] == 21 and not result['requested_destination_reached']
    assert movement_outcome(target, observation(10), installed, installed)['state'] == 'pending'


@pytest.fixture
def domain(movement):
    target, before, installed, arrived = movement
    candidate = SimpleNamespace(scope='controlled_fleet_semantic_target', target=target, command_name='fleet_fly_to_coordinates',
        actor_country_id=0, context=SimpleNamespace(world_identity=10, instance_id=11, country_id=0))
    frame = {'world_identity': 10, 'instance_id': 11, 'country_id': 0,
             'game_date': 100, 'paused': True, 'post_invocations': 1}
    receipt = {'before': {**frame, 'game_date': 80}, 'after': {**frame, 'game_date': 80},
               'effect_state_before': {'kind': 'saved_fleet_movement', 'fleet': before},
               'effect_state_after': {'kind': 'saved_fleet_movement', 'fleet': installed}}
    store = SimpleNamespace(native_request_receipt=Mock(return_value={'candidate_id':'c', 'phase':'execution_observed',
        'response':SimpleNamespace(evidence={'execution_receipt':receipt})}), get=Mock(return_value=candidate),
        _execution_observed=Mock(return_value=True), finish=Mock())
    instance = object.__new__(NativeDomainProvider)
    instance.store = store
    instance.native_suspended = False
    instance._custom_effect_reader = True
    instance.operator = None
    instance._state = Mock(side_effect=lambda _country=None: dict(frame))
    instance.effect_reader = Mock(return_value={'kind':'saved_fleet_movement','fleet':arrived,'save':'original-evidence'})
    return instance, frame, receipt


@pytest.mark.parametrize('scope', ['controlled_fleet_adjacent_system', 'controlled_fleet_semantic_target',
                                  'controlled_fleet_owned_active_order'])
def test_reconcile_promotes_existing_receipt_without_post_or_rewriting_initial_evidence(domain, scope):
    instance, _, receipt = domain
    instance.store.get.return_value.scope = scope
    frozen = deepcopy(receipt)
    result = instance.reconcile_movement('original-id')
    assert result['verified']
    assert receipt == frozen
    promoted = instance.store.finish.call_args.args[2]
    assert promoted['postcondition_verified'] and promoted['effect_query']
    assert promoted['effect_state_after'] == frozen['effect_state_after']
    assert promoted['movement_completion']['result']['actual_system_id'] == 20


@pytest.mark.parametrize('field,value', [('world_identity',99),('instance_id',99),('country_id',99),
                                       ('paused',False),('game_date',70)])
def test_reconcile_rejects_changed_world_or_rewind(domain, field, value):
    instance, frame, _ = domain
    frame[field] = value
    with pytest.raises(ValueError):
        instance.reconcile_movement('original-id')
    instance.store.finish.assert_not_called()


def test_unresolved_dispatch_is_not_arrival(domain):
    instance, _, _ = domain
    instance.store.native_request_receipt.return_value['phase'] = 'indeterminate'
    assert instance.reconcile_movement('original-id') is None
    instance.effect_reader.assert_not_called()
    instance.store.finish.assert_not_called()


def test_query_must_remain_frozen(domain):
    instance, frame, _ = domain
    instance._state.side_effect = [dict(frame), {**frame, 'post_invocations': 2}]
    with pytest.raises(ValueError, match='frozen'):
        instance.reconcile_movement('original-id')
    instance.store.finish.assert_not_called()


def test_mia_coordinate_is_not_arrival(movement):
    target, before, installed, current = movement
    current = fleet_observation(7, 'movement_manager={ coordinate={ origin=20 } }\n'
                                'mia_from={ origin=10 }\ncurrent_order={ }')
    assert movement_outcome(target, before, installed, current)['reason'] == 'fleet_missing_in_action'


def test_suspended_runtime_never_queries(domain):
    instance, _, _ = domain
    instance.native_suspended = True
    assert instance.reconcile_movement('original-id') is None
    instance.effect_reader.assert_not_called()


def test_verified_completion_is_idempotent_read_only(domain):
    instance, _, _ = domain
    first = instance.reconcile_movement('original-id')
    recorded = instance.store.native_request_receipt.return_value
    recorded['phase'] = 'live_verified'
    recorded['response'].evidence['execution_receipt'] = instance.store.finish.call_args.args[2]
    instance.effect_reader.reset_mock()
    assert instance.reconcile_movement('original-id') == first
    instance.effect_reader.assert_not_called()
