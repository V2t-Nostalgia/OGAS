from dataclasses import replace
import json
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from headless_frontier import CatalogFrontier, bindings_fingerprint, plan_constraints
from iag.stellaris.execution.native_candidates import CandidateSnapshot, NativeCandidateService
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph, recipe_for_graph
from script_candidates.constraints import World
from script_candidates.content import Content
from script_candidates.pipeline import native_bindings
from script_candidates.planner import Candidate
from test_headless_frontier import catalog, command, field, sdk


def inputs(*, second_missing=False, second_empty=False):
    document = sdk(command('fixture_command',fields=[field(),field('colony','ref',32,'CColony'),
        field('district','ref',36,'CDistrict')]))
    document['build_id'] = 'a'*40
    frontier = CatalogFrontier(document,catalog(document))
    graph = fixture_graph(second_missing=second_missing,second_empty=second_empty)
    graph = replace(graph,identity=replace(graph.identity,build=document['build_id'],sdk=frontier.fingerprint))
    recipe = recipe_for_graph(graph)
    context = dict(pid=17,country_id=0,world_identity=graph.identity.world,instance_id=graph.identity.instance,
                   game_date=graph.identity.date)
    return frontier,recipe,CandidateSnapshot(graph),context


def plan(frontier,recipe,snapshot,context,**options):
    return plan_constraints(frontier,'fixture_command',{'fixture_sha256':'e'*64},context,
        candidate_service=NativeCandidateService(lambda _:recipe),candidate_snapshot=snapshot,**options)


def test_frontier_consumes_correlated_pages_and_preserves_each_witness():
    frontier,recipe,snapshot,context = inputs()
    world, search = Mock(), {}
    first = plan(frontier,recipe,snapshot,context,world=world,candidate_limit=1,search_state=search)
    fresh = CandidateSnapshot(replace(snapshot.graph,identity=replace(snapshot.graph.identity,tick=999)))
    second = plan(frontier,recipe,fresh,context,world=world,candidate_limit=1,search_state=search)
    values = []
    for result in (first,second):
        candidate = Candidate.model_validate_json(json.dumps(result['candidates'][0]))
        bindings = native_bindings(candidate)
        proof = result['parameter_proofs']['0']
        assert proof['bindings_sha256'] == bindings_fingerprint(bindings)
        assert proof['candidate_witness']['snapshot'] == result['candidate_snapshot']
        values.append(tuple(b.value for b in bindings if b.field != 'country'))
    assert values == [(0xaa000007,0xcc000009),(0xbb000008,0xdd00000a)]
    assert first['search_truncated'] and not second['search_truncated']
    assert second['candidate_snapshot']['tick'] == 999
    world.references.assert_not_called()
    world.reference_role_candidates.assert_not_called()


def test_proven_guard_prunes_whole_tuple_without_recombining_fields():
    frontier,recipe,snapshot,context = inputs()
    guard = dict(necessity='proven_rejection_guard',left=['field','colony'],
        right=['constant',0xbb000008],bit_width=32,required_operator='==')
    knowledge = SimpleNamespace(content=Content(),inputs=lambda name:({'rules':[]},{'guards':[guard]}),
        document={'object_projections':{},'sdk_fingerprint':frontier.fingerprint,'effective_content_identity':'f'*64})
    result = plan(frontier,recipe,snapshot,context,knowledge=knowledge,world=Mock(),script_world=World())
    assert result['proven_native_pruned'] == 1
    assert len(result['candidates']) == 1 and result['source_indices'] == [1]
    proof = result['parameter_proofs']['0']['candidate_witness']
    assert proof['values']['colony']['reference'] == 0xbb000008
    assert proof['values']['district']['reference'] == 0xdd00000a
    assert result['candidates'][0]['script_result'] == 'unknown'
    knowledge.inputs = lambda name:({'rules':[]},{'guards':[dict(guard,necessity='UNKNOWN')]})
    assert len(plan(frontier,recipe,snapshot,context,knowledge=knowledge,world=Mock(),script_world=World())['candidates']) == 2


