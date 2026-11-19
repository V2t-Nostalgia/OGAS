"""Current semantic selectors without prior candidate discovery or Native writes."""
import hashlib
import json
import struct
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.applications.native_discovery import query_native_actions
from iag.applications.native_selectors import (
    ALTERNATIVES_PATH,
    BUILD,
    SelectorMap,
    _alternatives,
    current_selector_map,
    research_positions,
)
from iag.harness.tests.test_native_discovery import (
    fixture,  # noqa: F401 - shared real Provider fixture
)
from iag.stellaris.execution.broker import _runtime_target_model
from iag.stellaris.execution.native_object_state import NativeObjectState
from iag.stellaris.execution.native_runtime import NativeRuntimeParameter
from iag.stellaris.execution.native_sdk import catalog_fingerprint


def projection(sdk, frame, groups):
    def token(value):
        return struct.pack('<H', value)
    def string(value):
        raw = value.encode()
        return token(0x0f) + struct.pack('<H', len(raw)) + raw
    body = token(0x323f) + token(1) + token(3)
    for area, keys in groups:
        body += token(area) + token(1) + token(3) + b''.join(string(k) for k in keys) + token(4)
    body += token(4)
    return NativeObjectState.model_validate({
        'schema':'ogas.native_object.v2', 'native_type':'CCountry', 'reference':frame['country_id'],
        'operation':'serialize', 'accessor':'-', 'sdk_fingerprint':catalog_fingerprint(sdk),
        'world_identity':frame['world_identity'], 'instance_id':frame['instance_id'],
        'game_date_before':frame['game_date'], 'game_date_after':frame['game_date'], 'tick':1,
        'actor_country_id':frame['country_id'], 'frozen_date_required':True, 'authorization':'research',
        'resolved':True, 'submitted':False, 'elapsed_ns':1, 'function_rva':36912368,
        'encoding':'cbinwriter_members', 'total_bytes':len(body), 'returned_bytes':len(body),
        'max_bytes':131072, 'effective_max_bytes':131072, 'truncated':False,
        'sha256':hashlib.sha256(body).hexdigest(), 'prefix_sha256':hashlib.sha256(b'').hexdigest(),
        'data_hex':'', 'output_mode':'paths', 'expected_size_ceiling':1048576,
        'previous_observed_bytes':0, 'profile_size_exceeded':False, 'matched_paths':1,
        'selections':({'path':ALTERNATIVES_PATH, 'begin':0, 'end':len(body),
            'sha256':hashlib.sha256(body).hexdigest(), 'data_hex':body.hex()},)})


@pytest.fixture
def research(fixture, monkeypatch):  # noqa: F811 - pytest fixture injection
    f = fixture
    f.provider.sdk['build_id'] = BUILD
    f.frame = dict(f.op.status(), country_id=f.authority.actor_country_id, research_state=[])
    f.op.status = lambda: dict(f.frame)
    f.groups = [(0x40af, ['tech_a', 'tech_b']), (0x409f, ['tech_c'])]
    f.world.native_object_state = Mock(side_effect=lambda *_a, **_k: projection(f.provider.sdk, f.frame, f.groups))
    f.world.definitions = Mock(return_value={'tech_a':100, 'tech_b':200, 'tech_c':300})
    f.tool_model = f.cap.tool.model_copy(update={'action_type':'start_research', 'parameters':(
        NativeRuntimeParameter(name='area', parameter_type='string', required=True, description='Research area.', maximum_length=16),
        NativeRuntimeParameter(name='technology_id', parameter_type='string', required=True, description='Technology key.', maximum_length=160))})
    f.tool = dict(f.tool_model.model_dump(mode='json'), execution_ready=True, execution_observed=False)
    f.service.capabilities = Mock(return_value=[f.tool])
    model = _runtime_target_model(f.tool_model)
    monkeypatch.setattr(f.service.broker.registry, 'get', lambda _a: SimpleNamespace(validate_target=model.model_validate))
    monkeypatch.setattr(f.provider, '_bind_target', lambda **_k: None)
    monkeypatch.setattr(f.provider, 'prepare', Mock(side_effect=AssertionError('No prefix fallback')))
    monkeypatch.setattr(f.store, 'candidates', list)
    f.validation_positions = []
    f.target = {'area':'society', 'technology_id':'tech_c'}
    def page(**kwargs):
        f.validation_positions.append(kwargs['offset'])
        assert kwargs['budget'] == kwargs['limit'] == 1
        rows, _ = research_positions([keys for _area, keys in f.groups], f.world.definitions())
        key = dict(rows)[kwargs['offset']]['technology_id']
        candidate = f.cap.model_copy(update={'tool':f.tool_model, 'construction_source':'native_domain',
            'command_name':'research_technology_command', 'candidate_index':kwargs['offset'],
            'target':{'area':'society' if key == 'tech_c' else 'physics','technology_id':key},
            'native_identity':f"country={f.frame['country_id']};technology={key}"})
        return {'candidates':[candidate], 'rejected':[], 'evaluated':1}
    f.domain = SimpleNamespace(_candidate_catalog=lambda:SimpleNamespace(build_id=BUILD),
        native_suspended=False, command_for_action=lambda _a:'research_technology_command',
        command_candidate_page=Mock(side_effect=page))
    f.provider.native_domain_provider = f.domain
    return f


