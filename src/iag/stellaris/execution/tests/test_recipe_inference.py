from dataclasses import replace
import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, NativeCandidateService, RelationExample, infer_reference_recipe, recipe_inference_paths,
    infer_observed_recipe, project_relation_example, RecipeObservation,
)
from iag.stellaris.execution.native_relation_graph import NativeNode, RelationSchema
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph, recipe_for_graph
from iag.stellaris.execution.tests.test_native_relation_graph import schema


def command():
    return dict(token_name='fixture_command',fields=[
        dict(name='district',kind='ref',ref='CDistrict'),
        dict(name='country',kind='ref',ref='CCountry'),
        dict(name='colony',kind='ref',ref='CColony')])


def example(g, colony=0xaa000007, district=0xcc000009, suffix='1', **changes):
    return RelationExample(command='fixture_command',graph=g,observation_snapshot=g.identity,
        values=dict(country=g.actor,colony=NativeNode('CColony',colony),district=NativeNode('CDistrict',district)),
        evidence_reference='capture/'+suffix,evidence_sha256=suffix*64,source='native_true',**changes)


def test_infers_relations_across_all_examples_not_offsets_order_or_object_identity():
    g = fixture_graph()
    other = replace(g,identity=replace(g.identity,world=99,instance=88,tick=100))
    observations = [example(g),example(other,0xbb000008,0xdd00000a,'2')]
    recipe = infer_reference_recipe(command(),RelationSchema.from_evidence(schema()),observations,actor_field='country')
    assert not recipe.unresolved
    fields = {f.name:f for f in recipe.fields}
    assert fields['colony'].constraints[0].anchor == '$actor'
    assert fields['district'].constraints[0].anchor == 'colony'
    assert fields['district'].constraints[0].hops[0].token_path == (101,)
    assert fields['district'].role == 'member_of'
    assert fields['district'].constraints[0].evidence[0].support == 2
    body = recipe.model_dump_json()
    for historical_value in (0xaa000007,0xbb000008,0xcc000009,0xdd00000a):
        assert str(historical_value) not in body
    page = NativeCandidateService(lambda _:recipe).candidates('fixture_command',0,CandidateSnapshot(g))
    assert len(page.candidates) == 2
    assert {(c.values['colony'].reference,c.values['district'].reference) for c in page.candidates} == {
        (0xaa000007,0xcc000009),(0xbb000008,0xdd00000a)}


def test_counterexample_cannot_be_ignored_or_invent_mutual_independence():
    g = fixture_graph()
    recipe = infer_reference_recipe(command(),RelationSchema.from_evidence(schema()),
        [example(g),example(g,0xaa000007,0xdd00000a,'2')],actor_field='country')
    assert recipe.unresolved and not recipe.fields
    assert 'positive_examples_do_not_prove_field_independence' in recipe.unresolved


def test_static_constraint_takes_priority_but_contradiction_stays_unresolved():
    g = fixture_graph()
    existing = recipe_for_graph(g)
    relations = {f.name:(f.role,f.constraints) for f in existing.fields if f.source=='relation'}
    result = infer_reference_recipe(command(),RelationSchema.from_evidence(schema()),
        [example(g,0xaa000007,0xdd00000a)],actor_field='country',recovered_relations=relations)
    assert 'positive_example_does_not_witness_constraint:district' in result.unresolved


def test_inference_does_not_grant_validity_or_require_player_country():
    g = fixture_graph()
    c = command()
    # An object-derived actor remains an invocation input; no country field is added.
    c['fields'] = [f for f in c['fields'] if f['name'] != 'country']
    sample = example(g)
    sample = replace(sample,values={k:v for k,v in sample.values.items() if k!='country'})
    result = infer_reference_recipe(c,RelationSchema.from_evidence(schema()),[sample],actor_field=None)
    assert not result.unresolved
    assert {f.name for f in result.fields} == {'colony','district'}
    assert not hasattr(result,'native_is_valid')


def test_incomplete_paths_no_examples_and_search_budget_never_mean_gameplay_empty():
    g = fixture_graph(second_missing=True)
    sc = RelationSchema.from_evidence(schema())
    for observations,options in (([],{}),([example(g,0xbb000008,0xdd00000a)],{}),([example(g)],{'max_visits':1})):
        result = infer_reference_recipe(command(),sc,observations,actor_field='country',**options)
        assert result.unresolved
        page = NativeCandidateService(lambda _:result).candidates('fixture_command',0,CandidateSnapshot(g))
        assert page.status=='instantiation_gap:recipe_unresolved'


