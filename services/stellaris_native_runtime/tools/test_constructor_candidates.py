"""Synthetic shared-lane regressions. These are not Headless acceptance evidence."""
import copy
import json
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from headless_frontier import CatalogFrontier, plan_service_constraints, validation_provenance
from headless_validation import Validator
from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider, verify_invocation_witness
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore, generated_capability, qualify_constructor_evidence
from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, NativeValueDomain, RecipeEvidence, RecipeField,
    recipe_parameter_controls, recipe_parameter_metadata, sdk_value_domains,
)
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.tests.test_native_candidates import fixture_graph
from script_candidates.constraints import World
from script_candidates.planner import Candidate
from script_candidates.pipeline import native_bindings
from test_constructor_transport import fixture as transport_fixture
from test_headless_frontier import catalog, command, field, result, sdk
from sdk_recovery.emit_ogas import catalog_fingerprint


def constructor_fixture():
    sample,_,_ = transport_fixture()
    evidence = copy.deepcopy(sample.construction_evidence)
    original = command('constructor_fixture',fields=[field('country',token=1001),
        field('setting','bool',32,token=1002)],**{'class':'CFixture','lifecycle_probe_safe':False})
    document = sdk(original)
    fingerprint = catalog_fingerprint(document)
    evidence['parameter_map'].update(build_id=document['build_id'],sdk_fingerprint=fingerprint)
    transport = qualify_constructor_evidence(evidence,build_id=document['build_id'],sdk_fingerprint=fingerprint,
        command='constructor_fixture',class_name='CFixture')
    compiled = catalog(document,revision=37).model_copy(update={'qualified_typed_constructors':(transport,)})
    graph = fixture_graph()
    identity = replace(graph.identity,build=document['build_id'],sdk=fingerprint,world=99,instance=8,date=130)
    graph = replace(graph,identity=identity)
    proof = RecipeEvidence(source='producer_attestation',references=('fixture:typed-map',))
    recipe = CommandRecipe(command='constructor_fixture',build=identity.build,sdk=identity.sdk,
        relation_schema_sha256=identity.schema_sha256,version=1,construction_evidence=evidence,
        fields=(RecipeField(name=transport.parameters[0].field,native_type='CCountry',storage_kind='ref',
            role='actor',source='actor'),RecipeField(name=transport.parameters[1].field,
            storage_kind='bool',role='unconstrained',source='sdk_value',evidence=(proof,))))
    snapshot = CandidateSnapshot(graph,domains=sdk_value_domains(recipe,recipe_parameter_metadata(document,recipe),identity))
    ctx = sample.context.model_copy(update={'build_id':identity.build,'sdk_fingerprint':identity.sdk,
        'world_identity':identity.world,'instance_id':identity.instance})
    return document,compiled,recipe,snapshot,ctx


def plan_fixture():
    document,compiled,recipe,snapshot,ctx = constructor_fixture()
    frontier = CatalogFrontier(document,compiled)
    context = dict(pid=17,instance_id=8,world_identity=99,game_date=130,country_id=0)
    service = NativeCandidateService(lambda _:recipe)
    plan = plan_service_constraints(frontier,recipe.command,{'actor_country_id':0,'fixture_sha256':'a'*64},context,
        service=service,snapshot=snapshot)
    return document,compiled,recipe,snapshot,ctx,frontier,context,plan


def typed_result(document,recipe,bindings):
    transport = recipe.constructor_transport()
    return result(document,recipe.command,source='native_typed_constructor',status='native_valid',
        bindings=[b.model_dump(mode='json') for b in bindings],construction_source='native_typed_constructor',
        allocation_strategy='native_operator_new',factory_invoked=False,factory_rva=0,
        constructed=True,fixture_unchanged=True,constructor_rva=transport.constructor_rva,
        constructor_profile_sha256=transport.profile_sha256,parameter_map_sha256=transport.parameter_map_sha256,
        validated_object='typed_constructor_object')