def test_partial_collection_remains_a_gap_and_wrong_snapshot_is_rejected():
    frontier,recipe,snapshot,context = inputs(second_missing=True)
    result = plan(frontier,recipe,snapshot,context)
    assert len(result['candidates']) == 1
    assert not result['domain_complete'] and any('domain_incomplete' in gap for gap in result['blockers'])
    for key in ('world_identity','instance_id','game_date'):
        with pytest.raises(ValueError,match='invocation context'):
            plan(frontier,recipe,snapshot,{**context,key:context[key]+1})
    missing = plan(frontier,None,snapshot,context)
    assert missing['domain_status'] == 'instantiation_gap:recipe_missing' and not missing['candidates']


def test_research_adapter_preserves_nonplayer_actor_and_full_reference():
    from iag.stellaris.execution.tests.test_native_candidates import research_domain
    document=sdk(command('fixture_command',fields=[field(),field('colony','ref',32,'CColony')]))
    document['build_id']='a'*40
    frontier=CatalogFrontier(document,catalog(document))
    identity=replace(fixture_graph().identity,build=document['build_id'],sdk=frontier.fingerprint)
    actor=0x100002b
    domains={kind:research_domain(identity,kind,refs).model_copy(update={'actor_country_id':actor})
        for kind,refs in (('CCountry',(0,actor)),('CColony',(0x2000321,)))}
    context=dict(pid=17,country_id=0,world_identity=identity.world,instance_id=identity.instance,game_date=identity.date)
    result=plan_constraints(frontier,'fixture_command',{'actor_country_id':actor,'fixture_sha256':'e'*64},context,
        candidate_service=NativeCandidateService(lambda _:None),research_sources=lambda:(identity,domains,{},{}))
    assert len(result['candidates'])==1
    bindings=native_bindings(Candidate.model_validate_json(json.dumps(result['candidates'][0])))
    assert {b.field:b.value for b in bindings}=={'country':actor,'colony':0x2000321}
    assert result['invocation']['country_id']==0 and result['invocation']['actor_country_id']==actor
    assert result['parameter_proofs']['0']['relationships']['status']=='relation_unknown'


def test_research_adapter_transports_scoped_member_source_and_unmasked_id():
    from iag.stellaris.execution.tests.test_native_candidates import research_domain, scoped_domain

    document=sdk(command('scoped_command',fields=[field('member','u32',36),field('scope','ref',32,'CCountry')]))
    document['build_id']='a'*40
    frontier=CatalogFrontier(document,catalog(document))
    identity=replace(fixture_graph().identity,build=document['build_id'],sdk=frontier.fingerprint)
    actor=0x0100002b
    domains={'CCountry':research_domain(identity,'CCountry',(actor,)).model_copy(update={'actor_country_id':actor})}
    scoped=scoped_domain(identity).model_copy(update={
        'command_class':document['commands'][0]['class'],'reference':actor,'actor_country_id':actor})
    context=dict(pid=17,country_id=0,world_identity=identity.world,instance_id=identity.instance,game_date=identity.date)
    result=plan_constraints(frontier,'scoped_command',{'actor_country_id':actor,'fixture_sha256':'e'*64},context,
        candidate_service=NativeCandidateService(lambda _:None),
        research_sources=lambda:(identity,domains,{}, {'member':scoped}))
    assert len(result['candidates'])==2
    recovered=[]
    for index,raw in enumerate(result['candidates']):
        candidate=Candidate.model_validate_json(json.dumps(raw))
        bindings=native_bindings(candidate)
        values={b.field:b.value for b in bindings}
        recovered.append(values['member'])
        assert values['scope']==actor
        assert next(b for b in candidate.bindings if b.field=='member').source=='current_native_scoped_lookup'
        proof=result['parameter_proofs'][str(index)]
        assert proof['bindings_sha256']==bindings_fingerprint(bindings)
        assert proof['fields']['member']['tick']==scoped.tick
        assert proof['native_revalidation_required'] and proof['relationships']['status']=='relation_unknown'
    assert recovered==[0xfe000123,60000]
    assert not result['domain_complete']
    with pytest.raises(ValueError,match='SDK Country/field'):
        plan_constraints(frontier,'scoped_command',{'actor_country_id':actor+1},context,
            candidate_service=NativeCandidateService(lambda _:None),
            research_sources=lambda:(identity,domains,{}, {'member':scoped}))
