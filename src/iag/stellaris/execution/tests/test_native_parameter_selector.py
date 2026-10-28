import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot,
    CommandRecipe,
    NativeCandidateService,
    RecipeEvidence,
    RecipeField,
    RecipeSelector,
    candidate_domain_fingerprint,
    verify_candidate_witness,
)
from iag.stellaris.execution.native_object_state import NativeParameterSelectorProfile
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient,
    NativeRuntimeError,
)
from iag.stellaris.execution.tests.test_native_candidates import recipe_for_graph
from iag.stellaris.execution.tests.test_native_object_modes import modern
from iag.stellaris.execution.tests.test_native_relation_graph import (
    batch,
    collection,
    field,
    graph,
    unsigned,
)


def selector_batch():
    response, payload, original = modern()
    args = {k: v for k, v in original.items() if k not in {'native_type', 'reference', 'max_bytes'}}
    profile = NativeParameterSelectorProfile(receiver_type='CFleet', accessor='nearest_shipyard_queue_ref',
        result_type='CConstructionQueue', function_rva=44059440, research_only=True)
    args['catalog'] = args['catalog'].model_copy(update={
        'probe_revision': 45, 'native_parameter_selectors': (profile,)})
    args['objects'] = (('CFleet', payload['reference']),)
    args['selectors_by_object'] = {args['objects'][0]: ('nearest_shipyard_queue_ref',)}
    selection = {'accessor': profile.accessor, 'value': 0xfe000007, 'value_type': 'CConstructionQueue_ref',
                     'function_rva': profile.function_rva, 'research_only': True, 'elapsed_ns': 1}
    payload.update(max_bytes=4096, effective_max_bytes=4096, parameter_selectors=[selection])
    body = {'schema': 'ogas.native_objects.v3', 'submitted': False, 'objects': [payload], 'requested_count': 1,
        'unresolved_count': 0,
        'completed_count': 1, 'next_index': None, 'stop_reason': 'complete', 'response_budget': 2097152,
        'time_budget_us': 8000, 'elapsed_ns': 9000000, 'world_identity': 7, 'instance_id': 6, 'game_date': 8,
        'tick': 12, 'actor_country_id': 9, 'sdk_fingerprint': 'a'*64}
    return response, body, args


def invoke(body, args, response):
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request', return_value=response.model_copy(update={
            'action': 'inspect_native_objects', 'target_echo': json.dumps(body)})) as call:
        return client.inspect_native_objects(**args), call.call_args.kwargs


def test_explicit_same_idle_selector_uses_compiled_profile_and_full_reference():
    response, body, args = selector_batch()
    result, sent = invoke(body, args, response)
    assert result.objects[0].parameter_selectors[0].value == 0xfe000007
    assert sent['target_fields'][6] == (
        'v3;CFleet!nearest_shipyard_queue_ref:' + str(args['objects'][0][1]))
    assert not result.submitted


def test_qualified_batch_is_available_to_read_only_without_loosening_standalone_gate():
    response, body, args = selector_batch()
    profile = args['catalog'].native_parameter_selectors[0].model_copy(update={'research_only': False})
    args['catalog'] = args['catalog'].model_copy(update={'native_parameter_selectors': (profile,)})
    args['authorization'] = 'read_only'
    body['objects'][0].update(authorization='read_only')
    body['objects'][0]['parameter_selectors'][0]['research_only'] = False
    result, sent = invoke(body, args, response)
    assert not result.objects[0].parameter_selectors[0].research_only
    assert 'v3;CFleet!nearest_shipyard_queue_ref' in sent['target_fields'][6]
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request') as call, pytest.raises(NativeRuntimeError):
        client.inspect_native_object(request_id='standalone', country_id=9, catalog=args['catalog'],
            expected_world=7, expected_date=8, token='a'*64, native_type='CFleet',
            reference=args['objects'][0][1], operation='accessor', accessor='nearest_shipyard_queue_ref',
            max_bytes=0, frozen=True, authorization='read_only')
    call.assert_not_called()


