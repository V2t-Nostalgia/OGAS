"""Offline exact-intent and native-memory fixtures; no live process or Post."""
import json
import re
import struct
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from iag.applications.native_tools import (
    NativeApplicationToolbox,
    market_schema,
    native_instance_schema,
)
from iag.harness.contracts import AgentRole
from iag.harness.native import NativeHarnessAdapter
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.tools import LazyToolRegistry, ModelToolSession
from iag.stellaris.execution.action_registry import (
    MarketTradeTarget,
    builtin_action_registry,
)
from iag.stellaris.execution.capability_provider import NativeRuleRejected
from iag.stellaris.execution.market_intent import (
    AMOUNT_RVA,
    AMOUNT_SIGNATURE,
    amount_terms,
    intent_snapshot,
    market_action,
)
from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot,
    CommandRecipe,
    NativeCandidateService,
    NativeValueDomain,
    RecipeEvidence,
    RecipeField,
)
from iag.stellaris.execution.native_capabilities import generated_capability
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_runtime import NativeProbeBinding as B
from iag.stellaris.execution.native_world import ReadOnlyWorld
from iag.stellaris.execution.tests.test_native_capabilities import validation


@pytest.mark.parametrize('resource,raw,lots,expected', [
    ('minerals', 10000000, 3, '300'), ('alloys', 2500000, 3, '75'),
    ('consumer_goods', 5000000, 3, '150'), ('mod_resource', 125000, 7, '8.75'),
])
def test_exact_resource_specific_quantity(resource, raw, lots, expected):
    terms = amount_terms(resource, lots, raw, 'energy')
    assert terms['resource_amount'] == expected
    assert terms['total_price'] is terms['fee'] is None
    assert terms['trade_kind'] == 'immediate'


@pytest.mark.parametrize('lots', [0, -1, True, 1.5, '1', 0x80000000])
def test_integer_lot_boundary(lots):
    with pytest.raises(ValueError, match='lots'):
        market_action('buy', 'minerals', lots)


def test_overflow_nontradable_and_monthly_are_not_silently_converted():
    for raw in (0, -1):
        with pytest.raises(ValueError, match='positive'):
            amount_terms('unity', 1, raw, 'energy')
    with pytest.raises(ValueError, match='overflows'):
        amount_terms('mod', 0x7fffffff, 0x7fffffffffffffff, 'energy')
    with pytest.raises(ValueError, match='monthly'):
        market_action('monthly_buy', 'minerals', 1)


def memory_world(raw=2500000):
    world = object.__new__(ReadOnlyWorld)
    from iag.stellaris.execution.native_world_layout import LAYOUT_452
    world.layout = LAYOUT_452
    world.base = 1000
    world.refresh = Mock()
    world.definitions = Mock(return_value={'alloys': 5000, 'energy': 6000})
    world.market_currency = Mock(return_value='energy')
    world.read = Mock(side_effect=lambda a, n: AMOUNT_SIGNATURE if a == 1000+AMOUNT_RVA
                      else struct.pack('<q', raw))
    return world


def test_current_native_definition_and_signature_not_static_resource_table():
    world = memory_world()
    assert world.market_trade_terms('alloys', 5)['resource_amount'] == '125'
    with pytest.raises(ValueError, match='currency'):
        world.market_trade_terms('energy', 1)
    with pytest.raises(ValueError, match='absent'):
        world.market_trade_terms('invented', 1)
    world.read = Mock(return_value=b'bad')
    with pytest.raises(ValueError, match='signature'):
        world.market_trade_terms('alloys', 1)


def test_mutating_definition_rejected():
    world = memory_world()
    world.definitions.side_effect = [{'alloys': 5000}, {'alloys': 7000}]
    with pytest.raises(ValueError, match='changed'):
        world.market_trade_terms('alloys', 1)


