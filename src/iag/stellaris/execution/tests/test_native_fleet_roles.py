from dataclasses import replace
import json
from types import MappingProxyType

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, RecipeEvidence, RecipeField,
    NativeValueDomain, RecipeConstraint, RecipeHop, derive_witness_actor, fleet_role_recipe, verify_candidate_witness,
    compile_fleet_subject_recipe,
)
from iag.stellaris.execution.native_fleet_roles import (
    BUILD, FLEETS, GETTERS, MANAGER, qualify_fleet_domains, fleet_selector_hints,
)
from iag.stellaris.execution.native_object_state import NativeQualifiedAccessor, NativeReferenceDomain
from iag.stellaris.execution.native_relation_graph import (
    GraphIdentity, NativeCollection, NativeNode, NativeRelationGraph, NativeSerializedRecord, RelationEdge,
)


def domain(refs=(0,0x1000001), **changes):
    return NativeReferenceDomain(**(dict(schema='ogas.native_reference_domain.v1',native_type='CCountry',
        reference=0,operation='enumerate',accessor='-',output_mode='hash',sdk_fingerprint='b'*64,
        database_rva=42,slot_count=2,scanned_slots=2,references=refs,complete=True,stop_reason='complete',
        submitted=False,elapsed_ns=100,world_identity=9,instance_id=10,game_date_before=11,game_date_after=11,
        tick=2,actor_country_id=0,frozen_date_required=True,authorization='read_only') | changes))


def fixture(*, kind2=0x41c6, actor=0, missing_country=False):
    a,b = NativeNode('CCountry',0),NativeNode('CCountry',0x1000001)
    f0,f1,f2 = (NativeNode('CFleet',ref) for ref in (0x2000002,0x3000003,0x4000004))
    objects = {node:'c'*64 for node in (a,b,f0,f1,f2)}
    records, members, getters = {}, {}, {}
    def entry(owner, ref, ordinal, kind, controller):
        def member(token, value):
            return dict(key=dict(kind='token',token=token),value=value)
        def uint(value):
            return dict(kind='integer_bits',width=32,value_uint=value)
        values = [member(0x2c56,uint(ref.reference))]
        if kind is not None:
            values.append(member(0x419e,dict(kind='token',token=kind)))
        if controller is not None:
            values.append(member(0x41a0,uint(controller.reference)))
        record = NativeSerializedRecord(owner,MANAGER,ordinal,(10+ordinal*40,50+ordinal*40),'c'*64,json.dumps(values))
        edge = RelationEdge(owner,ref,FLEETS,ordinal,record.byte_range,'c'*64,(100,),ordinal)
        return record, edge
    # a owns normal f0 and delegated f1. b owns delegated f2.
    for owner, entries in ((a,[(f0,None,None),(f1,0x41c6,b)]),(b,[(f2,kind2,a)])):
        pair = [entry(owner,ref,index,kind,controller) for index,(ref,kind,controller) in enumerate(entries)]
        records[owner,MANAGER] = tuple(record for record,_ in pair)
        members[owner,FLEETS] = NativeCollection(owner,FLEETS,'CFleet','list',tuple(edge for _,edge in pair),True,())
    for fleet, owner, controller in ((f0,a,a),(f1,a,b),(f2,b,a)):
        getters[fleet] = tuple(NativeQualifiedAccessor(accessor=name,value=(owner if name=='owner_ref' else controller).reference,
            value_type='CCountry_ref',function_rva=rva) for name,rva in GETTERS.items())
        ship = NativeNode('CShip',fleet.reference+10)
        objects[ship] = 'c'*64
        edge = RelationEdge(fleet,ship,(0x2c15,),0,(1,9),'c'*64,(101,))
        members[fleet,(0x2c15,)] = NativeCollection(fleet,(0x2c15,),'CShip','list',(edge,),True,())
        edge = RelationEdge(ship,fleet,(0x2c56,),0,(1,9),'c'*64,(102,))
        members[ship,(0x2c56,)] = NativeCollection(ship,(0x2c56,),'CFleet','single',(edge,),True,())
    if missing_country:
        del objects[b]
        del records[b,MANAGER]
        del members[b,FLEETS]
    graph = NativeRelationGraph(GraphIdentity(9,10,11,3,BUILD,'b'*64,'d'*64),NativeNode('CCountry',actor),
        MappingProxyType(objects),MappingProxyType(members),(),(),records=MappingProxyType(records),
        qualified_accessors=MappingProxyType(getters))
    scan = domain(actor_country_id=actor)
    return graph,scan


def test_owned_and_controlled_are_distinct_complete_domains_with_intact_foreign_record():
    graph,scan = fixture()
    assert {n.reference for n in fleet_selector_hints(graph,scan.references)}=={0x2000002,0x3000003,0x4000004}
    graph = qualify_fleet_domains(graph,scan,scan)
    owned,controlled = graph.role_domain('CFleet','owned'),graph.role_domain('CFleet','controlled')
    assert owned.complete and controlled.complete
    assert owned.references==(0x2000002,0x3000003)
    assert controlled.references==(0x2000002,0x4000004)
    leased_in = controlled.members[1]
    assert leased_in.record.source==NativeNode('CCountry',0x1000001)
    assert leased_in.paths[0].source==leased_in.record.source
    assert leased_in.owner!=graph.actor and leased_in.controller==graph.actor
    ships = graph.role_domain('CShip','controlled')
    assert ships.complete and ships.references==(0x200000c,0x400000e)
    assert len(ships.members[1].paths)==2