def test_qualified_recipe_preserves_identity_and_rejects_unmapped_fields_or_actor():
    document,_,recipe,_,_ = constructor_fixture()
    assert CommandRecipe.model_validate_json(recipe.model_dump_json())==recipe
    legacy = recipe.model_copy(update={'construction_evidence':None})
    assert 'construction_evidence' not in legacy.model_dump(mode='json')
    assert legacy.sha256!=recipe.sha256 and legacy.contract_id==recipe.contract_id
    for change in ('name','type','actor','evidence'):
        value = recipe.model_dump(mode='json')
        if change=='name': value['fields'][1]['name']='arg_1'
        if change=='type': value['fields'][1]['storage_kind']='i32'
        if change=='actor': value['fields'][0].update(source='native_enumerator',role='unconstrained')
        if change=='evidence': value['construction_evidence']['parameter_map']['complete']=False
        with pytest.raises(ValueError): CommandRecipe.model_validate_json(json.dumps(value))
    metadata = recipe_parameter_metadata(document,recipe)
    assert all('linux_off' not in f for f in metadata['fields'])
    assert metadata['lifecycle_probe_safe'] is False


def test_native_control_cannot_disappear_in_constructor_semantic_projection():
    document,_,recipe,_,_ = constructor_fixture()
    meta = recipe_parameter_metadata(document,recipe)
    control = {'kind':'bool','value':False,'source':'exact_native_guard','rva':123}
    mapped = recipe_parameter_controls(recipe,meta,{'setting':control})
    assert mapped=={recipe.fields[1].name:control}
    with pytest.raises(ValueError,match='unresolved native validation control'):
        recipe_parameter_controls(recipe,meta,{'unmapped_bypass':control})


def test_service_uses_constructor_parameters_not_unsafe_population_offsets():
    document,compiled,recipe,snapshot,_,frontier,context,plan = plan_fixture()
    row = frontier.rows[recipe.command]
    assert row['routes']['constraint_plan']['available'] and not row['routes']['constraint_plan']['sdk_codec_eligible']
    assert not row['lifecycle_probe_safe']
    assert len(plan['candidates'])==2
    for value in plan['candidates']:
        candidate = Candidate.model_validate_json(json.dumps(value))
        assert candidate.constructor_transport()==recipe.constructor_transport()
        assert all(b.offset is None for b in candidate.bindings)
        assert candidate.constructor_transport().matches_bindings(native_bindings(candidate))
        changed = dict(value,construction_evidence=None)
        with pytest.raises(ValueError,match='exact SDK offset'):
            Candidate.model_validate_json(json.dumps(changed))
    old = CatalogFrontier(document,compiled.model_copy(update={'probe_revision':36}))
    assert not old.rows[recipe.command]['routes']['constraint_plan']['available']
    with pytest.raises(ValueError,match='not advertised'):
        plan_service_constraints(old,recipe.command,{},context,
            service=NativeCandidateService(lambda _:recipe),snapshot=snapshot)


def unresolved_constructor_fixture():
    document, compiled, recipe, snapshot, ctx = constructor_fixture()
    value = recipe.model_dump(mode='json')
    value.update(fields=[], unresolved=['constructor_parameter_relations_unrecovered'])
    return document, compiled, CommandRecipe.model_validate_json(json.dumps(value)), snapshot, ctx


def test_unresolved_constructor_retains_strategy_without_granting_parameter_relationships():
    _, _, recipe, snapshot, _ = unresolved_constructor_fixture()
    assert recipe.constructor_transport() is not None
    assert not NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,snapshot).candidates
    for update in ({'unresolved':[]}, {'native_tuple_source':'invented-producer'}):
        value = recipe.model_dump(mode='json')
        value.update(update)
        with pytest.raises(ValueError):
            CommandRecipe.model_validate_json(json.dumps(value))