@pytest.fixture
def market():
    from iag.stellaris.execution.tests.test_native_play import NativePlayTests

    fixture = NativePlayTests()
    fixture.setUp()
    try:
        bindings = (
            B(field='trade_data.country', storage_kind='ref', reference_type='CCountry', value=0),
            B(field='trade_data.resource', storage_kind='definition_pointer', text_value='minerals', reference_type='', value=0),
            B(field='trade_data.trade_type', storage_kind='i32', value=0, reference_type=''),
            B(field='multiplier', storage_kind='i32', value=1, reference_type=''),
        )
        cap = generated_capability(fixture.store.context, 'market_buy_resource_command',
            'CMarketBuyResourceCommand', bindings, 'trade_data.country')
        fixture.store.validated(cap, validation(cap))
        fields = (
            RecipeField(name='trade_data.country', storage_kind='ref', native_type='CCountry', role='actor', source='actor'),
            RecipeField(name='trade_data.resource', storage_kind='definition_pointer', native_type='CStrategicResource', role='unconstrained', source='native_enumerator'),
            RecipeField(name='trade_data.trade_type', storage_kind='i32', role='unconstrained', source='sdk_value'),
            RecipeField(name='multiplier', storage_kind='i32', role='unconstrained', source='sdk_value'),
        )
        fields = tuple(field.model_copy(update={'evidence': (
            RecipeEvidence(source='oracle_table', references=('offline_market_fixture',)),)}) for field in fields)
        recipe = CommandRecipe(command=cap.command_name, build=fixture.store.context.build_id,
            sdk=fixture.store.context.sdk_fingerprint, relation_schema_sha256='a'*64, version=1, fields=fields)
        fixture.store.put_recipe(recipe)
        identity = fixture.graph.identity
        snapshot = CandidateSnapshot(fixture.graph, domains={
            'trade_data.resource': NativeValueDomain(identity, ('alloys', 'minerals'), True, 'current_native_definition_database', 'c'*64),
            'trade_data.trade_type': NativeValueDomain(identity, (0, 1), True, 'fixture', 'd'*64),
            'multiplier': NativeValueDomain(identity, (1,), False, 'producer_sample', 'e'*64),
        })
        fixture.snapshot_patch.stop()
        fixture.provider.candidate_snapshot = Mock(return_value=snapshot)
        fixture.world.market_trade_terms = Mock(side_effect=lambda resource, lots: amount_terms(resource, lots, 10000000, 'energy'))
        from iag.stellaris.execution.native_world_layout import LAYOUT_452
        fixture.world.layout = LAYOUT_452
        fixture.world.definitions = Mock(return_value={'alloys': 1, 'minerals': 2, 'energy': 3})
        fixture.world.market_currency = Mock(return_value='energy')
        fixture.world.check_reference_parameters = Mock()
        fixture.world.resources = Mock(return_value={'minerals': 10000000, 'energy': 200000000})
        authority = fixture.authority.model_copy(update={'granted_action_types': (cap.tool.action_type,)})
        service = NativePlayService(fixture.provider, authority, campaign_id='play')
        service.capabilities = Mock(return_value=[{'action_type': cap.tool.action_type,
            'execution_ready': True, 'verification_state': 'native_valid', 'execution_observed': False}])
        fixture.market_cap, fixture.market_recipe, fixture.market_snapshot = cap, recipe, snapshot
        fixture.market_service = service
        yield fixture
    finally:
        fixture.doCleanups()


def test_direct_intent_beyond_producer_sample_uses_one_real_provider_validation(market):
    f = market
    with f.provider.using_operator(f.op), patch.object(f.market_service, 'available_instances', side_effect=AssertionError('No paging')):
        result = f.market_service.inspect_market_trade(direction='buy', resource='minerals', lots=37)
    assert result['status'] == 'native_valid', result
    assert result['evaluated'] == f.client.checks == 1
    assert result['trade']['resource_amount'] == '3700'
    assert result['instances'][0]['parameters'] == {'resource_key': 'minerals', 'lots': 37}
    assert not {'offset', 'next_offset', 'continuation'} & result.keys()
    assert f.op.calls == 0
    offer = f.market_service._offer_action(result['instances'][0]['instance_id'])
    assert offer.target.model_dump(mode='json') == {'resource_key': 'minerals', 'lots': 37}
    # The same pre-execution witness path must accept the exact requested tuple,
    # not search the first N producer samples or reuse old validity.
    candidate = f.store.get(offer.candidate.candidate_id)
    directory = f.path/'fresh-execution-witness'
    directory.mkdir()
    with f.provider.using_operator(f.op):
        assert f.provider._current_parameter_witness(candidate, f.op, f.op.status(), directory)
    assert f.op.calls == 0