@pytest.mark.parametrize('change', [
    {'old_codec': True}, {'authorization': 'read_only'}, {'frozen': False},
    {'selectors_by_object': {('CFleet', 123): ('nearest_shipyard_queue_ref',)}},
    {'selectors_by_object': 'not_a_map'},
    {'names': ()}, {'names': ('unknown',)},
    {'names': ('nearest_shipyard_queue_ref', 'nearest_shipyard_queue_ref')},
])
def test_unqualified_or_unrequested_selector_rejected_before_native(change):
    _, _, args = selector_batch()
    change = dict(change)
    if change.pop('old_codec', False):
        change['catalog'] = args['catalog'].model_copy(update={'probe_revision': 44})
    if 'names' in change:
        change['selectors_by_object'] = {args['objects'][0]: change.pop('names')}
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request') as call, pytest.raises(NativeRuntimeError):
        client.inspect_native_objects(**(args | change))
    call.assert_not_called()


@pytest.mark.parametrize('change', [
    {'function_rva': 1}, {'value_type': 'CCountry_ref'}, {'research_only': False},
    {'accessor': 'other'}, {'elapsed_ns': 1 << 40}, {'value': 1 << 32}, {'value': True},
])
def test_selector_response_must_match_compiled_profile_and_enclosing_snapshot(change):
    response, body, args = selector_batch()
    body['objects'][0]['parameter_selectors'][0].update(change)
    with pytest.raises(NativeRuntimeError):
        invoke(body, args, response)


def test_ordinary_batch_cannot_silently_gain_selector_work():
    response, body, args = selector_batch()
    args.pop('selectors_by_object')
    with pytest.raises(NativeRuntimeError, match='explicit request'):
        invoke(body, args, response)


def selected_graph(*, second=0xee00000a, research=False, missing=False):
    def result(value):
        return {'parameter_selectors': [{'accessor': 'fixture_target', 'value': value,
            'value_type': 'CDistrict_ref', 'function_rva': 12345, 'research_only': research, 'elapsed_ns': 1}],
            'authorization': 'research' if research else 'read_only'}
    return graph(batch([
        ('CCountry', 0, collection(100, [0xaa000007, 0xbb000008]),
            {'authorization': 'research' if research else 'read_only'}),
        ('CColony', 0xaa000007, collection(101, []) + field(102, unsigned(0)), result(0xee000009)),
        ('CColony', 0xbb000008, collection(101, []) + field(102, unsigned(0)),
            {} if missing else result(second)),
    ]))


def selected_recipe(g):
    original = recipe_for_graph(g)
    evidence = RecipeEvidence(source='producer_attestation', references=('fixture:producer#123',))
    selected = RecipeField(name='district', native_type='CDistrict', storage_kind='ref',
        role='selected_by', source='native_selector', selector=RecipeSelector(anchor='colony',
        receiver_type='CColony', accessor='fixture_target', function_rva=12345, evidence=(evidence,)))
    return CommandRecipe(**(original.model_dump() | {'fields': (*original.fields[:2], selected)}))


def test_selector_is_a_dependent_parameter_not_a_fake_writer_or_ownership_edge():
    g = selected_graph()
    recipe = selected_recipe(g)
    snapshot = CandidateSnapshot(g)
    service = NativeCandidateService(lambda _: recipe)
    first = service.candidates(recipe.command, 0, snapshot, budget=1)
    last = service.candidates(recipe.command, 0, snapshot, budget=1, cursor=first.next_cursor)
    assert last.exhausted and len(first.candidates + last.candidates) == 2
    for candidate in first.candidates + last.candidates:
        assert verify_candidate_witness(candidate, recipe, snapshot)
        assert candidate.witnesses['district'].source == 'native_parameter_selector'
        assert candidate.witnesses['district'].paths == ()
        assert not g.path(candidate.values['colony'], candidate.values['district'])
        assert candidate.provenance['district'] == recipe.fields[2].selector.evidence
    a, b = first.candidates[0], last.candidates[0]
    forged = replace(a, values=dict(a.values, district=b.values['district']))
    assert not verify_candidate_witness(forged, recipe, snapshot)
    assert not verify_candidate_witness(a, recipe,
        CandidateSnapshot(replace(g, identity=replace(g.identity, tick=g.identity.tick + 1))))
    assert CommandRecipe.model_validate_json(recipe.model_dump_json()).sha256 == recipe.sha256


