"""Application-only fleet lookup with synthetic, sorted Native transport rows."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.applications.native_discovery import query_native_actions
from iag.applications.native_selectors import BUILD
from iag.applications.native_tools import native_instance_schema
from iag.harness.tests.test_native_discovery import fixture  # noqa: F401
from iag.stellaris.execution.broker import _runtime_target_model
from iag.stellaris.execution.native_domain import NativeDomainProvider
from iag.stellaris.execution.native_runtime import NativeRuntimeParameter


@pytest.fixture
def fleet(fixture, monkeypatch):  # noqa: F811
    f = fixture
    f.provider.sdk['build_id'] = BUILD
    f.frame = dict(f.op.status(), country_id=f.authority.actor_country_id)
    f.op.status = lambda: dict(f.frame)
    f.keys = [(0x2000000 + i // 4, 100 + i % 4) for i in range(1024)]
    f.target = dict(zip(('fleet_id', 'destination_system_id'), f.keys[-1], strict=True))
    f.tool_model = f.cap.tool.model_copy(update={'action_type': 'move_fleet', 'parameters': tuple(
        NativeRuntimeParameter(name=k, parameter_type='uint32', required=True, description=k,
                               minimum=0, maximum=0xfffffffe) for k in f.target)})
    f.tool = dict(f.tool_model.model_dump(mode='json'), execution_ready=True)
    f.service.capabilities = Mock(return_value=[f.tool])
    target_model = _runtime_target_model(f.tool_model)
    monkeypatch.setattr(f.service.broker.registry, 'get', lambda *_a: SimpleNamespace(validate_target=target_model.model_validate))
    monkeypatch.setattr(f.provider, '_bind_target', lambda **_k: None)
    monkeypatch.setattr(f.provider, 'prepare', Mock(side_effect=AssertionError('No prefix fallback')))
    monkeypatch.setattr(f.store, 'candidates', Mock(side_effect=AssertionError('No history lookup')))
    f.probes, f.rejections = [], {}
    f.catalog = SimpleNamespace(build_id=BUILD, semantic_validation_sources=('native_domain',),
                                native_candidate_limit=lambda _c: 65536)
    def probe(**kw):
        index = kw['offset']
        f.probes.append(index)
        assert kw['budget'] == kw['limit'] == 1
        if not f.keys:
            return {'candidate_count': 0, 'evaluated': 1, 'candidates': [], 'rejected': []}
        key = f.keys[index]
        identity = f'country={f.frame["country_id"]};fleet={key[0]};origin=99;destination={key[1]};x=1;y=-2;height=0;randomized=0'
        candidate = f.cap.model_copy(update={'tool': f.tool_model, 'construction_source': 'native_domain',
            'command_name': 'fleet_fly_to_coordinates', 'candidate_index': index,
            'target': {'fleet_id': key[0], 'destination_system_id': key[1]}, 'native_identity': identity})
        rejected = [{'candidate_index': index, 'candidate_identity': identity, 'native_rule_false': True,
                     'reason': f.rejections[index]}] if index in f.rejections else []
        return {'candidate_count': len(f.keys), 'evaluated': 1,
                'candidates': [] if rejected else [candidate], 'rejected': rejected}
    f.domain = SimpleNamespace(_candidate_catalog=lambda: f.catalog,
        command_for_action=lambda _a: 'fleet_fly_to_coordinates', native_suspended=False,
        _native_movement=NativeDomainProvider._native_movement,
        command_candidate_page=Mock(side_effect=probe))
    f.provider.native_domain_provider = f.domain
    return f


def exact(f, **kwargs):
    with f.provider.using_operator(f.op):
        return query_native_actions(f.service, action_type='move_fleet', **(kwargs or {'target': f.target}))


def test_cold_exact_target_uses_selector_when_no_contract_exists(fleet, monkeypatch):
    """T-036: real _bind_target raises with no recorded contract; exact movement must not stop there."""
    f = fleet
    monkeypatch.setattr(f.provider, '_bind_target', Mock(side_effect=ValueError('No recovered contract with native evidence')))
    monkeypatch.setattr(f.service.store, 'contracts', lambda: [])
    result = exact(f)
    assert result['status'] == 'native_valid', result
    assert result['instances'][0]['parameters'] == f.target
    assert not f.provider._bind_target.called


def test_tail_without_history_uses_logarithmic_lookup(fleet):
    result = exact(fleet)
    assert result['status'] == 'native_valid', result
    assert result['instances'][0]['parameters'] == fleet.target
    assert fleet.probes[-1] == 1023 and len(fleet.probes) <= 12
    assert fleet.op.calls == 0
    assert not {'offset', 'next_offset', 'continuation'} & result.keys()
    assert list(fleet.provider.output.glob('fleet-selector-*/mapping-1023.json'))


@pytest.mark.parametrize('valid', [True, False, None])
def test_direct_native_target_does_not_enter_index_search(fleet, valid):
    f = fleet
    f.catalog.native_movement_target_version = 1
    f.target['destination_system_id'] = 99999  # Absent from the indexed domain.
    identity = (f'native_movement.{f.target["fleet_id"]}.99999;country=0;'
                f'fleet={f.target["fleet_id"]};origin=99;destination=99999;x=1;y=-2;height=0;randomized=0')
    value = SimpleNamespace(native_is_valid=valid, world_identity=f.frame['world_identity'],
        game_date_before=f.frame['game_date'], game_date_after=f.frame['game_date'],
        candidate_identity=identity, native_reason='Closed borders' if valid is False else '',
        reason='query unavailable' if valid is None else '', model_dump=lambda **_kw: {'fixture':True})
    f.domain.validate_movement_target = Mock(return_value=value)
    f.domain.register = Mock(return_value=f.cap.model_copy(update={'target':f.target, 'tool':f.tool_model,
        'construction_source':'native_domain', 'scope':'controlled_fleet_semantic_target',
        'command_name':'fleet_fly_to_coordinates', 'candidate_index':0, 'native_identity':identity}))
    result = exact(f)
    assert not f.probes and f.domain.validate_movement_target.call_count == 1
    assert result['status'] == ('native_valid' if valid else 'rule_not_satisfied' if valid is False else 'capability_gap')
    assert f.domain.register.call_count == int(valid is True)
    assert result['coverage']['validation_attempts'] == 1
    assert not {'offset','next_offset','continuation'} & result.keys()


@pytest.mark.parametrize('mode', ['jump', 'catapult'])
@pytest.mark.parametrize('valid', [True, False, None])
def test_active_order_exact_target_is_one_current_validation(fleet, monkeypatch, mode, valid):
    f = fleet
    action = 'native_queue_fleet_order_command'
    target = {'fleet_id':7,'destination_system_id':300,'movement_mode':mode}
    tool = f.tool_model.model_copy(update={'action_type':action,'parameters':(
        NativeRuntimeParameter(name='fleet_id',parameter_type='uint32',required=True,description='Controlled fleet',minimum=0,maximum=0xfffffffe),
        NativeRuntimeParameter(name='destination_system_id',parameter_type='uint32',required=True,description='Target system',minimum=0,maximum=0xfffffffe),
        NativeRuntimeParameter(name='movement_mode',parameter_type='string',required=True,description='jump or catapult',maximum_length=8),)})
    f.service.capabilities.return_value = [dict(tool.model_dump(mode='json'),execution_ready=True)]
    target_model = _runtime_target_model(tool)
    monkeypatch.setattr(f.service.broker.registry,'get',lambda *_:SimpleNamespace(validate_target=target_model.model_validate))
    value = SimpleNamespace(native_is_valid=valid,native_rule_valid=valid,world_identity=f.frame['world_identity'],
        instance_id=f.frame['instance_id'],country_id=f.frame['country_id'],game_date_before=f.frame['game_date'],
        game_date_after=f.frame['game_date'],fixture_paused=True,native_reason='Cooldown' if valid is False else '',
        reason='Unavailable' if valid is None else '',model_dump=lambda **_:{'fixture':True})
    f.domain.validate_fleet_order_target = Mock(return_value=value)
    f.domain.register = Mock(return_value=f.cap.model_copy(update={'target':target,'tool':tool,
        'construction_source':'native_domain','scope':'controlled_fleet_owned_active_order',
        'command_name':'queue_fleet_order_command','candidate_index':0}))
    with f.provider.using_operator(f.op):
        result = query_native_actions(f.service,action_type=action,target=target)
    assert result['status'] == ('native_valid' if valid else 'rule_not_satisfied' if valid is False else 'capability_gap')
    f.domain.validate_fleet_order_target.assert_called_once_with(country_id=0,target=target)
    f.domain.command_candidate_page.assert_not_called()
    assert f.domain.register.call_count == int(valid is True)
    assert f.op.calls == 0
    assert not {'offset','continuation','next_offset'} & result.keys()


def test_rejection_midpoints_still_supply_current_order(fleet):
    fleet.rejections = {i: 'In combat' for i in range(1023)}
    assert exact(fleet)['status'] == 'native_valid'


def test_target_rejection_is_not_domain_gap(fleet):
    fleet.rejections[1023] = 'Movement not allowed while in combat'
    result = exact(fleet)
    assert result['status'] == 'rule_not_satisfied' and not result['instances']
    assert result['reason'] == fleet.rejections[1023]


def test_same_date_changed_domain_rebuilt(fleet):
    assert exact(fleet)['status'] == 'native_valid'
    fleet.keys = fleet.keys[512:]
    fleet.probes.clear()
    assert exact(fleet)['status'] == 'native_valid'
    assert fleet.probes[-1] == 511


def test_complete_eq_filters_do_not_scan_prefix(fleet):
    assert exact(fleet, filters={k: {'eq': v} for k, v in fleet.target.items()})['status'] == 'native_valid'
    assert len(fleet.probes) <= 12


@pytest.mark.parametrize('field,value', [('world_identity', 999), ('instance_id', 999),
                                        ('country_id', 999), ('game_date', 999), ('post_invocations', 10)])
def test_changed_frame_never_offered(fleet, field, value):
    original = fleet.domain.command_candidate_page.side_effect
    def change(**kw):
        page = original(**kw)
        fleet.frame[field] = value
        return page
    fleet.domain.command_candidate_page.side_effect = change
    # The outer query also rejects frame drift instead of returning stale data.
    with pytest.raises(ValueError, match='boundary|frame|identity'):
        exact(fleet)
    assert not list(fleet.service.offers.glob('*.json'))


@pytest.mark.parametrize('change', ['missing_identity', 'wrong_actor', 'wrong_index', 'wrong_target', 'count_changed', 'not_started'])
def test_unqualified_probe_is_gap_not_guessed_index(fleet, change):
    original = fleet.domain.command_candidate_page.side_effect
    def corrupt(**kw):
        page = original(**kw)
        c = page['candidates'][0]
        if change == 'missing_identity':
            page.update(candidates=[], rejected=[{'candidate_index': kw['offset'], 'native_rule_false': True, 'reason': 'invalid'}])
        elif change == 'wrong_actor':
            page['candidates'] = [c.model_copy(update={'native_identity': c.native_identity.replace('country=0;', 'country=1;')})]
        elif change == 'wrong_index':
            page['candidates'] = [c.model_copy(update={'candidate_index': kw['offset'] + 1})]
        elif change == 'wrong_target':
            page['candidates'] = [c.model_copy(update={'target': fleet.target})]
        elif change == 'count_changed' and kw['offset']:
            page['candidate_count'] += 1
        elif change == 'not_started':
            page['evaluated'] = 0
        return page
    fleet.domain.command_candidate_page.side_effect = corrupt
    result = exact(fleet)
    assert result['status'] == 'capability_gap' and not result['instances'], result


def test_unchanged_native_address_limit_is_not_bypassed(fleet):
    fleet.catalog.native_candidate_limit = lambda _c: 16
    result = exact(fleet)
    assert result['status'] == 'capability_gap' and max(fleet.probes) < 16
    assert result['coverage']['selector_addressable_count'] == 16


def test_absent_destination_does_not_mean_globally_unreachable(fleet):
    fleet.target['destination_system_id'] = 1000
    result = exact(fleet)
    assert result['status'] == 'capability_gap'
    assert 'other FTL routes' in result['reason']


def test_movement_schema_scope_is_role_local(fleet):
    military = native_instance_schema([fleet.tool])
    assert 'adjacent hyperlanes only' in military['function']['description']
    economy = native_instance_schema([dict(fleet.tool, action_type='start_research')])
    assert 'move_fleet' not in str(economy) and 'catapults' not in str(economy)


def test_uncertain_native_failure_is_not_retried(fleet):
    def isolate(**_kw):
        fleet.domain.native_suspended = True
        raise RuntimeError('Native uncertain')
    fleet.domain.command_candidate_page.side_effect = isolate
    with pytest.raises(RuntimeError, match='uncertain'):
        exact(fleet)
    assert fleet.provider.native_suspended
    assert fleet.domain.command_candidate_page.call_count == 1


def test_observed_sort_violation_is_not_trusted(fleet):
    fleet.keys[512] = (1, 100)
    result = exact(fleet)
    assert result['status'] == 'capability_gap' and 'order changed' in result['reason']


def test_empty_domain_never_claims_all_modes_unreachable(fleet):
    fleet.keys = []
    result = exact(fleet)
    assert result['status'] == 'capability_gap' and 'does not prove' in result['reason']


def test_compiler_uses_same_exact_resolution(fleet):
    from iag.harness.contracts import HarnessAction
    from iag.harness.native import NativeHarnessAdapter

    app = fleet.service.authority.application_id
    adapter = NativeHarnessAdapter({('play', str(fleet.authority.actor_country_id), app): fleet.service},
                                   application_id=app, domain='military')
    with fleet.provider.using_operator(fleet.op):
        action = adapter.prepare_action('play', str(fleet.authority.actor_country_id),
            HarnessAction(action_type='move_fleet', arguments=fleet.target))
    assert set(action.arguments) == {'instance_id'}
    assert len(fleet.probes) <= 12 and fleet.op.calls == 0
