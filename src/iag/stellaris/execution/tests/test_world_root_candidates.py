"""Global native listings are sources, not fabricated actor-owned TPdxRefs."""
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, RecipeConstraint,
    RecipeEvidence, RecipeField, RecipeHop, candidate_domain_fingerprint, verify_candidate_witness,
)
from iag.stellaris.execution.native_object_state import NativeMemberDecoder, NativeObjectBatch
from iag.stellaris.execution.native_relation_graph import (
    NativeNode, NativeRelationGraph, NativeWorldRoot, RelationGraphError, RelationSchema,
    capture_native_relation_graph,
)
from iag.stellaris.execution.tests.test_native_relation_graph import (
    SDK, FINGERPRINT, batch, collection, field, unsigned, schema, seal_schema,
)


def fixture(refs=(0x1000007,), *, targets=True, tick=12, empty_proof=False):
    report=schema()
    report['classes']['CSlaveMarketManager']={'serializer_rvas':[1003]}
    report['entries'].append(dict(owner_class='CSlaveMarketManager',token_path=[200],element_class='CColony',
        cardinality='list',call_rva=2010,call_bytes='e800000000',callee='typed_writer'))
    evidence=RelationSchema.from_evidence(seal_schema(report))
    definition=evidence.definitions[-1]
    assert definition.owner_class=='CSlaveMarketManager'
    evidence=replace(evidence,definitions=(*evidence.definitions[:-1],replace(definition,
        requires_target_resolution=True,absent_is_empty=empty_proof)))
    proof=dict(kind='game_state_persistent_member',token=0x3c39,writer_load_rva=28345897,
        consumer_rva=62909408,vtable_rva=86028528)
    rows=[('CCountry',0,collection(100,[]),{}),('CColony',1,collection(200,refs),{})]
    if targets:
        rows.extend(('CColony',ref,collection(101,[])+field(102,unsigned(99)),{}) for ref in refs)
    data=batch(rows,tick=tick).model_dump(mode='json',by_alias=True)
    data.update(schema='ogas.native_objects.v3',unresolved_count=0)
    data['objects'][1].update(native_type='CSlaveMarketManager',reference=None,
        operation='serialize_root',world_root=proof,function_rva=1003)
    return evidence,NativeObjectBatch.model_validate_json(json.dumps(data))


def make_recipe(evidence,role='listed_in'):
    return CommandRecipe(command='test_listing',build=evidence.build,sdk=evidence.sdk,
        relation_schema_sha256=evidence.sha256,version=1,fields=(
        RecipeField(name='country',native_type='CCountry',storage_kind='ref',role='actor',source='actor'),
        RecipeField(name='target',native_type='CColony',storage_kind='ref',role=role,source='relation',constraints=(
            RecipeConstraint(anchor='$world.CSlaveMarketManager',hops=(RecipeHop(owner_class='CSlaveMarketManager',
                token_path=(200,),element_class='CColony'),),evidence=(
                    RecipeEvidence(source='isvalid_static',references=('test-native-listing-rule',)),)),))))


def make_graph(evidence,data):
    return NativeRelationGraph.from_batches((data,),evidence,NativeMemberDecoder.from_sdk(SDK))


def test_listed_target_is_not_owned_and_witness_cannot_be_reused_in_another_frame():
    evidence,data=fixture()
    graph=make_graph(evidence,data)
    root=NativeWorldRoot('CSlaveMarketManager')
    assert root not in graph.objects and graph.source_hash(root)==graph.world_roots[root]
    assert graph.neighbors(root,(200,)).references==(0x1000007,)
    assert graph.neighbors(graph.actor,(100,)).references==()
    recipe=make_recipe(evidence)
    snapshot=CandidateSnapshot(graph,{})
    service=NativeCandidateService(lambda _:recipe)
    page=service.candidates(recipe.command,0,snapshot,cursor=None,budget=4)
    assert len(page.candidates)==1 and page.status=='parameter_resolvable'
    candidate=page.candidates[0]
    assert candidate.values['target']==NativeNode('CColony',0x1000007)
    assert verify_candidate_witness(candidate,recipe,snapshot)
    next_graph=replace(graph,identity=replace(graph.identity,tick=13))
    assert not verify_candidate_witness(candidate,recipe,CandidateSnapshot(next_graph,{}))
    assert not verify_candidate_witness(candidate,recipe,CandidateSnapshot(replace(graph,world_roots={}),{}))
    with pytest.raises(ValueError,match='listed_in'):
        make_recipe(evidence,role='owned')