def test_unknown_build_cannot_borrow_a_qualified_fleet_role_profile():
    graph,scan = fixture()
    graph = replace(graph,identity=replace(graph.identity,build='unqualified-build'))
    result = qualify_fleet_domains(graph,scan,scan)
    for native_type in ('CFleet','CShip'):
        for role in ('owned','controlled'):
            domain = result.role_domain(native_type,role)
            assert not domain.complete
            assert 'fleet_role_build_unqualified' in domain.gaps
            assert not any(member.qualified for member in domain.members)


def test_shipped_role_profile_evidence_digests_and_454_ruling_match():
    import hashlib
    import re
    from pathlib import Path
    from iag.stellaris.execution.native_fleet_roles import FLEET_ROLE_PROFILES
    for profile in FLEET_ROLE_PROFILES.values():
        assert re.fullmatch('[0-9a-f]{64}', profile.ruling_sha256)
        for reference in (profile.ruling_reference, *profile.qualification_references):
            assert re.fullmatch('[0-9a-f]{64}', reference.split('#sha256=')[1])
    profile = FLEET_ROLE_PROFILES['d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46']
    root = Path(__file__).resolve().parents[5]
    ruling = root/'docs/runtime/FLEET_ROLE_RULING_4_5_4_20261115.md'
    assert hashlib.sha256(ruling.read_bytes()).hexdigest() == profile.ruling_sha256


@pytest.mark.parametrize('status', [0x41c6, 0x41a1])
@pytest.mark.parametrize('actor', [0, 0x1000001])
def test_454_qualified_lost_control_and_lease_keep_owner_and_controller_distinct(status, actor):
    from iag.stellaris.execution.native_fleet_roles import fleet_role_profile
    profile = fleet_role_profile('d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46')
    graph, scan = fixture(kind2=status, actor=actor)
    getters = {node:tuple(value.model_copy(update={
        'function_rva':dict(profile.getter_rvas)[value.accessor]}) for value in values)
        for node,values in graph.qualified_accessors.items()}
    graph = replace(graph, identity=replace(graph.identity,build=profile.build),
                    qualified_accessors=MappingProxyType(getters))
    result = qualify_fleet_domains(graph,scan,scan)
    owned = result.role_domain('CFleet','owned')
    controlled = result.role_domain('CFleet','controlled')
    assert owned.complete and controlled.complete
    assert owned.references == ((0x2000002,0x3000003) if actor == 0 else (0x4000004,))
    assert controlled.references == ((0x2000002,0x4000004) if actor == 0 else (0x3000003,))
    assert all(member.qualified and member.controller == graph.actor for member in controlled.members)
    assert result.role_domain('CShip','controlled').complete


@pytest.mark.parametrize('failure', ['wrong_getter', 'wrong_controller', 'unknown_status'])
def test_454_delegated_roles_still_require_current_native_proof(failure):
    from iag.stellaris.execution.native_fleet_roles import fleet_role_profile
    profile = fleet_role_profile('d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46')
    graph,scan = fixture(kind2=0x5555 if failure=='unknown_status' else 0x41a1)
    getters = {node:tuple(value.model_copy(update={
        'function_rva':dict(profile.getter_rvas)[value.accessor],
        **({'value':0x1000001} if failure=='wrong_controller' and
           node.reference==0x4000004 and value.accessor=='controller_ref' else {})})
        for value in values) for node,values in graph.qualified_accessors.items()}
    graph = replace(graph,identity=replace(graph.identity,build=profile.build),
        qualified_accessors=graph.qualified_accessors if failure=='wrong_getter' else MappingProxyType(getters))
    result = qualify_fleet_domains(graph,scan,scan)
    assert not result.role_domain('CFleet','controlled').complete
    assert not any(member.node.reference==0x4000004 and member.qualified
                   for member in result.role_domain('CFleet','controlled').members)