def test_proofless_constructor_research_preserves_selector_and_native_controls():
    from headless_frontier import plan_research_constraints
    from iag.stellaris.execution.tests.test_native_candidates import research_domain

    document, compiled, recipe, snapshot, _ = unresolved_constructor_fixture()
    identity = snapshot.graph.identity
    domains = {'CCountry':research_domain(identity,'CCountry',(0,))}
    context = dict(pid=17,instance_id=8,world_identity=99,game_date=130,country_id=0)
    service = NativeCandidateService(lambda _:recipe)
    control = {'kind':'bool','value':False,'source':'exact_native_guard','rva':123}
    controls = {recipe.constructor_transport().parameters[1].field:control}
    scenario = {'fixture_sha256':'a'*64}
    plan = plan_research_constraints(CatalogFrontier(document,compiled),recipe.command,scenario,context,
        service=service,sources=lambda:(identity,domains,controls,{}),candidate_limit=4)
    assert len(plan['candidates'])==1
    semantic = Candidate.model_validate_json(json.dumps(plan['candidates'][0]))
    assert semantic.constructor_transport()==recipe.constructor_transport()
    assert all(binding.offset is None for binding in semantic.bindings)
    assert native_bindings(semantic)[1].value==0
    assert plan['relation_status']=='relation_unknown' and not plan['domain_complete']
    assert plan['parameter_proofs']['0']['relationships']=={'status':'relation_unknown','evidence':[]}
    old = CatalogFrontier(document,compiled.model_copy(update={'qualified_typed_constructors':()}))
    with pytest.raises(ValueError,match='not advertised'):
        plan_research_constraints(old,recipe.command,{},context,service=service,
            sources=lambda:(identity,domains,controls,{}),candidate_limit=4)
    wrong = domains['CCountry'].model_copy(update={'world_identity':100})
    with pytest.raises(ValueError,match='frozen invocation'):
        plan_research_constraints(CatalogFrontier(document,compiled),recipe.command,{},context,
            service=service,sources=lambda:(identity,{'CCountry':wrong},controls,{}),candidate_limit=4)


def test_constructor_research_text_needs_explicit_input_and_does_not_claim_gameplay_domain():
    from headless_frontier import plan_research_constraints
    from iag.stellaris.execution.native_capabilities import canonical
    from iag.stellaris.execution.tests.test_native_candidates import research_domain
    import hashlib

    document, _, recipe, snapshot, _ = unresolved_constructor_fixture()
    evidence = copy.deepcopy(recipe.construction_evidence)
    argument = evidence['profile']['arguments'][1]
    argument.update(kind='text_const',parameter_type='CString const&')
    evidence['profile']['signature_class']='reference_value,text_const'
    evidence['parameter_map']['fields'][1].update(kind='text_const',parameter_type='CString const&')
    evidence['parameter_map']['abi_family']='reference_value,text_const'
    evidence['parameter_map']['profile_sha256']=hashlib.sha256(canonical(evidence['profile']).encode()).hexdigest()
    data = recipe.model_dump(mode='json')
    data['construction_evidence']=evidence
    recipe = CommandRecipe.model_validate_json(json.dumps(data))
    metadata = recipe_parameter_metadata(document,recipe)
    domains = {'CCountry':research_domain(snapshot.graph.identity,'CCountry',(0,))}
    service = NativeCandidateService(lambda _:recipe)
    name = recipe.constructor_transport().parameters[1].field
    empty = service.research_candidates(metadata,0,snapshot.graph.identity,domains,templated_exhausted=True)
    assert 'caller_value_required:'+name in empty['gaps'] and not empty['tuples']
    page = service.research_candidates(metadata,0,snapshot.graph.identity,domains,templated_exhausted=True,
        caller_values={name:'Explicit research label'})
    assert page['tuples'][0][name]=='Explicit research label'
    assert page['relation_status']=='relation_unknown' and not page['domain_complete']
    assert page['sources'][name]['source']=='explicit_caller_value'
    compiled = catalog(document,revision=38).model_copy(update={
        'qualified_typed_constructors':(recipe.constructor_transport(),)})
    plan = plan_research_constraints(CatalogFrontier(document,compiled),recipe.command,
        {'fixture_sha256':'a'*64},dict(pid=17,instance_id=8,world_identity=99,game_date=130,country_id=0),
        service=service,sources=lambda:(snapshot.graph.identity,domains,{},{}),candidate_limit=4,
        caller_text='Explicit research label')
    semantic = Candidate.model_validate_json(json.dumps(plan['candidates'][0]))
    assert semantic.bindings[1].source=='caller_input'
    assert native_bindings(semantic)[1].text_value=='Explicit research label'
    assert plan['parameter_proofs']['0']['fields'][name]['source']=='explicit_caller_value'
    for value in ('bad\0text','x'*513,7):
        with pytest.raises(ValueError,match='Caller text'):
            service.research_candidates(metadata,0,snapshot.graph.identity,domains,templated_exhausted=True,
                caller_values={name:value})
    altered = copy.deepcopy(metadata)
    altered['population_fields'][1]['name']='unqualified_field'
    with pytest.raises(ValueError,match='qualified constructor parameters'):
        service.research_candidates(altered,0,snapshot.graph.identity,domains,templated_exhausted=True)