def test_root_targets_require_current_complete_generation_resolution():
    evidence,data=fixture(targets=False)
    graph=make_graph(evidence,data)
    recipe=make_recipe(evidence)
    snapshot=CandidateSnapshot(graph,{})
    page=NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,snapshot,cursor=None,budget=4)
    assert not page.candidates and page.status=='instantiation_gap:domain_incomplete'
    assert candidate_domain_fingerprint(recipe,0,snapshot) is None


def test_empty_and_later_new_listing_are_rechecked_with_new_witnesses():
    evidence,data=fixture(refs=())
    recipe=make_recipe(evidence)
    service=NativeCandidateService(lambda _:recipe)
    old=CandidateSnapshot(make_graph(evidence,data),{})
    assert service.candidates(recipe.command,0,old,cursor=None,budget=4).status=='domain_empty'
    evidence,data=fixture(refs=(0x2000007,),tick=13)
    current=CandidateSnapshot(make_graph(evidence,data),{})
    assert candidate_domain_fingerprint(recipe,0,current)!=candidate_domain_fingerprint(recipe,0,old)
    assert service.candidates(recipe.command,0,current,cursor=None,budget=4).candidates[0].values['target'].reference==0x2000007


def test_root_capture_requeries_whole_closure_in_one_idle_and_refuses_old_runtime():
    evidence,first=fixture(targets=False,tick=1)
    _,last=fixture(tick=2)
    calls=[]
    class Client:
        def inspect_native_objects(self,**kwargs):
            calls.append(kwargs)
            return (first,last)[len(calls)-1]
    catalog=SimpleNamespace(build_id=evidence.build,sdk_fingerprint=FINGERPRINT,probe_revision=42,
        native_object_query_types=('CCountry','CColony'),native_world_root_query_types=('CSlaveMarketManager',),
        native_object_query_max_bytes=524288)
    args=dict(actor=0,world=9,date=11,token='a'*64,request_id=lambda:'query-'+str(len(calls)),
        paths_by_type={'CCountry':((100,),),'CSlaveMarketManager':((200,),),'CColony':((102,),)},fleet_roles=False)
    result=capture_native_relation_graph(Client(),catalog,evidence,NativeMemberDecoder.from_sdk(SDK),**args)
    assert result.status=='snapshot_captured' and result.graph.identity.tick==2 and len(calls)==2
    assert set(calls[-1]['objects'])=={('CCountry',0),('CColony',0x1000007),('CSlaveMarketManager',None)}
    catalog.probe_revision=41
    with pytest.raises(RelationGraphError,match='unrecovered_projection_path'):
        capture_native_relation_graph(Client(),catalog,evidence,NativeMemberDecoder.from_sdk(SDK),**args)


def test_terminal_wrapper_target_is_resolved_without_a_caller_supplied_traversal():
    evidence,first=fixture(targets=False,tick=1)
    _,last=fixture(tick=2)
    calls=[]
    class Client:
        def inspect_native_objects(self,**kwargs):
            calls.append(kwargs)
            return (first,last)[len(calls)-1]
    catalog=SimpleNamespace(build_id=evidence.build,sdk_fingerprint=FINGERPRINT,probe_revision=42,
        native_object_query_types=('CCountry','CColony'),native_world_root_query_types=('CSlaveMarketManager',),
        native_object_query_max_bytes=524288)
    result=capture_native_relation_graph(Client(),catalog,evidence,NativeMemberDecoder.from_sdk(SDK),
        actor=0,world=9,date=11,token='a'*64,request_id=lambda:'leaf-'+str(len(calls)),
        paths_by_type={'CCountry':((100,),),'CSlaveMarketManager':((200,),)},fleet_roles=False)
    assert result.status=='snapshot_captured' and result.graph.identity.tick==2 and len(calls)==2
    assert set(calls[-1]['objects'])=={('CCountry',0),('CColony',0x1000007),('CSlaveMarketManager',None)}
    assert calls[-1]['paths_by_type']['CColony']==((101,),)
    assert result.graph.neighbors(NativeWorldRoot('CSlaveMarketManager'),(200,)).complete
    # The resolved leaf's Country99 member is not traversed into an unrelated country.
    assert ('CCountry',99) not in calls[-1]['objects']