def test_fleet_role_qualification_uses_each_profiles_own_getter_addresses(monkeypatch):
    from iag.stellaris.execution import native_fleet_roles as roles
    original = roles.fleet_role_profile(BUILD)
    alternate = replace(original,build='test-profile',ruling_sha256='e'*64,
        getter_rvas=(('owner_ref',101),('controller_ref',102)))
    monkeypatch.setattr(roles,'FLEET_ROLE_PROFILES',MappingProxyType({
        BUILD:original,alternate.build:alternate}))
    graph,scan = fixture()
    graph = replace(graph,identity=replace(graph.identity,build=alternate.build))
    wrong = qualify_fleet_domains(graph,scan,scan)
    assert not wrong.role_domain('CFleet','controlled').complete
    getters = {node:tuple(value.model_copy(update={'function_rva':dict(alternate.getter_rvas)[value.accessor]})
        for value in values) for node,values in graph.qualified_accessors.items()}
    graph = replace(graph,qualified_accessors=MappingProxyType(getters))
    actual = qualify_fleet_domains(graph,scan,scan)
    assert actual.role_domain('CFleet','controlled').complete
    assert actual.role_domain('CFleet','controlled').references==(0x2000002,0x4000004)
    baseline,baseline_scan = fixture()
    baseline = qualify_fleet_domains(baseline,baseline_scan,baseline_scan)
    assert baseline.role_domain('CFleet','controlled').complete
    assert actual.role_domain('CFleet','controlled').evidence_sha256 != baseline.role_domain('CFleet','controlled').evidence_sha256


@pytest.mark.parametrize('kind',[0x41a1,0x5555])
@pytest.mark.parametrize('actor',[0,0x1000001])
def test_unknown_kind_reports_entry_and_marks_both_controllers_incomplete(kind,actor):
    graph,scan = fixture(kind2=kind,actor=actor)
    graph = qualify_fleet_domains(graph,scan,scan)
    controlled = graph.role_domain('CFleet','controlled')
    assert not controlled.complete and any('unqualified_fleet_kind' in g for g in controlled.gaps)
    assert graph.role_domain('CFleet','owned').complete


def test_incomplete_country_scan_cannot_prove_empty_or_grant_actor():
    graph,scan = fixture()
    truncated = domain((0,),scanned_slots=1,complete=False,stop_reason='time_budget')
    result = qualify_fleet_domains(graph,truncated,truncated)
    assert not result.role_domain('CFleet','controlled').complete
    assert result.role_domain('CFleet','owned').complete


def test_changed_country_generation_is_not_same_domain():
    graph,scan = fixture()
    result = qualify_fleet_domains(graph,scan,domain((0,0x2000001)))
    assert 'country_database_changed' in result.role_domain('CFleet','controlled').gaps


@pytest.mark.parametrize('property,value',[('instance_id',12),('game_date_before',12),('actor_country_id',1)])
def test_enumeration_identity_change_rejected(property,value):
    graph,scan = fixture()
    changed = scan.model_copy(update={property:value})
    with pytest.raises(ValueError,match='frame_changed'):
        qualify_fleet_domains(graph,scan,changed)


def test_missing_country_projection_is_not_empty():
    graph,scan = fixture(missing_country=True)
    result = qualify_fleet_domains(graph,scan,scan)
    assert not result.role_domain('CFleet','controlled').complete


@pytest.mark.parametrize('missing',['before','after','both'])
def test_missing_country_enumeration_is_incomplete_without_attribute_error(missing):
    graph,scan = fixture()
    result = qualify_fleet_domains(graph,scan if missing=='after' else None,scan if missing=='before' else None)
    assert not result.role_domain('CFleet','controlled').complete
    assert 'country_database_not_enumerated' in result.role_domain('CFleet','controlled').gaps


@pytest.mark.parametrize('change',['missing','wrong_rva','wrong_controller','stale_generation'])
def test_getter_and_resolution_checks_are_mandatory(change):
    graph,scan = fixture()
    fleet = NativeNode('CFleet',0x4000004)
    getters = dict(graph.qualified_accessors)
    objects = dict(graph.objects)
    if change=='missing':
        del getters[fleet]
    elif change=='stale_generation':
        del objects[fleet]
        objects[NativeNode('CFleet',4)] = 'c'*64
    else:
        getters[fleet] = tuple(value.model_copy(update={'function_rva':1} if change=='wrong_rva' else {'value':1})
            if value.accessor=='controller_ref' else value for value in getters[fleet])
    result = qualify_fleet_domains(replace(graph,qualified_accessors=getters,objects=objects),scan,scan)
    assert not result.role_domain('CFleet','controlled').complete


def test_decloaked_collection_never_confers_or_removes_a_role():
    graph,scan = fixture()
    baseline = qualify_fleet_domains(graph,scan,scan)
    members = dict(graph.members)
    edge = RelationEdge(graph.actor,NativeNode('CFleet',123),(0x419d,0x3157),0,(1,9),'c'*64,(104,))
    members[graph.actor,(0x419d,0x3157)] = NativeCollection(graph.actor,(0x419d,0x3157),'CFleet','list',(edge,),True,())
    result = qualify_fleet_domains(replace(graph,members=members),scan,scan)
    assert result.role_domains==baseline.role_domains


def recipe():
    return CommandRecipe(command='test',build=BUILD,sdk='b'*64,relation_schema_sha256='d'*64,version=1,
        fields=(RecipeField(name='fleet',native_type='CFleet',storage_kind='ref',role='controlled',source='role',
            evidence=(RecipeEvidence(source='oracle_table',references=('qualified_d2_record_and_getters',)),)),))