def test_null_is_complete_absence_but_missing_or_research_selector_is_a_gap():
    for g in (selected_graph(missing=True), selected_graph(research=True)):
        recipe = selected_recipe(g)
        page = NativeCandidateService(lambda _, recipe=recipe: recipe).candidates(recipe.command, 0, CandidateSnapshot(g))
        assert not page.exhausted or page.gaps
        assert 'domain_incomplete:native_selector:district' in page.gaps
        assert candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(g)) is None
    g = selected_graph(second=0xffffffff)
    recipe = selected_recipe(g)
    page = NativeCandidateService(lambda _: recipe).candidates(recipe.command, 0, CandidateSnapshot(g))
    assert page.exhausted and not page.gaps and len(page.candidates) == 1
    assert candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(g))


def test_selector_change_invalidates_search_but_timing_alone_does_not():
    g = selected_graph()
    recipe = selected_recipe(g)
    fingerprint = candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(g))
    assert fingerprint != candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(selected_graph(second=0xee00000b)))
    selections = {node: tuple(s.model_copy(update={'elapsed_ns': 2}) for s in values)
                  for node, values in g.parameter_selectors.items()}
    timed = replace(g, parameter_selectors=selections)
    assert fingerprint == candidate_domain_fingerprint(recipe, 0, CandidateSnapshot(timed))
    assert g.neighbors(NativeNode('CColony', 0xaa000007), (101,)).references == ()


@pytest.mark.parametrize('change', [
    {'anchor': 'district'}, {'anchor': 'unknown'}, {'receiver_type': 'CFleet'},
    {'evidence': (RecipeEvidence(source='positive_examples', references=('fixture:example',)),)},
])
def test_recipe_selector_needs_exact_dependent_receiver_and_producer_evidence(change):
    recipe = selected_recipe(selected_graph())
    payload = recipe.model_dump()
    payload['fields'][2]['selector'].update(change)
    with pytest.raises(ValueError):
        CommandRecipe.model_validate(payload)


@pytest.mark.parametrize('qualified', [True, False])
def test_day_snapshot_requests_only_qualified_selectors_with_recovered_receiver_paths(tmp_path, monkeypatch, qualified):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from iag.stellaris.execution import native_relation_graph
    from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema

    g = selected_graph()
    recipe = selected_recipe(g)
    profile = NativeParameterSelectorProfile(receiver_type='CColony', accessor='fixture_target',
        result_type='CDistrict', function_rva=12345, research_only=not qualified)
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.store = Mock()
    provider.store.relation_schema.return_value = RelationSchema.from_evidence(schema())
    provider.context = {}
    provider.sdk = {'build_id': g.identity.build, 'commands': []}
    provider.client = Mock()
    provider._read_grant = Mock(return_value='fixture-token')
    provider.output = tmp_path
    operator = SimpleNamespace(catalog=SimpleNamespace(probe_revision=45,
        native_object_query_types=('CCountry', 'CColony'), native_parameter_selectors=(profile,)))
    frame = {'world_identity': g.identity.world, 'instance_id': g.identity.instance, 'game_date': g.identity.date,
                 'post_invocations': 0, 'paused': True, 'pause_owned': True}
    capture = Mock(return_value=SimpleNamespace(graph=g, status='snapshot_captured', requests=('read',),
                                               unresolved_nodes=()))
    monkeypatch.setattr(native_relation_graph, 'capture_native_relation_graph', capture)
    provider.day_candidate_snapshot(0, operator, frame, (recipe,))
    kwargs = capture.call_args.kwargs
    if qualified:
        assert kwargs['parameter_selectors'] == {'CColony': ('fixture_target',)}
        assert kwargs['paths_by_type']['CColony'] == ((101,),)
    else:
        assert 'parameter_selectors' not in kwargs