def test_witness_keeps_resource_actor_and_direction_domains(market):
    f = market
    candidate = f.market_cap.model_copy(update={'target': {'resource_key': 'minerals', 'lots': 37}})
    snapshot = intent_snapshot(candidate, f.market_recipe, f.market_snapshot, f.world)
    assert snapshot.domains['multiplier'].values == (37,)
    assert f.market_snapshot.domains['multiplier'].values == (1,)
    assert snapshot.domains['trade_data.resource'] is f.market_snapshot.domains['trade_data.resource']
    bad = candidate.model_copy(update={'context': candidate.context.model_copy(update={'build_id': '0'*40})})
    with pytest.raises(ValueError, match='contract'):
        intent_snapshot(bad, f.market_recipe, snapshot, f.world)
    bindings = tuple(b.model_copy(update={'text_value': 'not_in_current_db'}) if b.field == 'trade_data.resource'
                     else b.model_copy(update={'value': 37}) if b.field == 'multiplier' else b for b in candidate.bindings)
    with pytest.raises(ValueError, match='witness'):
        NativeCandidateService(f.store.recipe).witness_for_bindings(candidate.command_name, 0, snapshot, bindings)


def test_454_intent_uses_current_amount_proof_without_enabling_mixed_build(market):
    from dataclasses import replace

    from iag.stellaris.execution.native_world_layout import LAYOUT_452, LAYOUT_454

    f = market
    candidate = f.market_cap.model_copy(update={
        'target':{'resource_key':'minerals','lots':37},
        'context':f.market_cap.context.model_copy(update={'build_id':LAYOUT_454.build_id})})
    recipe = f.market_recipe.model_copy(update={'build':LAYOUT_454.build_id})
    graph = replace(f.graph,identity=replace(f.graph.identity,build=LAYOUT_454.build_id))
    snapshot = replace(f.market_snapshot,graph=graph,domains={name:replace(domain,snapshot=graph.identity)
        for name,domain in f.market_snapshot.domains.items()})
    f.world.layout = LAYOUT_454
    result = intent_snapshot(candidate,recipe,snapshot,f.world)
    assert result.domains['multiplier'].values == (37,)
    assert result.domains['multiplier'].snapshot.build == LAYOUT_454.build_id
    assert result.domains['trade_data.resource'] is snapshot.domains['trade_data.resource']
    f.world.market_trade_terms.assert_called_once_with('minerals',37)
    f.world.layout = LAYOUT_452
    with pytest.raises(ValueError,match='recovered contract'):
        intent_snapshot(candidate,recipe,snapshot,f.world)


@pytest.mark.parametrize('error,status,evaluated', [
    (NativeRuleRejected('Lacking energy 370'), 'rule_not_satisfied', 1),
    (ValueError('definition source missing'), 'resolver_gap', 0),
])
def test_rejection_and_missing_evidence_are_distinct(market, error, status, evaluated):
    f = market
    with f.provider.using_operator(f.op), patch.object(f.provider, 'prepare', side_effect=error):
        result = f.market_service.inspect_market_trade(direction='buy', resource='minerals', lots=1)
    assert result['status'] == status and result['evaluated'] == evaluated
    assert str(error) == result['reason'] and result['instances'] == []
    assert not list(f.market_service.offers.glob('*.json'))


def test_direction_authority_checked_before_native_read(market):
    with pytest.raises(ValueError, match='authority'):
        market.market_service.inspect_market_trade(direction='sell', resource='minerals', lots=1)
    market.world.market_trade_terms.assert_not_called()


def adapter_fixture():
    service = Mock(campaign_id='play', authority=SimpleNamespace(actor_country_id=0, application_id='economy_governance'))
    service.capabilities.return_value = [{'action_type': 'market_buy_resource', 'description': 'Immediate buy'}]
    adapter = NativeHarnessAdapter({('play', '0', 'economy_governance'): service}, application_id='economy_governance', domain='economy')
    return service, adapter


def test_model_surface_and_directory_no_market_paging_and_role_isolation():
    service, adapter = adapter_fixture()
    assert native_instance_schema(service.capabilities()) is None
    schema = market_schema(service.capabilities())['function']['parameters']
    assert set(schema['properties']) == {'direction', 'resource', 'lots'}
    assert schema['properties']['direction']['enum'] == ['buy']
    registry = LazyToolRegistry(adapter)
    session = ModelToolSession(registry, session_id='play', country_id='0', role=AgentRole.ECONOMY)
    catalog = session.capability_directory()
    assert catalog['actions'][0]['instance_queries'] == ['inspect_market_trade']
    for role in (AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME):
        assert registry.search(session_id='play', country_id='0', role=role, query='market') == []
    toolbox = NativeApplicationToolbox(Mock(tool_names=(), schemas=Mock(return_value=[])), service, allow_execute=False)
    for invoke in (lambda: adapter.invoke(session_id='play', country_id='0', name='inspect_native_instances', arguments={'action_type': 'market_buy_resource'}),
                   lambda: toolbox.dispatch('inspect_native_instances', {'action_type': 'market_buy_resource'})):
        with pytest.raises(ValueError, match='inspect_market_trade'):
            invoke()
    service.available_instances.assert_not_called()