def test_provider_research_uses_semantic_constructor_types_and_remaps_guards(tmp_path):
    from iag.stellaris.execution.tests.test_native_candidates import research_domain

    document, compiled, recipe, snapshot, _ = unresolved_constructor_fixture()
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.sdk, provider.output = document, tmp_path
    provider.store = Mock()
    provider.store.recipe.return_value = recipe
    provider.store.relation_schema.return_value = SimpleNamespace(sha256=recipe.relation_schema_sha256)
    provider.context = {'sdk_fingerprint':recipe.sdk}
    provider.world = Mock()
    control = {'kind':'bool','value':False,'source':'exact_native_guard','rva':123}
    provider.world.reference_parameter_controls.return_value = {'setting':control}
    provider._read_grant = Mock(return_value='read-grant')
    provider.client = Mock()
    domain = research_domain(snapshot.graph.identity,'CCountry',(0,))
    provider.client.enumerate_native_references.return_value = domain
    frame = dict(world_identity=99,instance_id=8,game_date=130,post_invocations=0,paused=True,pause_owned=True)
    operator = SimpleNamespace(catalog=compiled.model_copy(update={'native_reference_query_types':('CCountry',)}),
                               status=Mock(return_value=frame))
    _, domains, controls, scoped = provider.research_parameter_sources(recipe.command,0,operator,frame)
    assert domains=={'CCountry':domain}
    assert controls=={recipe.constructor_transport().parameters[1].field:control}
    assert not scoped
    provider.client.scoped_native_parameters.assert_not_called()
    operator.catalog = operator.catalog.model_copy(update={'qualified_typed_constructors':()})
    with pytest.raises(ValueError,match='not advertised'):
        provider.research_parameter_sources(recipe.command,0,operator,frame)


def test_constructor_provenance_uses_the_same_admission_conditions():
    document,_,recipe,_,_,frontier,context,plan = plan_fixture()
    candidate = Candidate.model_validate_json(json.dumps(plan['candidates'][0]))
    bindings = native_bindings(candidate)
    answer = typed_result(document,recipe,bindings)
    proof = plan['parameter_proofs']['0']
    item = dict(sdk_fingerprint=recipe.sdk,scenario_key=plan['scenario_key'],parameter_proof=proof,
        constructed_candidate_identity=answer.candidate_identity,
        construction_evidence=recipe.construction_evidence,admission_context=dict(build_id=recipe.build,
            sdk_fingerprint=recipe.sdk,world_identity=context['world_identity'],instance_id=context['instance_id']))
    observed = validation_provenance(frontier.rows[recipe.command],answer,item=item)
    assert observed['can_register'] and observed['construction_matches_sdk']
    assert observed['parameter_relationships_understood']
    altered = answer.model_copy(update={'parameter_map_sha256':'f'*64})
    assert not validation_provenance(frontier.rows[recipe.command],altered,item=item)['can_register']