def test_wrong_snapshot_sdk_actor_or_ref_type_is_rejected():
    g = fixture_graph()
    sample = example(g)
    with pytest.raises(ValueError,match='exact snapshot'):
        replace(sample,observation_snapshot=replace(g.identity,tick=1))
    for bad in (replace(sample,command='another_command'),
                replace(sample,values=dict(sample.values,colony=0xaa000007)),
                replace(sample,values=dict(sample.values,country=NativeNode('CCountry',1)))):
        with pytest.raises(ValueError):
            infer_reference_recipe(command(),RelationSchema.from_evidence(schema()),[bad],actor_field='country')
    with pytest.raises(ValueError):
        infer_reference_recipe(command(),replace(RelationSchema.from_evidence(schema()),sdk='f'*64),[sample],actor_field='country')


def test_inference_path_selection_covers_parameter_ancestors_not_unrelated_world_branches():
    recovered=RelationSchema.from_evidence(schema())
    assert recipe_inference_paths(recovered,{'CColony','CDistrict'}) == {
        'CCountry':((100,),),'CColony':((101,),)}
    assert recipe_inference_paths(recovered,{'CDistrict'},max_depth=1) == {'CCountry':((100,),)}


def test_inference_prioritizes_local_paths_and_keeps_equal_length_alternatives():
    recovered=RelationSchema.from_evidence(schema())
    kind=type(recovered.definitions[0])
    recovered=replace(recovered,definitions=(*recovered.definitions,
        kind('CCountry',(105,),'CColony','list',(2005,)),
        kind('CCountry',(106,),'CGalacticObject','list',(2006,)),
        kind('CGalacticObject',(107,),'CColony','list',(2007,))))
    assert recipe_inference_paths(recovered,{'CColony','CDistrict'})=={
        'CCountry':((100,),(105,)),'CColony':((101,),)}
    # The omitted galactic route was not contradicted or retired.
    assert any(d.owner_class=='CGalacticObject' for d in recovered.definitions)


def test_recovered_positive_paths_retain_new_positive_evidence_support():
    g=fixture_graph()
    recovered=RelationSchema.from_evidence(schema())
    first=infer_reference_recipe(command(),recovered,[example(g)],actor_field='country')
    known={f.name:(f.role,f.constraints) for f in first.fields if f.source=='relation'}
    second=infer_reference_recipe(command(),recovered,[example(g,0xbb000008,0xdd00000a,'2')],
        actor_field='country',version=2,recovered_relations=known)
    assert not second.unresolved
    sources=next(f for f in second.fields if f.name=='district').constraints[0].evidence
    assert sum(e.support for e in sources)==2
    assert {reference.split('#')[0] for item in sources for reference in item.references} == {'capture/1','capture/2'}


