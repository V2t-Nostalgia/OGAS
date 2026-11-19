"""Application-only orchestration; fake Native transport, real Recipe/Provider."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from iag.applications.native_discovery import query_native_actions
from iag.applications.native_tools import native_instance_schema
from iag.harness.native import NativeHarnessAdapter
from iag.stellaris.execution.capability_provider import NativeRuleRejected
from iag.stellaris.execution.native_candidates import (
    RecipeConstraint,
    RecipeEvidence,
    RecipeField,
    RecipeHop,
)
from iag.stellaris.execution.native_capabilities import generated_capability
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_relation_graph import (
    NativeCollection,
    NativeNode,
    RelationEdge,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.tests.test_native_capabilities import validation


@pytest.fixture
def fixture():
    from iag.stellaris.execution.tests.test_native_play import NativePlayTests
    f = NativePlayTests()
    f.setUp()
    try:
        f.cap = generated_capability(f.store.context, 'colony_fixture', 'CFixture', (
            *f.cap.bindings, NativeProbeBinding(field='colony', storage_kind='ref', reference_type='CColony', value=1000)), 'country')
        f.store.validated(f.cap, validation(f.cap))
        f.recipe = f.recipe.model_copy(update={'command': f.cap.command_name, 'fields': (
            f.recipe.fields[0], RecipeField(name='colony', storage_kind='ref', native_type='CColony',
                role='owned', source='relation', constraints=(RecipeConstraint(anchor='$actor',
                    hops=(RecipeHop(owner_class='CCountry', token_path=(100,), element_class='CColony'),),
                    evidence=(RecipeEvidence(source='oracle_table', references=('fixture',)),)),)))})
        f.store.put_recipe(f.recipe)
        members = [NativeNode('CColony', 1000+i) for i in range(400)]
        edges = tuple(RelationEdge(f.root, node, (100,), i, (i*4, i*4+4), 'b'*64, (1,)) for i, node in enumerate(members))
        f.graph = replace(f.graph, members={(f.root, (100,)): NativeCollection(f.root, (100,), 'CColony', 'list', edges, True, ())})
        f.service = NativePlayService(f.provider, f.authority.model_copy(update={'granted_action_types': (f.cap.tool.action_type,)}), campaign_id='play')
        f.service.broker.capabilities()
        f.tool = {**f.cap.tool.model_dump(mode='json'), 'execution_ready': True,
                  'verification_state': 'native_valid', 'execution_observed': False}
        f.service.capabilities = Mock(return_value=[f.tool])
        f.service._instance_result = Mock(side_effect=lambda _a, r: r)
        # Real generic witness verification is used; only effect reads are fake.
        f.world.check_reference_parameters = Mock()
        f.world.country_colonies = Mock(return_value=tuple(n.reference for n in members))
        yield f
    finally:
        f.doCleanups()


def run(f, **kwargs):
    with f.provider.using_operator(f.op):
        return query_native_actions(f.service, action_type=f.cap.tool.action_type, **kwargs)


@pytest.mark.parametrize('qualified', [False, True])
def test_cold_active_order_allows_only_qualified_exact_discovery(fixture, qualified):
    from iag.stellaris.execution.native_domain import active_order_parameters
    f = fixture
    action = 'native_queue_fleet_order_command'
    f.service.capabilities.return_value = [{**f.tool, 'action_type': action,
        'execution_ready': False, 'verification_scope': 'controlled_fleet_owned_active_order',
        'parameters': [p.model_dump(mode='json') for p in active_order_parameters()]}]
    f.provider.native_domain_provider = Mock()
    f.provider.native_domain_provider._candidate_catalog.return_value = SimpleNamespace(
        native_fleet_order_target_version=int(qualified))
    target = {'fleet_id': 7, 'destination_system_id': 300, 'movement_mode': 'jump'}
    f.service.broker.registry = Mock()
    f.service.broker.registry.get.return_value.validate_target.return_value.model_dump.return_value = target
    with f.provider.using_operator(f.op), patch('iag.applications.native_discovery._exact',
            side_effect=lambda _s, _o, _f, _t, _target, result: {**result, 'status': 'rule_not_satisfied'}) as exact:
        result = query_native_actions(f.service, action_type=action, target=target)
    assert exact.call_count == int(qualified)
    assert result['status'] == ('rule_not_satisfied' if qualified else 'capability_gap')
    assert not result['instances']
    assert f.op.calls == 0


def test_exact_target_after_all_old_prefixes_uses_one_validation(fixture):
    f = fixture
    with patch.object(f.service, 'available_instances', side_effect=AssertionError('No paging')):
        result = run(f, target={'field_colony': 1399})
    assert result['status'] == 'native_valid', result
    assert result['instances'][0]['parameters'] == {'field_colony': 1399}
    assert result['coverage']['validated'] == f.client.checks == 1
    assert f.op.calls == 0
    # The unchanged execution witness can revalidate the same tail target.
    candidate = f.store.get(result['instances'][0]['candidate_id'])
    with f.provider.using_operator(f.op):
        f.provider._current_parameter_witness(candidate, f.op, f.op.status(), f.path/'execution-proof')


def test_search_filters_before_native_validation_and_reports_partial_domain(fixture):
    f = fixture
    result = run(f, filters={'field_colony': {'gte': 1180, 'lte': 1189}},
                 order_by=[{'field': 'field_colony', 'direction': 'desc'}], limit=3)
    assert result['status'] == 'native_valid', result
    assert [i['parameters']['field_colony'] for i in result['instances']] == [1189, 1188, 1187]
    assert result['coverage']['validated'] == f.client.checks == 10
    assert result['coverage']['enumerated'] == 256
    assert result['coverage']['omitted_legal'] == 7
    assert result['coverage']['ranking_complete'] is False
    assert not {'offset', 'next_offset', 'continuation'} & result.keys()


def test_native_budget_not_output_limit(fixture):
    f = fixture
    result = run(f, limit=1, order_by=[{'field': 'field_colony', 'direction': 'desc'}])
    assert result['coverage']['validated'] == f.client.checks == 64
    assert result['instances'][0]['parameters']['field_colony'] == 1063
    assert not result['coverage']['ranking_complete']
    assert result['coverage']['unverified_remaining']


def test_complete_small_domain_and_no_match_are_truthful(fixture):
    f = fixture
    key = (f.root, (100,))
    collection = f.graph.members[key]
    f.graph = replace(f.graph, members={key: replace(collection, edges=collection.edges[:3])})
    result = run(f, order_by=[{'field':'field_colony','direction':'desc'}], limit=2)
    assert [i['parameters']['field_colony'] for i in result['instances']] == [1002,1001]
    assert result['coverage']['ranking_complete']
    assert result['coverage']['omitted_legal'] == 1
    empty = run(f, filters={'field_colony':{'eq':1399}})
    assert empty['status'] == 'no_match' and not empty['instances']
    assert empty['coverage']['validated'] == 0
    assert empty['coverage']['domain_complete']


@pytest.mark.parametrize('batch_limit', [0, 2])
def test_advertised_batch_uses_existing_provider_and_witnesses(fixture, batch_limit):
    f = fixture
    f.op.catalog = SimpleNamespace(request_pipeline_limit=8, semantic_validation_batch_limit=batch_limit)
    def validate_many(*, catalog, requests):
        assert not batch_limit or len(requests) <= batch_limit
        return tuple(f.client.validate_constraint_candidate(**r) for r in requests)
    with patch.object(f.client, 'validate_constraint_candidates', side_effect=validate_many, create=True) as batches:
        result = run(f, filters={'field_colony':{'in':[1200,1201,1202]}})
    assert result['status'] == 'native_valid'
    assert batches.call_count == (2 if batch_limit else 1) and f.client.checks == 3
    assert f.op.calls == 0


def test_native_uncertainty_stops_without_following_pages(fixture):
    f = fixture
    def uncertain(**_kwargs):
        f.provider.native_suspended = True
        raise ValueError('uncertain validation transport')
    with patch.object(f.provider,'prepare',side_effect=uncertain), pytest.raises(ValueError,match='uncertain'):
        run(f,target={'field_colony':1399})
    assert not list(f.service.offers.glob('*.json'))


def test_unknown_relation_is_gap_not_native_false(fixture):
    f = fixture
    result = run(f, target={'field_colony': 9999})
    assert result['status'] == 'capability_gap'
    assert not result['instances'] and f.client.checks == 0
    assert 'witness' in result['reason']


def test_native_rejection_reason_survives(fixture):
    f = fixture
    with patch.object(f.provider, 'prepare', side_effect=NativeRuleRejected('Insufficient minerals: requires 400, available 9')):
        result = run(f, target={'field_colony': 1399})
    assert result['status'] == 'rule_not_satisfied'
    assert 'requires 400' in result['reason']
    assert result['coverage']['scope'] == 'requested_tuple_only'


def test_failed_preparation_is_not_counted_as_native_validation(fixture):
    f = fixture
    with patch.object(f.provider,'prepare',side_effect=ValueError('codec not available')):
        result = run(f,filters={'field_colony':{'in':[1000,1001]}})
    assert result['coverage']['validation_attempts'] == 2
    assert result['coverage']['validated'] == 0
    assert result['status'] == 'incomplete'
    assert all(not r['native_rule_false'] for r in result['rejected'])


@pytest.mark.parametrize('kwargs', [
    {'target': {'field_colony': True}}, {'target': {}}, {'target': {'invented': 1000}},
    {'filters': {'other_role_parameter': {'eq': 1000}}},
    {'filters': {'field_colony': {'eq': '1000'}}}, {'limit': True}, {'limit': 17},
    {'order_by': [{'field': 'unrecovered_profit', 'direction': 'desc'}]},
    {'target': {'field_colony': 1000}, 'filters': {'field_colony': {'eq': 1000}}},
])
def test_invalid_constraints_fail_before_native(fixture, kwargs):
    with pytest.raises((ValueError, RuntimeError)):
        run(fixture, **kwargs)
    assert fixture.client.checks == 0


def test_unknown_action_does_not_leak_catalog_or_read_state(fixture):
    f = fixture
    with patch.object(f.service, '_frame', side_effect=AssertionError('No read')), pytest.raises(ValueError, match='authority'):
        query_native_actions(f.service, action_type='foreign_role_action', target={})


def test_native_only_exact_never_enters_first16_fallback(fixture):
    f = fixture
    f.provider.native_domain_provider = SimpleNamespace(command_for_action=lambda _a: 'index_only')
    with patch.object(f.provider, '_bind_target', return_value=None), patch.object(f.provider, 'prepare', side_effect=AssertionError('No prefix fallback')):
        result = run(f, target={'field_colony': 1399})
    assert result['status'] == 'capability_gap'
    assert 'native_index_only_exact_target_unavailable' in result['reason']
    assert f.client.checks == 0


def test_index_only_known_tail_selector_revalidated_without_prefix(fixture):
    f = fixture
    known = f.cap.model_copy(update={'construction_source': 'native_domain', 'candidate_index': 399,
                                    'native_identity': 'known_tuple', 'target': {'field_colony': 1399}})
    domain = SimpleNamespace(native_suspended=False, command_for_action=lambda _a: known.command_name,
        command_candidate_page=Mock(return_value={'candidates': [known], 'evaluated': 1, 'rejected': []}))
    f.provider.native_domain_provider = domain
    with patch.object(f.store, 'candidates', return_value=[known]), patch.object(f.provider, '_bind_target', return_value=None), patch.object(f.provider, 'prepare', side_effect=AssertionError('No prefix fallback')):
        result = run(f, target={'field_colony': 1399})
    assert result['status'] == 'native_valid'
    assert domain.command_candidate_page.call_args.kwargs['offset'] == 399
    assert domain.command_candidate_page.call_args.kwargs['budget'] == 1
    assert result['coverage']['validated'] == 1


def test_index_only_changed_selector_does_not_substitute_target(fixture):
    f = fixture
    known = f.cap.model_copy(update={'construction_source': 'native_domain', 'candidate_index': 399,
                                    'native_identity': 'known_tuple', 'target': {'field_colony': 1399}})
    wrong = known.model_copy(update={'target': {'field_colony': 1000}})
    f.provider.native_domain_provider = SimpleNamespace(native_suspended=False, command_for_action=lambda _a: known.command_name,
        command_candidate_page=Mock(return_value={'candidates': [wrong], 'evaluated': 1, 'rejected': []}))
    with patch.object(f.store, 'candidates', return_value=[known]), patch.object(f.provider, '_bind_target', return_value=None):
        result = run(f, target={'field_colony': 1399})
    assert result['status'] == 'capability_gap' and not result['instances']


def test_reviewed_optional_defaults_preserved_in_exact_identity(fixture):
    from iag.stellaris.execution.broker import _runtime_target_model
    f = fixture
    class WithExpected(_runtime_target_model(f.cap.tool)):
        expected_current_id: int | None = None
    spec = SimpleNamespace(validate_target=WithExpected.model_validate)
    known = f.cap.model_copy(update={'construction_source':'native_domain', 'candidate_index':399,
        'native_identity':'known_tuple', 'target':{'field_colony':1399, 'expected_current_id':None}})
    f.provider.native_domain_provider = SimpleNamespace(native_suspended=False, command_for_action=lambda _a: known.command_name,
        command_candidate_page=Mock(return_value={'candidates':[known], 'evaluated':1,'rejected':[]}))
    with patch.object(f.service.broker.registry,'get',return_value=spec), patch.object(f.store,'candidates',return_value=[known]), patch.object(f.provider,'_bind_target',return_value=None):
        result = run(f,target={'field_colony':1399})
        assert result['status'] == 'native_valid'
        assert result['instances'][0]['parameters']['expected_current_id'] is None
        with pytest.raises(ValueError):
            run(f,target={'field_colony':1399,'unreviewed_default':None})


def test_native_pages_consumed_once_in_backend_and_deduplicated(fixture):
    f = fixture
    f.provider.native_domain_provider = SimpleNamespace(command_for_action=lambda _a: 'index_only')
    offsets = []
    def page(_action, **kw):
        offsets.append(kw['offset'])
        index = kw['offset']//16
        return {'instances': [{'instance_id': 'x'+str(index), 'parameters': {'field_colony': 1000+index}}],
                'evaluated': 16, 'next_offset': kw['offset']+16 if index < 2 else None,
                'domain_complete': index == 2, 'status': 'native_valid'}
    with patch.object(f.service, 'available_instances', side_effect=page):
        result = run(f, filters={'field_colony': {'gte': 1002}})
    assert offsets == [0, 16, 32]
    assert result['instances'][0]['parameters']['field_colony'] == 1002
    assert result['coverage']['ranking_complete']
    assert result['coverage']['validated'] == 48
    assert 'after_native_validation' in result['coverage']['filter_stage']


def test_no_progress_is_incomplete_not_retry_loop(fixture):
    f = fixture
    f.provider.native_domain_provider = SimpleNamespace(command_for_action=lambda _a: 'index_only')
    with patch.object(f.service, 'available_instances', return_value={'instances': [], 'evaluated': 0, 'next_offset': 1}) as pages:
        result = run(f)
    assert pages.call_count == 1 and result['status'] == 'incomplete'


def test_exact_compiler_uses_application_resolver_not_four_pages(fixture):
    from iag.stellaris.execution.broker import _runtime_target_model
    f = fixture
    adapter = NativeHarnessAdapter({('play','0','etc'): f.service}, application_id='etc', domain='economy')
    action = SimpleNamespace(arguments={'field_colony':1399}, target_id='', action_type=f.cap.tool.action_type,
                             model_copy=Mock(side_effect=lambda update: update))
    model = _runtime_target_model(f.cap.tool)
    spec = SimpleNamespace(validate_target=lambda a: model.model_validate(a))
    with f.provider.using_operator(f.op), patch.object(f.service.broker.registry, 'get', return_value=spec), patch.object(f.service, 'available_instances', side_effect=AssertionError('No paging')):
        result = adapter.prepare_action('play', '0', action)
    assert len(result['arguments']['instance_id']) == 32
    assert f.client.checks == 1


def test_schema_contains_no_model_cursor(fixture):
    schema = native_instance_schema([fixture.tool])['function']['parameters']
    assert not {'offset', 'continuation', 'next_offset'} & schema['properties'].keys()
    assert {'target', 'filters', 'order_by', 'limit'} <= schema['properties'].keys()


def test_state_change_aborts_without_returning_stale_offer(fixture):
    f = fixture
    original = f.provider.prepare
    def change(**kwargs):
        candidate = original(**kwargs)
        state = f.op.status()
        f.op.status = lambda: {**state, 'game_date': 43}
        return candidate
    with patch.object(f.provider, 'prepare', side_effect=change), pytest.raises(ValueError, match='boundary'):
        run(f, target={'field_colony': 1399})
    assert not list(f.service.offers.glob('*.json'))