def test_invocation_witness_cannot_cross_constructor_variants():
    _,_,recipe,snapshot,ctx = constructor_fixture()
    service = NativeCandidateService(lambda _:recipe)
    witness = service.candidates(recipe.command,0,snapshot).candidates[0]
    from iag.stellaris.execution.native_candidates import native_candidate_bindings
    bindings = native_candidate_bindings(witness,recipe,snapshot)
    candidate = generated_capability(ctx,recipe.command,'CFixture',bindings,recipe.fields[0].name,
        construction_evidence=recipe.construction_evidence)
    verify_invocation_witness(candidate,recipe,snapshot,witness)
    with pytest.raises(ValueError,match='construction strategy'):
        verify_invocation_witness(candidate,recipe.model_copy(update={'construction_evidence':None}),snapshot,witness)


def test_provider_projects_current_reference_domains_without_prefix_or_cross_world_reuse():
    document,_,recipe,snapshot,_ = constructor_fixture()
    proof = RecipeEvidence(source='isvalid_static',references=('fixture:unconstrained',))
    other = recipe.model_copy(update={'construction_evidence':None,'fields':(
        recipe.fields[0],RecipeField(name='external',native_type='CPlanet',storage_kind='ref',
            role='external_target',source='native_enumerator',evidence=(proof,)))})
    refs = tuple(NativeNode('CPlanet',0x02000000+i) for i in range(500))
    domain = NativeValueDomain(snapshot.graph.identity,refs,True,'native_reference_database','a'*64)
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.sdk = document
    provider.world = Mock();provider.world.reference_parameter_controls.return_value = {}
    shared = replace(snapshot,domains={},reference_domains={'CPlanet':domain})
    projected = provider.snapshot_for_recipe(shared,other)
    assert projected.domains['external'].values==refs
    assert projected.domains['external'].complete
    with pytest.raises(ValueError,match='crossed'):
        replace(shared,reference_domains={'CPlanet':replace(domain,snapshot=replace(domain.snapshot,world=123))})


def test_large_current_domain_hash_is_shared_not_recomputed_for_each_value(monkeypatch):
    from iag.stellaris.execution import native_candidates as module

    _,_,original,snapshot,_ = constructor_fixture()
    evidence = RecipeEvidence(source='isvalid_static',references=('fixture:external-target',))
    recipe = original.model_copy(update={'construction_evidence':None,'fields':(original.fields[0],
        RecipeField(name='target',native_type='CPlanet',storage_kind='ref',role='external_target',
            source='native_enumerator',evidence=(evidence,)))})
    values = tuple(NativeNode('CPlanet',0x02000000+i) for i in range(2000))
    domain = NativeValueDomain(snapshot.graph.identity,values,True,'native_reference_database','a'*64)
    snapshot = replace(snapshot,domains={'target':domain})
    digest = Mock(wraps=module._digest)
    monkeypatch.setattr(module,'_digest',digest)
    service = NativeCandidateService(lambda _:recipe)
    first = service.candidates(recipe.command,0,snapshot,budget=4)
    domain_hashes = [call for call in digest.call_args_list
        if isinstance(call.args[0],list) and call.args[0][0]=='native_reference_database']
    assert len(domain_hashes)==2  # Query identity and one immutable field witness.
    assert tuple(c.values['target'] for c in first.candidates)==values[:4]
    assert not first.exhausted and not first.gaps
    second = service.candidates(recipe.command,0,snapshot,cursor=first.next_cursor,budget=4)
    assert tuple(c.values['target'] for c in second.candidates)==values[4:8]
    for candidate in (*first.candidates,*second.candidates):
        assert module.verify_candidate_witness(candidate,recipe,snapshot)