def test_semantic_plan_compilation_is_exact_not_paged():
    service, adapter = adapter_fixture()
    service.broker.registry = builtin_action_registry()
    target = MarketTradeTarget(resource_key='minerals', lots=37)
    service.inspect_market_trade.return_value = {'status': 'native_valid', 'instances': [{'instance_id': 'a'*32}]}
    service._offer_action.return_value = SimpleNamespace(action_type='market_buy_resource', target=target)
    action = Mock(action_type='market_buy_resource', arguments=target.model_dump(mode='json'), target_id=None)
    adapter.prepare_action('play', '0', action)
    service.inspect_market_trade.assert_called_once_with(direction='buy', resource='minerals', lots=37)
    action.model_copy.assert_called_once_with(update={'arguments': {'instance_id': 'a'*32}})
    service.available_instances.assert_not_called()
    service.execute_instance.assert_not_called()


def test_final_wire_and_department_handoff_preserve_market_terms_and_scoped_handle(market):
    f = market
    with f.provider.using_operator(f.op):
        result = f.market_service.inspect_market_trade(direction='buy', resource='minerals', lots=37)
    service, adapter = adapter_fixture()
    service.inspect_market_trade.return_value = result
    session = ModelToolSession(LazyToolRegistry(adapter), session_id='play', country_id='0', role=AgentRole.ECONOMY)
    response = session.handle('inspect_market_trade', {'direction': 'buy', 'resource': 'minerals', 'lots': 37})
    assert 'page_scope' not in response
    assert session.evidence()[0]['result']['trade'] == result['trade']
    scope = {'session_id': 'play', 'country_id': '0', 'role': 'economy', 'snapshot_id': 'date42'}
    view = SemanticPresentation(scope=scope, actions={'market_buy_resource'})
    wire = view.project(response)
    alias = wire['result']['instances'][0]['instance_id']
    assert re.fullmatch(r'I\d+\.\d+', alias)
    assert wire['result']['instances'][0]['native_legal'] is True
    assert view.restore_handles(alias) == result['instances'][0]['instance_id']
    assert wire['result']['trade']['resource_amount'] == '3700'
    assert not re.search(r'[0-9a-f]{32,}', json.dumps(wire))
    assert not any(word in json.dumps(wire) for word in ('next_offset', 'continuation', 'page_scope'))
    restored = SemanticPresentation.from_export(view.export(), scope=scope, actions={'market_buy_resource'})
    assert restored.restore_handles(alias) == result['instances'][0]['instance_id']
    for key in ('session_id', 'country_id', 'snapshot_id', 'role'):
        foreign = {**scope, key: 'different'}
        with pytest.raises(ValueError, match='scope'):
            SemanticPresentation.from_export(view.export(), scope=foreign, actions={'market_buy_resource'})


def test_stale_frame_does_not_issue_market_offer(market):
    f = market
    original = f.provider.prepare
    def changed(**kwargs):
        result = original(**kwargs)
        current = f.op.status()
        f.op.status = lambda: {**current, 'game_date': 43}
        return result
    with (f.provider.using_operator(f.op), patch.object(f.provider, 'prepare', side_effect=changed),
          pytest.raises(ValueError, match='state boundary')):
        f.market_service.inspect_market_trade(direction='buy', resource='minerals', lots=1)
    assert not list(f.market_service.offers.glob('*.json'))


def test_sell_integer_witness_does_not_change_direction_or_resource(market):
    f = market
    bindings = tuple(b.model_copy(update={'value': 1}) if b.field == 'trade_data.trade_type' else b
                     for b in f.market_cap.bindings)
    sell = generated_capability(f.store.context, 'market_sell_resource_command', 'CMarketSellResourceCommand',
                                bindings, 'trade_data.country')
    sell = sell.model_copy(update={'target': {'resource_key': 'minerals', 'lots': 37}})
    recipe = f.market_recipe.model_copy(update={'command': sell.command_name})
    snapshot = intent_snapshot(sell, recipe, f.market_snapshot, f.world)
    f.store.put_recipe(recipe)
    bindings = tuple(b.model_copy(update={'value': 37}) if b.field == 'multiplier' else b for b in sell.bindings)
    witness = NativeCandidateService(f.store.recipe).witness_for_bindings(sell.command_name, 0, snapshot, bindings)
    assert witness.values['trade_data.trade_type'] == 1
    assert witness.values['multiplier'] == 37
    assert witness.values['trade_data.resource'] == 'minerals'