def test_service_and_witness_derive_controller_not_owner_without_retraversal():
    graph,scan = fixture()
    snapshot = CandidateSnapshot(qualify_fleet_domains(graph,scan,scan))
    spec = recipe()
    service = NativeCandidateService(lambda _:spec)
    page = service.candidates('test',0,snapshot)
    assert page.status=='parameter_resolvable'
    assert [c.values['fleet'].reference for c in page.candidates]==[0x2000002,0x4000004]
    for candidate in page.candidates:
        assert verify_candidate_witness(candidate,spec,snapshot)
        assert derive_witness_actor(spec,candidate,snapshot)==0
    # Once a relevant unknown kind appears, no old role witness is admissible.
    changed,scan = fixture(kind2=0x41a1)
    changed = CandidateSnapshot(qualify_fleet_domains(changed,scan,scan))
    assert not verify_candidate_witness(page.candidates[1],spec,changed)
    blocked = service.candidates('test',0,changed)
    assert blocked.status=='instantiation_gap:domain_incomplete' and not blocked.candidates


def test_role_upgrade_keeps_inter_field_relation_and_preserves_original_recipe():
    evidence=(RecipeEvidence(source='positive_examples',references=('capture:one',),support=1),)
    actor_path=RecipeConstraint(anchor='$actor',hops=(RecipeHop(owner_class='CCountry',token_path=FLEETS,
        element_class='CFleet'),),evidence=evidence)
    ship_path=RecipeConstraint(anchor='fleet',hops=(RecipeHop(owner_class='CFleet',token_path=(0x2c15,),
        element_class='CShip'),),evidence=evidence)
    original=recipe().model_copy(update={'fields':(
        RecipeField(name='fleet',native_type='CFleet',storage_kind='ref',role='member_of',source='relation',
                    constraints=(actor_path,)),
        RecipeField(name='ship',native_type='CShip',storage_kind='ref',role='member_of',source='relation',
                    constraints=(ship_path,)))})
    body=original.model_dump_json()
    current=fleet_role_recipe(original)
    assert current.version==original.version+1
    assert original.model_dump_json()==body
    assert current.fields[0].source=='role' and current.fields[0].role=='controlled'
    assert current.fields[0].constraints==()
    assert current.fields[1].source=='role' and current.fields[1].constraints==(ship_path,)
    assert fleet_role_recipe(current) is current


def test_explicit_external_country_does_not_override_fleet_controller():
    graph,scan=fixture()
    graph=qualify_fleet_domains(graph,scan,scan)
    evidence=RecipeEvidence(source='producer_attestation',references=('producer:external-target',))
    spec=recipe().model_copy(update={'fields':(*recipe().fields,
        RecipeField(name='target',native_type='CCountry',storage_kind='ref',role='external_target',
                    source='native_enumerator',evidence=(evidence,))),
        'mutually_unconstrained':(('fleet','target',evidence),)})
    snapshot=CandidateSnapshot(graph,{'target':NativeValueDomain(graph.identity,(NativeNode('CCountry',0x1000001),),
        True,'current_native_target','e'*64)})
    page=NativeCandidateService(lambda _:spec).candidates('test',0,snapshot)
    assert page.candidates
    assert all(derive_witness_actor(spec,c,snapshot)==0 for c in page.candidates)


def role_observation(*, fleet=0x4000004, kind=0x41c6, source='natural_execute'):
    from iag.stellaris.execution.native_candidates import RelationExample,project_relation_example
    from iag.stellaris.execution.native_relation_graph import RelationDefinition,RelationSchema
    graph,scan=fixture(kind2=kind)
    graph=qualify_fleet_domains(graph,scan,scan)
    definitions={(node.native_type,path):RelationDefinition(node.native_type,path,collection.element_class,
        collection.cardinality,(100,)) for (node,path),collection in graph.members.items()}
    schema=RelationSchema(BUILD,'b'*64,'d'*64,tuple(definitions.values()),{},frozenset())
    command={'token_name':'test','fields':[dict(name='fleet',kind='ref',ref='CFleet')]}
    sample=RelationExample(command='test',graph=graph,observation_snapshot=graph.identity,
        values={'fleet':NativeNode('CFleet',fleet)},evidence_reference='capture/fleet',
        evidence_sha256='e'*64,source=source)
    return graph,schema,command,project_relation_example(command,schema,sample,actor_field=None)


def test_leased_in_natural_sample_recovers_role_without_fabricating_actor_writer_edge():
    from iag.stellaris.execution.native_candidates import infer_observed_recipe
    graph,schema,command,observation=role_observation()
    assert not next(p for p in observation.paths if p.anchor=='$actor').patterns
    assert [(r.field,r.role) for r in observation.roles]==[('fleet','controlled')]
    spec=infer_observed_recipe(command,schema,[observation],actor_field=None)
    assert not spec.unresolved
    field=spec.fields[0]
    assert (field.source,field.role,field.constraints)==('role','controlled',())
    assert str(0x4000004) not in spec.model_dump_json()
    snapshot=CandidateSnapshot(graph)
    page=NativeCandidateService(lambda _:spec).candidates('test',0,snapshot)
    assert {c.values['fleet'].reference for c in page.candidates}=={0x2000002,0x4000004}
    assert all(derive_witness_actor(spec,c,snapshot)==0 for c in page.candidates)