def test_external_target_authority_uses_exact_witness_not_actor_ownership():
    from iag.stellaris.execution.capability_provider import ownership_and_snapshot
    from iag.stellaris.execution.native_candidates import native_candidate_bindings

    _,_,original,snapshot,ctx = constructor_fixture()
    evidence = RecipeEvidence(source='isvalid_static',references=('fixture:external-target',))
    target = RecipeField(name='target',native_type='CPlanet',storage_kind='ref',role='external_target',
                        source='native_enumerator',evidence=(evidence,))
    recipe = original.model_copy(update={'construction_evidence':None,'fields':(original.fields[0],target)})
    snapshot = replace(snapshot,domains={'target':NativeValueDomain(snapshot.graph.identity,
        (NativeNode('CPlanet',0x02000123),),True,'native_reference_database','a'*64)})
    witness = NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,snapshot,budget=1).candidates[0]
    candidate = generated_capability(ctx,recipe.command,'CFixture',
        native_candidate_bindings(witness,recipe,snapshot),recipe.fields[0].name)
    world = SimpleNamespace(refresh=lambda:None,object=lambda kind,ref:None)
    assert ownership_and_snapshot(world,candidate,parameter_witness=(recipe,snapshot,witness))['kind']=='no_effect_query'
    stale = replace(snapshot,graph=replace(snapshot.graph,identity=replace(snapshot.graph.identity,world=101)),
        domains={'target':replace(snapshot.domains['target'],snapshot=replace(snapshot.graph.identity,world=101))})
    with pytest.raises(ValueError):
        ownership_and_snapshot(world,candidate,parameter_witness=(recipe,stale,witness))
    unqualified = recipe.model_copy(update={'fields':(recipe.fields[0],target.model_copy(update={
        'evidence':(RecipeEvidence(source='positive_examples',references=('fixture:observation',)),)}))})
    other = NativeCandidateService(lambda _:unqualified).candidates(recipe.command,0,snapshot,budget=1).candidates[0]
    with pytest.raises(ValueError,match='authority evidence'):
        ownership_and_snapshot(world,candidate,parameter_witness=(unqualified,snapshot,other))


@pytest.mark.parametrize('complete,wrong_world',[(True,False),(False,False),(True,True)])
def test_day_enumeration_is_shared_bounded_read_only_and_preserves_incompleteness(tmp_path,monkeypatch,complete,wrong_world):
    from iag.stellaris.execution import native_relation_graph
    from iag.stellaris.execution.native_object_state import NativeReferenceDomain
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema

    document,_,recipe,snapshot,_ = constructor_fixture()
    evidence = RecipeEvidence(source='isvalid_static',references=('fixture:external-target',))
    recipe = recipe.model_copy(update={'construction_evidence':None,'fields':(recipe.fields[0],
        RecipeField(name='target',native_type='CPlanet',storage_kind='ref',role='external_target',
            source='native_enumerator',evidence=(evidence,)))})
    provider = PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.store=Mock();provider.sdk=document;provider.client=Mock();provider.output=tmp_path
    recovered = replace(RelationSchema.from_evidence(schema()),build=recipe.build,sdk=recipe.sdk)
    provider.store.relation_schema.return_value=recovered
    provider.context={};provider._read_grant=Mock(return_value='f'*64)
    identity=snapshot.graph.identity
    frame=dict(world_identity=identity.world,instance_id=identity.instance,game_date=identity.date,
        post_invocations=0,paused=True,pause_owned=True)
    operator=SimpleNamespace(catalog=SimpleNamespace(native_object_query_types=('CCountry',),
        native_reference_query_types=('CPlanet',)))
    monkeypatch.setattr(native_relation_graph,'capture_native_relation_graph',Mock(return_value=SimpleNamespace(
        graph=snapshot.graph,status='snapshot_captured',requests=(),unresolved_nodes=())))
    response=NativeReferenceDomain(schema='ogas.native_reference_domain.v1',native_type='CPlanet',reference=0,
        operation='enumerate',accessor='-',output_mode='hash',sdk_fingerprint=recipe.sdk,database_rva=100,
        slot_count=500 if complete else 600,scanned_slots=500,references=tuple(0x02000000+i for i in range(500)),
        complete=complete,stop_reason='complete' if complete else 'time_budget',submitted=False,elapsed_ns=100,
        world_identity=identity.world+(1 if wrong_world else 0),instance_id=identity.instance,
        game_date_before=identity.date,game_date_after=identity.date,tick=identity.tick+1,actor_country_id=0,
        frozen_date_required=True,authorization='read_only')
    provider.client.enumerate_native_references.return_value=response
    if wrong_world:
        with pytest.raises(ValueError,match='crossed'):
            provider.day_candidate_snapshot(0,operator,frame,(recipe,recipe))
    else:
        current=provider.day_candidate_snapshot(0,operator,frame,(recipe,recipe))
        assert len(current.reference_domains['CPlanet'].values)==500
        assert current.reference_domains['CPlanet'].complete is complete
    provider.client.enumerate_native_references.assert_called_once()
    options=provider.client.enumerate_native_references.call_args.kwargs
    assert options['frozen'] and options['authorization']=='read_only'
    assert options['time_budget_us']==2_000_000
    assert len(list(tmp_path.glob('candidate-snapshot-*/candidate-domain-*-completed.json')))==1
    provider.client.submit_recovered_command.assert_not_called()