def test_provider_persists_inferred_recipe_without_native_submission(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
    from iag.stellaris.execution.native_runtime import NativeProbeBinding
    from iag.stellaris.execution import native_relation_graph
    g=fixture_graph()
    recovered=RelationSchema.from_evidence(schema())
    context=dict(pid=7,start_ticks='8',world_identity=9,instance_id=10,country_id=0,
                 sdk_fingerprint=g.identity.sdk)
    capture_file=tmp_path/'capture.jsonl'
    capture_file.write_text('initial capture\n')
    context['command_log']=str(capture_file)
    store=Mock()
    store.context=object()
    store.relation_schema.return_value=recovered
    store.recipe.return_value=None
    store.record_recipe_observation.side_effect=lambda observation,command,schema:infer_observed_recipe(
        command,schema,[observation],actor_field=observation.actor_field)
    provider=PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.store=store
    provider.context=context
    provider.sdk={'build_id':g.identity.build,'commands':[command()]}
    provider.output=tmp_path
    provider._native_read_grants={}
    provider.client=Mock()
    provider.client.bind_native_read.return_value={'read_only':True}
    frame=dict(world_identity=9,instance_id=10,game_date=11,paused=True,pause_owned=True,post_invocations=0)
    operator=SimpleNamespace(catalog=SimpleNamespace(build_id=g.identity.build,sdk_fingerprint=g.identity.sdk,
        instance_id=10),status=lambda:frame)
    values=example(g).values
    bindings=tuple(NativeProbeBinding(field=name,storage_kind='ref',reference_type=node.native_type,value=node.reference)
                   for name,node in values.items())
    candidate=SimpleNamespace(context=store.context,command_name='fixture_command',actor_country_id=0,
        construction_source='layout_population',
        actor_field='country',bindings=bindings,candidate_id='c'*64)
    validation=SimpleNamespace(native_is_valid=True,world_identity=9,instance_id=10,
        sdk_fingerprint=g.identity.sdk,command_name='fixture_command',country_id=0,bindings=bindings,
        fixture_paused=True,game_date_before=11,game_date_after=11,model_dump=lambda **kw:{'native_is_valid':True})
    capture=Mock(return_value=SimpleNamespace(graph=g,requests=('graph-1',),status='snapshot_captured'))
    monkeypatch.setattr(native_relation_graph,'capture_native_relation_graph',capture)
    cache={}
    result=provider.learn_candidate_recipe(candidate,validation,operator,'validation/positive.json',cache=cache)
    assert result['status']=='recipe_recovered'
    observation=store.record_recipe_observation.call_args.args[0]
    stored=infer_observed_recipe(command(),recovered,[observation],actor_field='country')
    assert not stored.unresolved and stored.version==1
    assert not provider.client.validate_constraint_candidate.called
    assert not provider.client.submit_recovered_command.called
    assert list(tmp_path.glob('recipe-observation-*/observation.json'))
    provider.learn_candidate_recipe(candidate,validation,operator,'validation/positive-2.json',cache=cache)
    assert capture.call_count==1 and store.record_recipe_observation.call_count==2
    assert len(list(tmp_path.glob('recipe-observation-*/graph-reused.json')))==1
    # A day graph is reused without status, grant or closure RPCs. The final
    # read-phase frame comparison belongs to the Watch controller.
    day_snapshot = CandidateSnapshot(g,frozen_frame=provider._frozen_frame(frame),
        capture_revision=provider._capture_revision(),evidence_reference='day/graph.json')
    saved_status = operator.status
    operator.status = Mock(side_effect=AssertionError('Day observation must not issue another status RPC'))
    provider.learn_candidate_recipe(candidate,validation,operator,'validation/shared-day.json',
        snapshot=day_snapshot,frame=frame)
    assert capture.call_count==1 and store.record_recipe_observation.call_count==3
    operator.status = saved_status
    with pytest.raises(ValueError,match='stale snapshot'):
        provider.learn_candidate_recipe(candidate,validation,operator,'validation/stale-day.json',
            snapshot=day_snapshot,frame=dict(frame,post_invocations=1))
    frame['post_invocations']=1
    provider.learn_candidate_recipe(candidate,validation,operator,'validation/after-post.json',cache=cache)
    assert capture.call_count==2
    capture_file.write_text('a new native dispatch\n')
    provider.learn_candidate_recipe(candidate,validation,operator,'validation/after-capture.json',cache=cache)
    assert capture.call_count==3
    capture_file.unlink()
    for i in range(2):
        provider.learn_candidate_recipe(candidate,validation,operator,f'validation/no-capture-{i}.json',cache=cache)
    assert capture.call_count==5
    validation.world_identity=99
    with pytest.raises(ValueError,match='exact current positive tuple'):
        provider.learn_candidate_recipe(candidate,validation,operator,'old-world/positive.json')
    assert store.record_recipe_observation.call_count==7


def observation_store(tmp_path,g):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext, NativeCapabilityStore
    return NativeCapabilityStore(tmp_path/'ledger.sqlite',NativeCapabilityContext(
        build_id=g.identity.build,sdk_fingerprint=g.identity.sdk,process_id=7,process_start_ticks='8',
        world_identity=g.identity.world,instance_id=g.identity.instance,country_id=g.actor.reference))


def test_observation_projection_has_no_executable_values_and_roundtrips():
    g=fixture_graph()
    projection=project_relation_example(command(),RelationSchema.from_evidence(schema()),example(g),actor_field='country')
    encoded=projection.model_dump_json()
    for ref in (0xaa000007,0xbb000008,0xcc000009,0xdd00000a):
        assert str(ref) not in encoded
    assert RecipeObservation.model_validate_json(encoded)==projection
    assert not hasattr(projection,'bindings') and not hasattr(projection,'native_is_valid')
    assert projection.values_sha256 and projection.snapshot==g.identity


def test_unresolved_version_never_forgets_earlier_counterexamples(tmp_path):
    g=fixture_graph()
    recovered=RelationSchema.from_evidence(schema())
    store=observation_store(tmp_path,g)
    samples=(example(g),example(g,0xaa000007,0xdd00000a,'2'),example(g,0xbb000008,0xdd00000a,'3'))
    results=[]
    for sample in samples:
        projection=project_relation_example(command(),recovered,sample,actor_field='country')
        results.append(store.record_recipe_observation(projection,command(),recovered))
    assert not results[0].unresolved
    assert results[1].unresolved and results[2].unresolved
    assert [row.version for row in results]==[1,2,3]
    assert len(store.recipe_observations('fixture_command',recovered.sha256))==3
    assert store.recipe('fixture_command',version=1)==results[0]
    assert store.record_recipe_observation(projection,command(),recovered)==results[-1]
    assert store.recipe('fixture_command').version==3


def test_alternative_positive_path_survives_new_example_without_manual_recipe(tmp_path):
    from iag.stellaris.execution.tests.test_native_relation_graph import batch,collection,graph,field,unsigned
    evidence=schema(('CColony',[103],'CDistrict','list'))
    recovered=RelationSchema.from_evidence(evidence)
    def current(first):
        return graph(batch([
            ('CCountry',0,collection(100,[0xaa000007]),{}),
            ('CColony',0xaa000007,collection(101,[0xcc000009] if first else [])+
                collection(103,[0xcc000009])+field(102,unsigned(0)),{}),
        ],world_identity=9 if first else 99),evidence=evidence)
    g=current(True)
    store=observation_store(tmp_path,g)
    first=store.record_recipe_observation(project_relation_example(command(),recovered,example(g),
        actor_field='country'),command(),recovered)
    assert next(f for f in first.fields if f.name=='district').constraints[0].hops[0].token_path==(101,)
    second=store.record_recipe_observation(project_relation_example(command(),recovered,example(current(False),suffix='2'),
        actor_field='country'),command(),recovered)
    assert not second.unresolved
    rule=next(f for f in second.fields if f.name=='district').constraints[0]
    assert rule.hops[0].token_path==(103,) and rule.evidence[0].support==2
    assert store.recipe('fixture_command',version=1)==first


def test_atomic_observation_update_with_independent_store_connections(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    g=fixture_graph()
    recovered=RelationSchema.from_evidence(schema())
    stores=[observation_store(tmp_path,g) for _ in range(2)]
    projected=[project_relation_example(command(),recovered,sample,actor_field='country')
        for sample in (example(g),example(g,0xbb000008,0xdd00000a,'2'))]
    with ThreadPoolExecutor(max_workers=2) as pool:
        tasks=[pool.submit(store.record_recipe_observation,observation,command(),recovered)
               for store,observation in zip(stores,projected)]
        results=[task.result() for task in tasks]
    assert {r.version for r in results}=={1,2}
    latest=stores[0].recipe('fixture_command')
    assert all(c.evidence[0].support==2 for f in latest.fields for c in f.constraints)
    assert len(stores[0].recipe_observations('fixture_command',recovered.sha256))==2


def test_observation_identity_and_pattern_tampering_roll_back(tmp_path):
    g=fixture_graph()
    recovered=RelationSchema.from_evidence(schema())
    store=observation_store(tmp_path,g)
    projected=project_relation_example(command(),recovered,example(g),actor_field='country')
    for changes in ({'command_fields_sha256':'f'*64},{'schema_sha256':'e'*64},
                    {'paths':projected.paths[:-1]},{'actor_field':None}):
        with pytest.raises(ValueError,match='exact command/schema'):
            store.record_recipe_observation(projected.model_copy(update=changes),command(),recovered)
    assert not store.recipe_observations('fixture_command',recovered.sha256)
    assert store.recipe('fixture_command') is None


def test_repeated_observation_still_checks_the_supplied_command_and_schema(tmp_path):
    from iag.stellaris.execution.native_candidates import project_relation_example
    g,recovered = fixture_graph(),RelationSchema.from_evidence(schema())
    store = observation_store(tmp_path,g)
    observation = project_relation_example(command(),recovered,example(g),actor_field='country')
    recipe = store.record_recipe_observation(observation,command(),recovered)
    with pytest.raises(ValueError,match='exact command/schema'):
        store.record_recipe_observation(observation,command()|{'token_name':'another_command'},recovered)
    assert store.recipe('fixture_command') == recipe