def test_role_observation_requires_complete_qualified_domain_and_all_positive_samples():
    from iag.stellaris.execution.native_candidates import infer_observed_recipe
    _,schema,command,good=role_observation()
    _,_,_,bad=role_observation(kind=0x41a1)
    assert not bad.roles
    for observations in ([bad],[good,bad],[good,good.model_copy(update={'roles':None})]):
        spec=infer_observed_recipe(command,schema,observations,actor_field=None)
        assert spec.unresolved and not spec.fields


@pytest.mark.parametrize('existing',[False,True])
def test_owned_positive_example_does_not_narrow_complete_control_domain(existing):
    from iag.stellaris.execution.native_candidates import infer_observed_recipe
    graph,schema,command,observation=role_observation(fleet=0x2000002)
    assert {r.role for r in observation.roles}=={'owned','controlled'}
    options={'recovered_role_domains':{'fleet':('controlled',recipe().fields[0].evidence)}} if existing else {}
    learned=infer_observed_recipe(command,schema,[observation],actor_field=None,**options)
    assert not learned.unresolved
    assert (learned.fields[0].source,learned.fields[0].role)==('role','controlled')
    assert learned.fields[0].constraints==()
    page=NativeCandidateService(lambda _:learned).candidates('test',0,CandidateSnapshot(graph))
    assert {c.values['fleet'].reference for c in page.candidates}=={0x2000002,0x4000004}
    assert all(verify_candidate_witness(c,learned,CandidateSnapshot(graph)) for c in page.candidates)


def test_role_learning_does_not_reintroduce_actor_membership_after_each_observation(tmp_path):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,NativeCapabilityStore
    graph,schema,command,observation=role_observation(fleet=0x2000002)
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    store=NativeCapabilityStore(tmp_path/'ledger.sqlite',context)
    original=recipe()
    store.put_recipe(original)
    for index in range(3):
        sample=observation.model_copy(update={'evidence_reference':'capture/'+str(index)})
        current=store.record_recipe_observation(sample,command,schema)
        assert current.fields[0].source=='role' and not current.fields[0].constraints
        page=NativeCandidateService(store.recipe).candidates('test',0,CandidateSnapshot(graph))
        assert {c.values['fleet'].reference for c in page.candidates}=={0x2000002,0x4000004}
    assert store.recipe('test',version=1)==original
    assert len(store.recipe_observations('test',schema.sha256))==3


@pytest.mark.parametrize('static',[False,True])
@pytest.mark.parametrize('proof_source',['ruling','isvalid_static','producer_attestation'])
def test_role_refinement_removes_only_observed_actor_membership_and_keeps_evidence(static,proof_source):
    from iag.stellaris.execution.native_fleet_roles import RULING_SHA
    evidence=RecipeEvidence(source='isvalid_static' if static else 'positive_examples',
        references=('original/positive-or-static',),support=1)
    constraint=RecipeConstraint(anchor='$actor',hops=(RecipeHop(owner_class='CCountry',
        token_path=FLEETS,element_class='CFleet'),),evidence=(evidence,))
    ruling=RecipeEvidence(source='oracle_table' if proof_source=='ruling' else proof_source,
        references=('RULING-20261025-fleet-control-domain.md#sha256='+RULING_SHA
                    if proof_source=='ruling' else 'exact-source:role-proof',))
    previous=recipe().model_copy(update={'fields':(recipe().fields[0].model_copy(update={
        'constraints':(constraint,),'evidence':(ruling,)}),)})
    current=fleet_role_recipe(previous)
    if static:
        assert current is previous
    else:
        assert current.version==previous.version+1
        assert not current.fields[0].constraints and evidence in current.fields[0].evidence
        assert previous.fields[0].constraints==(constraint,)
        assert fleet_role_recipe(current) is current


def test_role_projection_cannot_relabel_an_external_country_as_controlled():
    from iag.stellaris.execution.native_candidates import infer_observed_recipe
    _,schema,command,observation=role_observation()
    bad=observation.roles[0].model_copy(update={'native_type':'CCountry'})
    with pytest.raises(ValueError,match='qualified ruling or SDK'):
        infer_observed_recipe(command,schema,[observation.model_copy(update={'roles':(bad,)})],actor_field=None)