def exact(f):
    with f.provider.using_operator(f.op):
        return query_native_actions(f.service, action_type='start_research', target=f.target)


def test_fresh_research_target_resolves_without_history(research):
    f = research
    result = exact(f)
    assert result['status'] == 'native_valid', result
    assert f.validation_positions == [2]
    assert result['instances'][0]['parameters'] == f.target
    assert f.op.calls == 0
    assert list(f.provider.output.glob('semantic-selector-*/mapping.json'))
    bindings = next(f.provider.output.glob('semantic-selector-*/definition-bindings.json'))
    assert json.loads(bindings.read_text()) == {'tech_a':100, 'tech_b':200, 'tech_c':300}


def test_reordered_alternatives_rebuild_index_same_date(research):
    f = research
    assert exact(f)['status'] == 'native_valid'
    f.groups = [(0x40af, ['tech_b']), (0x409f, ['tech_c'])]
    assert exact(f)['status'] == 'native_valid'
    assert f.validation_positions == [2,1]
    assert f.world.native_object_state.call_count == 2


def test_map_bidirectional_and_cross_frame_rejected():
    frame = {'world_identity':1, 'instance_id':2, 'country_id':3, 'game_date':4, 'paused':True, 'post_invocations':0}
    mapping = SelectorMap('c', frame, ((17, {'technology_id':'tech_a'}),), 'test')
    assert mapping.indices(mapping.semantic(17, frame), frame) == (17,)
    for field, value in [('world_identity',7), ('instance_id',8), ('country_id',9), ('game_date',10), ('post_invocations',1), ('paused',False)]:
        with pytest.raises(ValueError, match='frame'):
            mapping.indices({'technology_id':'tech_a'}, dict(frame, **{field:value}))
    with pytest.raises(ValueError, match='absent'):
        mapping.semantic(18, frame)


def test_native_identity_change_is_not_substitution(research):
    f = research
    page = f.domain.command_candidate_page.side_effect
    def mismatch(**kw):
        value = page(**kw)
        value['candidates'][0] = value['candidates'][0].model_copy(update={'target':{'area':'society','technology_id':'other'}})
        return value
    f.domain.command_candidate_page.side_effect = mismatch
    result = exact(f)
    assert result['status'] == 'capability_gap' and result['instances'] == []
    assert not list(f.service.offers.glob('*.json'))


def test_rejected_exact_target_retains_native_reason(research):
    f = research
    f.domain.command_candidate_page.side_effect = None
    f.domain.command_candidate_page.return_value = {'candidates':[], 'evaluated':1, 'rejected':[
        {'native_rule_false':True, 'candidate_identity':f"country={f.frame['country_id']};technology=tech_c",
         'reason':'Already researching this technology'}]}
    result = exact(f)
    assert result['status'] == 'rule_not_satisfied'
    assert 'Already researching' in result['reason']