def test_graph_capture_rereads_selector_with_entire_closure_without_merging_frames():
    from types import SimpleNamespace

    from iag.stellaris.execution.native_object_state import NativeMemberDecoder
    from iag.stellaris.execution.native_relation_graph import (
        RelationSchema,
        capture_native_relation_graph,
    )
    from iag.stellaris.execution.tests.test_native_relation_graph import SDK, schema

    g = selected_graph()
    calls = []

    class Client:
        def inspect_native_objects(self, **kwargs):
            calls.append(kwargs)
            values = []
            for kind, ref in kwargs['objects']:
                if kind == 'CCountry':
                    values.append((kind, ref, collection(100, [0xaa000007]), {}))
                else:
                    selected = g.parameter_selectors[NativeNode(kind, ref)][0].model_dump(mode='json')
                    values.append((kind, ref, collection(101, []), {'parameter_selectors': [selected]}))
            return batch(values, tick=12+len(calls))

    catalog = SimpleNamespace(build_id=g.identity.build, sdk_fingerprint=g.identity.sdk, probe_revision=45,
        native_object_query_types=('CCountry', 'CColony'), native_object_query_max_bytes=524288)
    result = capture_native_relation_graph(Client(), catalog, RelationSchema.from_evidence(schema()),
        NativeMemberDecoder.from_sdk(SDK), actor=0, world=9, date=11, token='a'*64,
        request_id=lambda: 'query-'+str(len(calls)),
        paths_by_type={'CCountry': ((100,),), 'CColony': ((101,),)},
        parameter_selectors={'CColony': ('fixture_target',)})
    assert len(calls) == 2 and result.graph.identity.tick == 14
    assert calls[0]['selectors_by_object'] == {}
    assert calls[1]['selectors_by_object'] == {('CColony', 0xaa000007): ('fixture_target',)}
    assert result.graph.parameter_selectors[NativeNode('CColony', 0xaa000007)][0].value == 0xee000009
    assert result.graph.collections(result.graph.actor)[(100,)].references == (0xaa000007,)


def test_new_observation_preserves_static_selector_without_historical_object_ids(tmp_path):
    from iag.stellaris.execution.native_candidates import (
        RelationExample,
        project_relation_example,
    )
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    from iag.stellaris.execution.tests.test_recipe_inference import (
        command,
        observation_store,
    )

    g = selected_graph()
    recipe = selected_recipe(g)
    recovered = RelationSchema.from_evidence(schema())
    store = observation_store(tmp_path, g)
    store.put_recipe(recipe)
    page = NativeCandidateService(store.recipe).candidates(recipe.command, 0, CandidateSnapshot(g))
    candidate = page.candidates[0]
    example = RelationExample(command=recipe.command, graph=g, observation_snapshot=g.identity,
        values=dict(candidate.values), evidence_reference='fixture:selector-valid', evidence_sha256='b'*64,
        source='native_true')
    observation = project_relation_example(command(), recovered, example, actor_field='country')
    updated = store.record_recipe_observation(observation, command(), recovered)
    assert not updated.unresolved and updated.version == 2
    assert next(f.selector for f in updated.fields if f.name == 'district') == recipe.fields[2].selector
    assert store.recipe(recipe.command, version=1) == recipe
    encoded = updated.model_dump_json()
    for node in candidate.values.values():
        if node.reference:
            assert str(node.reference) not in encoded
    assert len(NativeCandidateService(store.recipe).candidates(recipe.command, 0, CandidateSnapshot(g)).candidates) == 2