def test_legacy_observation_digest_does_not_change_when_role_projection_is_added():
    from iag.stellaris.execution.native_candidates import RecipeObservation
    import hashlib
    _,_,_,observation=role_observation()
    old=observation.model_dump(mode='json')
    old.pop('roles')
    legacy=RecipeObservation.model_validate_json(json.dumps(old))
    expected=hashlib.sha256(json.dumps(old,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    assert legacy.roles is None and legacy.sha256==expected


def test_recipe_learning_preserves_explicit_ownership_and_required_relation(tmp_path):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,NativeCapabilityStore
    graph,schema,command,observation=role_observation(fleet=0x3000003)
    assert {r.role for r in observation.roles}=={'owned'}
    evidence=RecipeEvidence(source='producer_attestation',references=('producer:ownership-operation',))
    constraint=RecipeConstraint(anchor='$actor',hops=(RecipeHop(owner_class='CCountry',token_path=FLEETS,
        element_class='CFleet'),),evidence=(evidence,))
    old=recipe().model_copy(update={'fields':(RecipeField(name='fleet',native_type='CFleet',storage_kind='ref',
        role='owned',source='role',constraints=(constraint,),evidence=(evidence,)),)})
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    store=NativeCapabilityStore(tmp_path/'ledger.sqlite',context)
    store.put_recipe(old)
    current=store.record_recipe_observation(observation,command,schema)
    assert not current.unresolved and current.version==2
    assert current.fields[0].source=='role' and current.fields[0].role=='owned'
    assert current.fields[0].constraints[0].hops==constraint.hops
    assert evidence in current.fields[0].constraints[0].evidence
    assert store.recipe('test',version=1)==old
    snapshot=CandidateSnapshot(graph)
    page=NativeCandidateService(store.recipe).candidates('test',0,snapshot)
    assert {c.values['fleet'].reference for c in page.candidates}=={0x2000002,0x3000003}


def test_common_control_does_not_prove_two_fleet_parameter_independence():
    from iag.stellaris.execution.native_candidates import RelationExample,project_relation_example,infer_observed_recipe
    graph,schema,command,_=role_observation()
    command=dict(command,fields=[*command['fields'],dict(name='other',kind='ref',ref='CFleet')])
    sample=RelationExample(command='test',graph=graph,observation_snapshot=graph.identity,
        values={'fleet':NativeNode('CFleet',0x2000002),'other':NativeNode('CFleet',0x4000004)},
        evidence_reference='capture/pair',evidence_sha256='e'*64,source='natural_execute')
    observation=project_relation_example(command,schema,sample,actor_field=None)
    spec=infer_observed_recipe(command,schema,[observation],actor_field=None)
    assert 'positive_examples_do_not_prove_field_independence' in spec.unresolved


def test_schema_and_role_migration_is_append_only_and_requires_refinement(tmp_path):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,NativeCapabilityStore
    from iag.stellaris.execution.tests.test_native_relation_graph import proven_record_omission_schema,seal_schema
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    import copy
    current=proven_record_omission_schema()
    current.update(build_id=BUILD,sdk_fingerprint='b'*64)
    for row in current['entries'][-2:]:
        row['token_path']=[*FLEETS] if row['element_class']=='CColony' else [*MANAGER,0x41a0]
        if row['element_class']=='CColony':row['element_class']='CFleet'
        row['parent_calls'][-1]['token_path']=list(MANAGER)
        row['parent_calls'][0]['token_path']=[0x419d]
    current=seal_schema(current)
    previous=copy.deepcopy(current)
    for row in previous['entries'][-2:]:
        row['parent_calls'][-1].pop('omission')
    previous=seal_schema(previous)
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    store=NativeCapabilityStore(tmp_path/'ledger.sqlite',context)
    old_schema=store.put_relation_schema(previous)
    evidence=(RecipeEvidence(source='positive_examples',references=('sample:old',),support=1),)
    old=recipe().model_copy(update={'relation_schema_sha256':old_schema.sha256,'fields':(
        RecipeField(name='fleet',native_type='CFleet',storage_kind='ref',role='member_of',source='relation',
            constraints=(RecipeConstraint(anchor='$actor',hops=(RecipeHop(owner_class='CCountry',token_path=FLEETS,
                element_class='CFleet'),),evidence=evidence),)),)})
    store.put_recipe(old)
    assert not store.qualify_fleet_recipes()
    new_schema=store.put_relation_schema(current)
    assert new_schema.refines(old_schema) and not old_schema.refines(new_schema)
    assert len(store.qualify_fleet_recipes())==1
    upgraded=store.recipe('test')
    assert upgraded.version==2 and upgraded.relation_schema_sha256==new_schema.sha256
    assert upgraded.fields[0].source=='role' and upgraded.fields[0].role=='controlled'
    assert store.recipe('test',version=1)==old
    assert not store.qualify_fleet_recipes()
    assert not store.contracts()  # Knowledge refinement never grants native evidence.
    weakened=replace(new_schema,definitions=tuple(replace(d,element_class='CShip') if d.token_path==FLEETS else d
        for d in new_schema.definitions))
    assert not weakened.refines(new_schema)
    assert RelationSchema.from_evidence(current)==new_schema


def test_record_boundary_recovery_migrates_existing_recipe_without_revalidation(tmp_path):
    from copy import deepcopy
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,NativeCapabilityStore
    from iag.stellaris.execution.tests.test_native_relation_graph import inline_record_schema,seal_schema
    current=inline_record_schema()
    current.update(build_id=BUILD,sdk_fingerprint='b'*64)
    current=seal_schema(current)
    previous=deepcopy(current)
    for row in previous['entries'][-2:]:
        row['parent_calls'][0].pop('record_context')
    previous=seal_schema(previous)
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    store=NativeCapabilityStore(tmp_path/'ledger.sqlite',context)
    old_schema=store.put_relation_schema(previous)
    old=recipe().model_copy(update={'relation_schema_sha256':old_schema.sha256})
    store.put_recipe(old)
    new_schema=store.put_relation_schema(current)
    assert len(store.qualify_fleet_recipes())==1
    upgraded=store.recipe(old.command)
    assert upgraded.relation_schema_sha256==new_schema.sha256
    assert upgraded.fields==old.fields and upgraded.version==old.version+1
    assert store.recipe(old.command,version=old.version)==old
    assert not store.qualify_fleet_recipes()
    assert not store.contracts()


@pytest.mark.parametrize('native_type',['CFleet','CShip'])
@pytest.mark.parametrize('storage_kind',['ref','reference_array'])
def test_single_object_bootstrap_uses_ruled_controller_and_exact_scalar_sources(native_type, storage_kind):
    from types import SimpleNamespace
    schema=SimpleNamespace(build=BUILD,sdk='b'*64,sha256='d'*64,definitions=())
    old=recipe().model_copy(update={'fields':(),'unresolved':('field_source_unrecovered:x:ref',)})
    command=dict(token_name='test',fields=[dict(name='x',kind=storage_kind,ref=native_type),
        dict(name='y',kind='bool')])
    current=compile_fleet_subject_recipe(command,schema,old)
    assert not current.unresolved and current.version==2
    assert current.fields[0].source=='role' and current.fields[0].role=='controlled'
    assert current.fields[0].array_policy == ('singleton' if storage_kind=='reference_array' else 'none')
    assert current.fields[1].source=='sdk_value'
    assert not current.mutually_unconstrained
    assert compile_fleet_subject_recipe(command,schema,current) is current
    assert compile_fleet_subject_recipe(dict(command,token_name='different'),schema,old) is old


def test_single_array_bootstrap_keeps_current_control_and_singleton_witness():
    from types import SimpleNamespace
    from iag.stellaris.execution.native_candidates import native_candidate_bindings
    schema=SimpleNamespace(build=BUILD,sdk='b'*64,sha256='d'*64,definitions=())
    old=recipe().model_copy(update={'fields':(),'unresolved':('unknown',)})
    command=dict(token_name='test',fields=[dict(name='x',kind='reference_array',ref='CFleet')])
    current=compile_fleet_subject_recipe(command,schema,old)
    graph,scan=fixture()
    snapshot=CandidateSnapshot(qualify_fleet_domains(graph,scan,scan))
    page=NativeCandidateService(lambda _:current).candidates('test',0,snapshot)
    assert [tuple(n.reference for n in c.values['x']) for c in page.candidates] == [(0x2000002,), (0x4000004,)]
    for candidate in page.candidates:
        assert derive_witness_actor(current,candidate,snapshot)==0
        bindings=native_candidate_bindings(candidate,current,snapshot)
        assert bindings[0].storage_kind=='reference_array' and len(bindings[0].reference_ids)==1
    stale=CandidateSnapshot(replace(snapshot.graph,identity=replace(snapshot.graph.identity,world=99)))
    assert not verify_candidate_witness(page.candidates[0],current,stale)
    for values in ((), (NativeNode('CFleet',0x3000003),),
            (*page.candidates[0].values['x'], *page.candidates[1].values['x'])):
        forged=replace(page.candidates[0],values=MappingProxyType({'x':values}))
        assert not verify_candidate_witness(forged,current,snapshot)
    assert compile_fleet_subject_recipe(command,SimpleNamespace(build='unknown',sdk='b'*64),old) is old


@pytest.mark.parametrize('extra',[dict(name='y',kind='ref',ref='CFleet'),
    dict(name='y',kind='ref',ref='CCountry'),dict(name='y',kind='reference_array',ref='CShip'),
    dict(name='y',kind='u32'),dict(name='y',kind='definition_pointer',ref='CFleetType'),
    dict(name='y',kind='string')])
def test_single_subject_bootstrap_never_invents_other_domains_or_relations(extra):
    from types import SimpleNamespace
    schema=SimpleNamespace(build=BUILD,sdk='b'*64,sha256='d'*64,definitions=())
    old=recipe().model_copy(update={'fields':(),'unresolved':('unknown',)})
    command=dict(token_name='test',fields=[dict(name='x',kind='ref',ref='CFleet'),extra])
    assert compile_fleet_subject_recipe(command,schema,old) is old


def test_compiled_static_schema_cache_observes_exact_row_changes(tmp_path,monkeypatch):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,NativeCapabilityStore
    from iag.stellaris.execution.tests.test_native_relation_graph import proven_record_omission_schema,seal_schema
    from iag.stellaris.execution.native_relation_graph import RelationSchema,RelationGraphError
    current=proven_record_omission_schema()
    current.update(build_id=BUILD,sdk_fingerprint='b'*64)
    current=seal_schema(current)
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    store=NativeCapabilityStore(tmp_path/'ledger.sqlite',context)
    schema=store.put_relation_schema(current)
    calls=[]
    real=RelationSchema.from_evidence
    def counted(report):
        calls.append(report)
        return real(report)
    monkeypatch.setattr(RelationSchema,'from_evidence',counted)
    first=store.relation_schema()
    assert store.relation_schema(schema.sha256) is first and len(calls)==1
    assert store.relation_schema_cache_metrics=={'hits':1,'misses':1}
    with store._connect() as db:
        damaged=dict(current,entries=[])
        db.execute('UPDATE native_relation_schemas SET body=? WHERE sha256=?',(json.dumps(damaged),schema.sha256))
    with pytest.raises(RelationGraphError,match='digest_mismatch'):
        store.relation_schema()
    assert len(calls)==2


@pytest.mark.parametrize('kind',['CFleet','CShip'])
def test_provider_consumes_current_control_role_without_old_owner_scan(kind):
    from types import SimpleNamespace
    from iag.stellaris.execution.capability_provider import ownership_and_snapshot
    from iag.stellaris.execution.native_capabilities import NativeCapabilityContext,generated_capability
    from iag.stellaris.execution.native_candidates import native_candidate_bindings
    graph,scan=fixture()
    graph=qualify_fleet_domains(graph,scan,scan)
    spec=recipe().model_copy(update={'fields':(recipe().fields[0].model_copy(update={'native_type':kind}),)})
    snapshot=CandidateSnapshot(graph)
    page=NativeCandidateService(lambda _:spec).candidates('test',0,snapshot)
    witness=page.candidates[-1]  # Leased-in, owned by the other country.
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint='b'*64,process_id=10,
        process_start_ticks='100',world_identity=9,instance_id=10,country_id=0)
    bindings=native_candidate_bindings(witness,spec,snapshot)
    candidate=generated_capability(context,'test','CTestCommand',bindings,'object_country.fleet',actor_country_id=0)
    # Missing raw object/owner APIs deliberately make any legacy retraversal fail.
    world=SimpleNamespace(refresh=lambda:None)
    result=ownership_and_snapshot(world,candidate,parameter_witness=(spec,snapshot,witness))
    assert result['kind']=='no_effect_query'
    changed,scan=fixture(kind2=0x41a1)
    incomplete=CandidateSnapshot(qualify_fleet_domains(changed,scan,scan))
    with pytest.raises(ValueError):
        ownership_and_snapshot(world,candidate,parameter_witness=(spec,incomplete,witness))


def test_native_object_predicates_filter_current_roles_and_reopen_on_change():
    from dataclasses import replace
    from iag.stellaris.execution.native_candidates import (
        RecipePredicate, candidate_domain_fingerprint, verify_candidate_witness,
    )
    from iag.stellaris.execution.native_object_state import NativeQualifiedAccessor

    graph,scan=fixture()
    graph=qualify_fleet_domains(graph,scan,scan)
    evidence=RecipeEvidence(source='isvalid_static',references=('fixture:predicate',))
    spec=recipe()
    subject=spec.fields[0].model_copy(update={'predicates':(RecipePredicate(
        accessor='is_mobile',function_rva=43099120,expected=True,evidence=(evidence,)),)})
    spec=spec.model_copy(update={'fields':(subject,)})
    nodes=tuple(m.node for m in graph.role_domain('CFleet','controlled').members)
    assert len(nodes)>1

    def current(allowed,missing=(),wrong_rva=False):
        getters=dict(graph.qualified_accessors)
        for node in nodes:
            if node not in missing:
                getters[node]=(*getters.get(node,()),NativeQualifiedAccessor(accessor='is_mobile',
                    function_rva=43099121 if wrong_rva else 43099120,value=int(node in allowed),value_type='bool'))
        return CandidateSnapshot(replace(graph,qualified_accessors=getters))

    service=NativeCandidateService(lambda _:spec)
    day1=current(())
    empty=service.candidates('test',0,day1)
    assert empty.status=='domain_empty' and not empty.gaps
    for incomplete in (current((),missing=nodes[:1]),current((),wrong_rva=True)):
        page=service.candidates('test',0,incomplete)
        assert page.status=='instantiation_gap:domain_incomplete' and page.gaps
    day2=current(nodes[-1:])
    assert candidate_domain_fingerprint(spec,0,day1)!=candidate_domain_fingerprint(spec,0,day2)
    ready=service.candidates('test',0,day2,budget=1)
    assert ready.candidates[0].values[subject.name]==nodes[-1]
    assert verify_candidate_witness(ready.candidates[0],spec,day2)
    assert not verify_candidate_witness(ready.candidates[0],spec,day1)


def test_qualified_predicate_return_types_are_not_interchangeable():
    from iag.stellaris.execution.native_object_state import NativeQualifiedAccessor
    for accessor,value,kind in (('is_mobile',2,'bool'),('is_mobile',1,'CCountry_ref'),('owner_ref',1,'bool')):
        with pytest.raises(ValueError,match='return type'):
            NativeQualifiedAccessor(accessor=accessor,value=value,value_type=kind,function_rva=10)