@pytest.mark.parametrize('changes', [{'world_identity':999}, {'actor_country_id':999},
    {'reference':999}, {'game_date_after':999}, {'truncated':True}, {'frozen_date_required':False}])
def test_wrong_or_incomplete_projection_never_validates(research, changes):
    f = research
    state = projection(f.provider.sdk, f.frame, f.groups).model_copy(update=changes)
    f.world.native_object_state.side_effect = None
    f.world.native_object_state.return_value = state
    result = exact(f)
    assert result['status'] == 'capability_gap' and not f.validation_positions


def test_missing_definition_is_gap_not_index_shift(research):
    f = research
    f.world.definitions.return_value = {'tech_b':200,'tech_c':300}
    assert exact(f)['status'] == 'capability_gap'
    assert not f.validation_positions


def test_research_native_caps_and_pointer_dedup_are_preserved():
    definitions = {f'tech_{i}':i+1 for i in range(80)}
    rows, limitations = research_positions([['tech_0','tech_0','tech_1'], ['tech_2']], definitions)
    assert [values['technology_id'] for _,values in rows] == ['tech_0','tech_1','tech_2']
    rows, limitations = research_positions([list(definitions)], definitions)
    assert len(rows) == 16 and rows[-1][1]['technology_id'] == 'tech_15'
    assert set(limitations) == {'native_research_candidate_cap_16','native_research_per_area_scan_cap_64'}


def test_outside_producer_cap_does_not_probe_or_claim_illegal(research):
    f = research
    f.groups = [(0x40af,[f'tech_{i}' for i in range(20)]), (0x409f,['tech_c'])]
    f.world.definitions.return_value = {**{f'tech_{i}':i+1 for i in range(20)},'tech_c':100}
    result = exact(f)
    assert result['status'] == 'capability_gap' and not f.validation_positions
    assert 'native_research_candidate_cap_16' in result['coverage']['selector_limitations']


def test_stop_research_uses_current_list_not_alternatives(research):
    f = research
    f.frame['research_state'] = [{'area':0,'technology':'tech_b'}, {'area':2,'technology':'tech_c'}]
    with f.provider.using_operator(f.op):
        mapping = current_selector_map(f.service, f.op, f.frame, 'stop_research')
    assert mapping.indices({'technology_id':'tech_c'}, f.frame) == (1,)
    assert mapping.command == 'cancel_research_technology_command'
    f.world.native_object_state.assert_not_called()


def test_building_mapping_retains_native_position_and_zone_is_not_assumed(research):
    f = research
    f.world.construction_positions = Mock(return_value=[{'index':399,'colony':7,'building':'lab'}])
    with f.provider.using_operator(f.op):
        mapping = current_selector_map(f.service, f.op, f.frame, 'build_building')
    assert mapping.indices({'colony_id':7,'zone_id':9,'building_id':'lab'}, f.frame) == (399,)
    assert 'zone_id' not in mapping.semantic(399, f.frame)
    assert mapping.limitations


def test_fleet_does_not_guess_origin_from_unqualified_saved_state(research):
    f = research
    assert current_selector_map(f.service, f.op, f.frame, 'move_fleet') is None
    f.world.native_object_state.assert_not_called()


def test_wrong_build_is_a_gap(research):
    f = research
    f.domain._candidate_catalog = lambda: SimpleNamespace(build_id='different')
    result = exact(f)
    assert result['status'] == 'capability_gap' and not f.validation_positions


def test_projection_duplicate_areas_rejected(research):
    f = research
    state = projection(f.provider.sdk, f.frame, [(0x409f,['tech_c']), (0x409f,['tech_a'])])
    with pytest.raises(ValueError, match='area structure'):
        _alternatives(state, f.provider.sdk, f.frame, f.frame['country_id'])