def test_watch_forwards_qualified_selector_and_registers_without_layout_gate(tmp_path,monkeypatch):
    document,compiled,recipe,snapshot,ctx,frontier,context,_ = plan_fixture()
    v = Validator.__new__(Validator)
    v.sdk,v.catalog,v.context = document,compiled,context
    v.store = NativeCapabilityStore(tmp_path/'store.sqlite',ctx)
    v.store.put_recipe(recipe)
    v.args = SimpleNamespace(country=0,candidates=4)
    v.watch_frontier = frontier
    v.watch_cache,v.watch_domains,v.watch_search = {},{},{}
    v.watch_facts,v.knowledge = World(),None
    v.provider = Mock();v.provider.world.query_metrics={}
    v.provider.actor_binding.return_value='command_parameter'
    v.provider.actor_types.return_value=()
    v.provider.submission_gap.return_value=None
    v.watch_runner=Mock();v.watch_runner.intent_allowed.return_value=True
    v.learn_validated_recipe=Mock(return_value={'status':'recipe_recovered'})
    v.client=Mock(request_diagnostics=[])
    v.watch_operator=Mock()
    frame=dict(world_identity=99,instance_id=8,game_date=130,post_invocations=0,paused=True)
    observed = []
    def check_witness(world,candidate,*,parameter_witness=None):
        assert parameter_witness is not None
        assert parameter_witness[1] is snapshot
        verify_invocation_witness(candidate,*parameter_witness)
        observed.append(candidate.candidate_id)
        return {}
    monkeypatch.setattr('headless_validation.ownership_and_snapshot',check_witness)
    monkeypatch.setattr('headless_validation.effect_already_satisfied',lambda *args:False)
    plan = v.plan_watch({'command_name':recipe.command},tmp_path,0,
        inputs=dict(frame=frame,snapshot=snapshot,learning_snapshot=snapshot))
    assert len(plan.requests)==2
    assert all(r['constructor']==recipe.constructor_transport() for r in plan.requests)
    responses = tuple(typed_result(document,recipe,r['bindings']).model_copy(
        update={'candidate_identity':r['candidate_identity']}) for r in plan.requests)
    finished = v.complete_watch(plan,responses)
    assert finished['assessment']['status']=='native_valid'
    assert finished['candidate'].construction_source=='native_typed_constructor'
    assert len(v.store.contracts())==1
    assert len(observed)==2  # No second traversal for the selected result.
    v.client.submit_recovered_command.assert_not_called()
