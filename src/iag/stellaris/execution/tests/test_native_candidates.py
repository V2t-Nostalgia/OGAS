from dataclasses import replace

import pytest

from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot,
    CommandRecipe,
    NativeCandidateService,
    NativeTupleDomain,
    NativeValueDomain,
    RecipeConstraint,
    RecipeEvidence,
    RecipeField,
    RecipeHop,
    candidate_domain_fingerprint,
    compile_reference_recipe,
    native_candidate_bindings,
    sdk_value_domains,
    verify_candidate_witness,
)
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.tests.test_native_relation_graph import (
    batch,
    collection,
    field,
    graph,
    unsigned,
)

EVIDENCE = RecipeEvidence(source='isvalid_static', references=('fixture:relation.asm#100',))


def research_domain(identity, kind, refs, *, tick=None, complete=True):
    from iag.stellaris.execution.native_object_state import NativeReferenceDomain
    scanned = 1 + max((ref & 0xffffff for ref in refs),default=0)
    return NativeReferenceDomain(schema='ogas.native_reference_domain.v1',native_type=kind,reference=0,
        operation='enumerate',accessor='-',output_mode='hash',sdk_fingerprint=identity.sdk,database_rva=1234,
        slot_count=scanned if complete else scanned+1,scanned_slots=scanned,references=tuple(refs),
        complete=complete,stop_reason='complete' if complete else 'time_budget',submitted=False,elapsed_ns=10,
        world_identity=identity.world,instance_id=identity.instance,game_date_before=identity.date,
        game_date_after=identity.date,tick=tick or identity.tick,actor_country_id=0,
        frozen_date_required=True,authorization='read_only')


def test_research_fallback_keeps_source_frames_and_no_global_reference_prefix():
    g = fixture_graph()
    command = {'token_name':'proofless_command','fields':[
        {'name':'country','kind':'ref','ref':'CCountry'},
        {'name':'object','kind':'ref','ref':'CColony'},
        {'name':'flag','kind':'bool'}]}
    domains = {'CCountry':research_domain(g.identity,'CCountry',(0,)),
        'CColony':research_domain(g.identity,'CColony',tuple(0x1000000+i for i in range(300)),tick=g.identity.tick+1)}
    service = NativeCandidateService(lambda _:None)
    state, found = {}, set()
    for _ in range(10):
        page = service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,
            budget=64,search_state=state)
        found.update((v['object'],v['flag']) for v in page['tuples'])
        assert page['sources']['country']['tick'] != page['sources']['object']['tick']
        assert page['relation_status']=='relation_unknown' and page['domain_complete'] is False
        if not page['search_truncated']:
            break
    assert len(found)==600
    assert (0x1000000+299,True) in found
    assert all(value['country']==0 for value in page['tuples'])
    assert state['fallback_offset']==0
    with pytest.raises(ValueError,match='available recipe'):
        service.research_candidates(command,0,g.identity,domains,templated_exhausted=False)
    resolved = recipe_for_graph(g,command=command['token_name'])
    with pytest.raises(ValueError,match='available recipe'):
        NativeCandidateService(lambda _:resolved).research_candidates(
            command,0,g.identity,domains,templated_exhausted=True)
    wrong = dict(domains,CColony=domains['CColony'].model_copy(update={'instance_id':g.identity.instance+1}))
    with pytest.raises(ValueError,match='frozen invocation'):
        service.research_candidates(command,0,g.identity,wrong,templated_exhausted=True)


def test_research_empty_partial_or_unrecovered_domain_never_proves_gameplay_absence():
    g = fixture_graph()
    command = {'token_name':'proofless_command','fields':[{'name':'object','kind':'ref','ref':'CColony'}]}
    service = NativeCandidateService(lambda _:None)
    for domains in ({}, {'CColony':research_domain(g.identity,'CColony',(),complete=False)},
                    {'CColony':research_domain(g.identity,'CColony',())}):
        page = service.research_candidates(command,0,g.identity,domains,templated_exhausted=True)
        assert not page['tuples'] and page['gaps']
        assert page['domain_status']=='instantiation_gap:relation_unknown'
        assert not page['domain_complete']


def test_fallback_search_position_is_not_reset_at_a_4096_global_prefix():
    from iag.stellaris.execution.native_candidates import relation_unknown_fallback
    page = relation_unknown_fallback([[(0,(i,)) for i in range(4100)]],templated_exhausted=True,
        assess=lambda _:None,candidate_limit=1,search_limit=1,search_offset=4096)
    assert page['tuples']==[(0,(4096,))]
    assert page['next_search_offset']==4097


def scoped_domain(identity):
    from iag.stellaris.execution.native_object_state import NativeScopedDomain
    return NativeScopedDomain(schema='ogas.native_scoped_domain.v1',native_type='scoped_command',
        command_class='CScopedCommand',reference=0,operation='scoped_ids',accessor='member',storage_kind='u32',
        output_mode='hash',sdk_fingerprint=identity.sdk,country_field_offset=32,field_offset=36,lookup_rva=321,
        member_type='CScopedFixture',member_count=2,scanned_members=2,lookup_calls=2,
        values=(0xfe000123,60000),complete=True,stop_reason='complete',submitted=False,elapsed_ns=5,
        world_identity=identity.world,instance_id=identity.instance,game_date_before=identity.date,
        game_date_after=identity.date,tick=identity.tick+1,actor_country_id=0,frozen_date_required=True,
        authorization='read_only')


def test_scoped_parameters_consume_current_native_lookup_with_exact_field_and_country():
    g=fixture_graph()
    command={'token_name':'scoped_command','class':'CScopedCommand','fields':[
        {'name':'member','kind':'u32','linux_off':36},
        {'name':'scope','kind':'ref','ref':'CCountry','linux_off':32}]}
    domains={'CCountry':research_domain(g.identity,'CCountry',(0,))}
    scoped=scoped_domain(g.identity)
    service=NativeCandidateService(lambda _:None)
    page=service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,
        scoped_domains={'member':scoped})
    assert page['tuples']==({'member':0xfe000123,'scope':0},{'member':60000,'scope':0})
    assert page['sources']['member']['tick']==g.identity.tick+1
    assert page['sources']['member']['source']=='current_native_scoped_lookup'
    assert page['relation_status']=='relation_unknown' and not page['domain_complete']
    for updates in ({'instance_id':9},{'actor_country_id':3},{'game_date_before':1},
                    {'command_class':'Other'},{'country_field_offset':20},{'accessor':'wrong'},
                    {'field_offset':20},{'sdk_fingerprint':'e'*64}):
        with pytest.raises(ValueError,match='SDK Country/field'):
            service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,
                scoped_domains={'member':scoped.model_copy(update=updates)})
    command['fields'][0]['scalar_candidates']=[60000]
    page=service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,
        scoped_domains={'member':scoped})
    assert page['tuples']==({'member':60000,'scope':0},)


def test_scoped_incomplete_or_unmatched_source_never_proves_a_gameplay_empty_domain():
    from iag.stellaris.execution.native_object_state import NativeScopedDomain
    g=fixture_graph()
    source=scoped_domain(g.identity)
    payload=source.model_dump(mode='json',by_alias=True)
    for changes in ({'values':[1,1]},{'reference':1},{'scanned_members':1},
                    {'stop_reason':'member_lookup_unresolved'}, {'values':[0x100000000]}):
        with pytest.raises(ValueError):
            NativeScopedDomain.model_validate_json(__import__('json').dumps(payload|changes))
    partial=NativeScopedDomain.model_validate_json(__import__('json').dumps(payload|{
        'member_count':300,'scanned_members':256,'lookup_calls':0,'values':[],'complete':False,
        'stop_reason':'scan_or_response_or_time_budget'}))
    command={'token_name':'scoped_command','class':'CScopedCommand','fields':[
        {'name':'scope','kind':'ref','ref':'CCountry','offset':32},
        {'name':'member','kind':'u32','offset':36}]}
    page=NativeCandidateService(lambda _:None).research_candidates(command,0,g.identity,
        {'CCountry':research_domain(g.identity,'CCountry',(0,))},templated_exhausted=True,
        scoped_domains={'member':partial})
    assert not page['tuples'] and page['gaps'] and not page['domain_complete']


def test_recovered_storage_codec_preserves_definition_semantics_and_original_sdk():
    from iag.stellaris.execution.native_sdk import catalog_fingerprint, recovered_command_metadata
    document={'platform':'linux-x86_64','commands':[{'token_name':None,'token':0,'fields':[
        {'name':'definition','kind':'string','indirect':True,'linux_off':32,'definition_type':'CJobType',
         'confidence':'direct_dataflow','writer':'CWriter::Write(int, CString const&, bool)'}]}]}
    before=catalog_fingerprint(document)
    meta=recovered_command_metadata(document,'token_0_0')
    assert meta['population_fields'][0]['kind']=='definition_pointer'
    assert meta['population_fields'][0]['serialized_kind']=='string'
    assert document['commands'][0]['fields'][0]['kind']=='string'
    assert before==catalog_fingerprint(document)


def test_producer_text_is_an_explicit_caller_input_not_a_definition_or_name_guess():
    from iag.stellaris.execution.native_sdk import caller_text_evidence
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    g=fixture_graph()
    text={'name':'user_text','kind':'native_text_value','native_type':'CPersistentName',
          'native_copy_parameter_evidence':[{'constructor_rva':123,'parameter_index':1,'assignment_rva':456}]}
    command={'token_name':'text_command','fields':[{'name':'country','kind':'ref','ref':'CCountry'},text]}
    recipe=compile_reference_recipe(command,RelationSchema.from_evidence(schema()),actor_field='country',relations={})
    assert recipe.fields[1].source=='caller' and not recipe.unresolved
    assert not caller_text_evidence({'name':'name','kind':'string'},command)
    assert not caller_text_evidence(dict(text,indirect=True,definition_type='CJobType'),command)
    # A genuinely unrepresented relation makes this an acquisition-only fallback.
    unresolved=recipe.model_copy(update={'fields':(),'unresolved':('fixture_relation_unknown',)})
    service=NativeCandidateService(lambda _:unresolved)
    domains={'CCountry':research_domain(g.identity,'CCountry',(0,))}
    missing=service.research_candidates(command,0,g.identity,domains,templated_exhausted=True)
    assert 'caller_value_required:user_text' in missing['gaps'] and not missing['tuples']
    page=service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,
        caller_values={'user_text':'Explicit research intent'})
    assert page['tuples']==({'country':0,'user_text':'Explicit research intent'},)
    assert page['sources']['user_text']['source']=='explicit_caller_value'
    assert page['relation_status']=='relation_unknown'
    for bad in ({'invented':'text'},{'user_text':'\0'},{'user_text':'x'*513}):
        with pytest.raises(ValueError,match='Caller'):
            service.research_candidates(command,0,g.identity,domains,templated_exhausted=True,caller_values=bad)


def fixture_graph(*, second_empty=False, second_missing=False):
    return graph(batch([
        ('CCountry',0,collection(100,[0xaa000007,0xbb000008]),{}),
        ('CColony',0xaa000007,collection(101,[0xcc000009])+field(102,unsigned(0)),{}),
        ('CColony',0xbb000008,(b'' if second_missing else collection(101,[] if second_empty else [0xdd00000a]))
                            +field(102,unsigned(0)),{}),
    ]))


def recipe_for_graph(g, *, command='fixture_command', version=1, extra=()):
    return CommandRecipe(command=command, build=g.identity.build, sdk=g.identity.sdk,
        relation_schema_sha256=g.identity.schema_sha256, version=version, fields=(
            RecipeField(name='country', native_type='CCountry', storage_kind='ref', role='actor', source='actor'),
            RecipeField(name='colony', native_type='CColony', storage_kind='ref', role='owned', source='relation',
                constraints=(RecipeConstraint(anchor='$actor', evidence=(EVIDENCE,),
                    hops=(RecipeHop(owner_class='CCountry',token_path=(100,),element_class='CColony'),)),)),
            RecipeField(name='district', native_type='CDistrict', storage_kind='ref', role='member_of', source='relation',
                constraints=(RecipeConstraint(anchor='colony', evidence=(EVIDENCE,),
                    hops=(RecipeHop(owner_class='CColony',token_path=(101,),element_class='CDistrict'),)),)),
        )+extra)


def test_supplied_tuple_rebinds_through_the_same_witness_service_not_a_new_domain():
    from iag.stellaris.execution.native_runtime import NativeProbeBinding as B
    g=fixture_graph();snapshot=CandidateSnapshot(g);recipe=recipe_for_graph(g)
    service=NativeCandidateService(lambda _:recipe)
    bindings=(B(field='country',storage_kind='ref',reference_type='CCountry',value=0),
        B(field='colony',storage_kind='ref',reference_type='CColony',value=0xbb000008),
        B(field='district',storage_kind='ref',reference_type='CDistrict',value=0xdd00000a))
    exact=service.witness_for_bindings(recipe.command,0,snapshot,bindings)
    assert verify_candidate_witness(exact,recipe,snapshot)
    assert native_candidate_bindings(exact,recipe,snapshot)==bindings
    for invalid in (bindings[:-1],(*bindings[:2],bindings[2].model_copy(update={'value':0xcc000009})),
                    (*bindings[:2],bindings[2].model_copy(update={'value':0xee00000a})),
                    (*bindings[:2],bindings[2].model_copy(update={'reference_type':'CColony'}))):
        with pytest.raises(ValueError,match='fields|type|witness'):
            service.witness_for_bindings(recipe.command,0,snapshot,invalid)
    changed=CandidateSnapshot(fixture_graph(second_missing=True))
    with pytest.raises(ValueError,match='domain_incomplete'):
        service.witness_for_bindings(recipe.command,0,changed,bindings)
    with pytest.raises(ValueError,match='actor differs'):
        service.witness_for_bindings(recipe.command,1,snapshot,bindings)


def test_reference_check_consumes_the_bound_graph_without_raw_relation_reads():
    from iag.stellaris.execution.native_world import ReadOnlyWorld
    g=fixture_graph();snapshot=CandidateSnapshot(g);recipe=recipe_for_graph(g)
    candidate=NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,snapshot).candidates[0]
    bindings=native_candidate_bindings(candidate,recipe,snapshot)
    world=ReadOnlyWorld.__new__(ReadOnlyWorld)
    from iag.stellaris.execution.native_world_layout import LAYOUT_452
    world.layout = LAYOUT_452
    world.sdk={'commands':[{'class':'CFixture','token_name':recipe.command}]}
    world.reference_parameter_controls=lambda _:{}

    def forbidden(*args,**kwargs):
        raise AssertionError('Current relation checks must use their captured NRG witness')

    for name in ('object','read','u32','u64','refresh','reference_role_candidates',
                 'definition_context_candidates','country_colonies'):
        setattr(world,name,forbidden)
    proof=(recipe,snapshot,candidate)
    world.check_reference_parameters('CFixture',bindings,parameter_witness=proof)
    with pytest.raises(ValueError,match='invocation bindings'):
        world.check_reference_parameters('CFixture',(*bindings[:2],bindings[2].model_copy(update={'value':0xdd00000a})),
            parameter_witness=proof)
    changed=replace(g,identity=replace(g.identity,tick=g.identity.tick+1))
    with pytest.raises(ValueError,match='witness is stale'):
        world.check_reference_parameters('CFixture',bindings,
            parameter_witness=(recipe,CandidateSnapshot(changed),candidate))


def test_native_enumerator_rows_remain_correlated_and_use_the_same_candidate_service():
    g = fixture_graph()
    source = 'fixture:native_building_producer'
    evidence = RecipeEvidence(source='producer_attestation', references=(source,))
    recipe = CommandRecipe(command='fixture_native_domain', build=g.identity.build, sdk=g.identity.sdk,
        relation_schema_sha256=g.identity.schema_sha256, version=1, native_tuple_source=source,
        fields=(RecipeField(name='country', native_type='CCountry', storage_kind='ref',
                            role='actor', source='actor'),
                RecipeField(name='colony', native_type='CColony', storage_kind='ref',
                            role='owned', source='native_enumerator', evidence=(evidence,)),
                RecipeField(name='district', native_type='CDistrict', storage_kind='ref',
                            role='member_of', source='native_enumerator', evidence=(evidence,)),
                RecipeField(name='definition', native_type='CBuildingType', storage_kind='definition_pointer',
                            role='unconstrained', source='native_enumerator', evidence=(evidence,))))
    domain = NativeTupleDomain(g.identity, ('country','colony','district','definition'), (
        (g.actor,NativeNode('CColony',0xaa000007),NativeNode('CDistrict',0xcc000009),'building_a'),
        (g.actor,NativeNode('CColony',0xbb000008),NativeNode('CDistrict',0xdd00000a),'building_b'),
    ), True, source, 'e'*64)
    snapshot = CandidateSnapshot(g, native_tuples=domain)
    service = NativeCandidateService(lambda _:recipe)
    first = service.candidates(recipe.command,0,snapshot,budget=1)
    second = service.candidates(recipe.command,0,snapshot,budget=1,cursor=first.next_cursor)
    assert not first.exhausted and second.exhausted
    assert [tuple(c.values[name] for name in domain.fields) for c in first.candidates+second.candidates] == list(domain.rows)
    assert all(verify_candidate_witness(c,recipe,snapshot) for c in first.candidates+second.candidates)
    # Independently valid field values must not form a fabricated cross-row tuple.
    hybrid = replace(first.candidates[0], values=dict(first.candidates[0].values, definition='building_b'))
    assert not verify_candidate_witness(hybrid,recipe,snapshot)
    other_witness = dict(first.candidates[0].witnesses, definition=second.candidates[0].witnesses['definition'])
    assert not verify_candidate_witness(replace(first.candidates[0],witnesses=other_witness),recipe,snapshot)
    changed = replace(g, identity=replace(g.identity,tick=g.identity.tick+1))
    with pytest.raises(ValueError,match='crossed the graph'):
        CandidateSnapshot(changed,native_tuples=domain)
    newer = CandidateSnapshot(changed,native_tuples=replace(domain,snapshot=changed.identity))
    assert not verify_candidate_witness(first.candidates[0],recipe,newer)
    partial = CandidateSnapshot(g,native_tuples=replace(domain,rows=(),complete=False))
    assert service.candidates(recipe.command,0,partial).status == 'instantiation_gap:domain_incomplete'
    assert candidate_domain_fingerprint(recipe,0,partial) is None
    empty = CandidateSnapshot(g,native_tuples=replace(domain,rows=()))
    assert service.candidates(recipe.command,0,empty).status == 'domain_empty'
    assert service.candidates(recipe.command,0,CandidateSnapshot(g)).gaps == ('native_tuple_domain_missing_or_mismatched',)
    with pytest.raises(ValueError,match='whole-tuple enumerator'):
        CommandRecipe.model_validate_json(recipe.model_copy(update={'native_tuple_source':'different'}).model_dump_json())


def test_existing_recipe_serialization_does_not_acquire_a_new_hash_field():
    import hashlib
    import json

    recipe = recipe_for_graph(fixture_graph())
    body = recipe.model_dump(mode='json')
    assert 'native_tuple_source' not in body
    assert recipe.sha256 == hashlib.sha256(json.dumps(body,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    assert CommandRecipe.model_validate_json(recipe.model_dump_json()).sha256 == recipe.sha256


def test_relation_join_is_complete_without_unrelated_cartesian_pairs():
    g = fixture_graph()
    recipe = recipe_for_graph(g)
    service = NativeCandidateService(lambda _:recipe)
    snapshot = CandidateSnapshot(g)
    first = service.candidates(recipe.command, 0, snapshot, budget=1)
    second = service.candidates(recipe.command, 0, snapshot, budget=1, cursor=first.next_cursor)
    assert not first.exhausted and second.exhausted and second.next_cursor is None
    candidates = first.candidates + second.candidates
    assert [(c.values['colony'].reference,c.values['district'].reference) for c in candidates] == [
        (0xaa000007,0xcc000009),(0xbb000008,0xdd00000a)]
    assert all(verify_candidate_witness(c,recipe,snapshot) for c in candidates)
    for c in candidates:
        assert c.provenance['district'] == (EVIDENCE,)
        assert c.witnesses['district'].paths[0][0].source == c.values['colony']
        with pytest.raises(TypeError):
            c.values['colony'] = NativeNode('CColony',1)
        bindings = native_candidate_bindings(c,recipe,snapshot)
        assert {b.field:b.value for b in bindings} == {name:node.reference for name,node in c.values.items()}


def test_other_actor_generation_tick_recipe_and_changed_values_invalidate():
    g = fixture_graph()
    recipe = recipe_for_graph(g)
    service = NativeCandidateService(lambda _:recipe)
    snapshot = CandidateSnapshot(g)
    page = service.candidates(recipe.command,0,snapshot,budget=1)
    c = page.candidates[0]
    wrong = replace(c, values=dict(c.values,colony=NativeNode('CColony',0xbb000008)))
    assert not verify_candidate_witness(wrong,recipe,snapshot)
    changed = CandidateSnapshot(replace(g,identity=replace(g.identity,tick=g.identity.tick+1)))
    assert not verify_candidate_witness(c,recipe,changed)
    assert not verify_candidate_witness(c,recipe.model_copy(update={'version':2}),snapshot)
    with pytest.raises(ValueError,match='Stale candidate cursor'):
        service.candidates(recipe.command,0,changed,cursor=page.next_cursor)
    with pytest.raises(ValueError,match='actor differs'):
        service.candidates(recipe.command,1,snapshot)
    with pytest.raises(ValueError,match='witness is stale'):
        native_candidate_bindings(c,recipe,changed)


def test_continuation_rebuilds_witnesses_and_only_preserves_unchanged_complete_domain_position():
    g = fixture_graph()
    recipe = recipe_for_graph(g)
    service = NativeCandidateService(lambda _:recipe)
    snapshot = CandidateSnapshot(g)
    first = service.candidates(recipe.command,0,snapshot,budget=1)
    digest = candidate_domain_fingerprint(recipe,0,snapshot)
    changed = CandidateSnapshot(replace(g,identity=replace(g.identity,tick=g.identity.tick+1)))
    with pytest.raises(ValueError,match='Stale candidate cursor'):
        service.candidates(recipe.command,0,changed,cursor=first.next_cursor)
    position = service.continuation_cursor(recipe.command,0,changed,offset=1,domain_sha256=digest)
    second = service.candidates(recipe.command,0,changed,cursor=position)
    assert len(second.candidates)==1 and second.candidates[0].snapshot==changed.graph.identity
    assert verify_candidate_witness(second.candidates[0],recipe,changed)
    assert not verify_candidate_witness(first.candidates[0],recipe,changed)
    for other in (CandidateSnapshot(fixture_graph(second_empty=True)),
                  CandidateSnapshot(fixture_graph(second_missing=True)),
                  CandidateSnapshot(replace(g,identity=replace(g.identity,world=999))),
                  CandidateSnapshot(replace(g,identity=replace(g.identity,instance=999)))):
        with pytest.raises(ValueError,match='domain changed or is incomplete'):
            service.continuation_cursor(recipe.command,0,other,offset=1,domain_sha256=digest)


def test_missing_or_partial_relations_never_prove_domain_empty():
    g = fixture_graph(second_missing=True)
    recipe = recipe_for_graph(g)
    page = NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,CandidateSnapshot(g))
    assert len(page.candidates)==1 and page.gaps
    assert verify_candidate_witness(page.candidates[0],recipe,CandidateSnapshot(g))
    missing = graph(batch([('CCountry',0,collection(109,[]),{})]))
    empty = graph(batch([('CCountry',0,collection(100,[]),{})]))
    service = NativeCandidateService(lambda _:recipe)
    assert service.candidates(recipe.command,0,CandidateSnapshot(missing)).status == 'instantiation_gap:domain_incomplete'
    assert service.candidates(recipe.command,0,CandidateSnapshot(empty)).status == 'domain_empty'
    assert service.candidates(recipe.command,0,CandidateSnapshot(fixture_graph(second_empty=True))).gaps == ()


def test_recipe_missing_and_unresolved_are_explicit_not_products():
    g = fixture_graph()
    page = NativeCandidateService(lambda _:None).candidates('fixture_command',0,CandidateSnapshot(g))
    assert page.status == 'instantiation_gap:recipe_missing' and not page.candidates
    recipe = recipe_for_graph(g).model_copy(update={'unresolved':('accessor_comparison_not_recovered',)})
    page = NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,CandidateSnapshot(g))
    assert page.status == 'instantiation_gap:recipe_unresolved'


def test_explicit_sdk_and_caller_values_are_bound_without_historical_refs():
    g = fixture_graph()
    extra = (RecipeField(name='enabled',storage_kind='bool',role='unconstrained',source='sdk_value',evidence=(EVIDENCE,)),
             RecipeField(name='text',storage_kind='native_text_value',role='unconstrained',source='caller',evidence=(EVIDENCE,)))
    recipe = recipe_for_graph(g,extra=extra)
    domain = NativeValueDomain(g.identity,(False,True),True,'sdk_intrinsic_bool','e'*64)
    snapshot = CandidateSnapshot(g,{'enabled':domain})
    service = NativeCandidateService(lambda _:recipe)
    assert not service.candidates(recipe.command,0,snapshot).candidates
    caller = {'text':'new caller value'}
    page = service.candidates(recipe.command,0,snapshot,caller_values=caller)
    assert len(page.candidates)==4
    assert all(verify_candidate_witness(c,recipe,snapshot,caller_values=caller) for c in page.candidates)
    assert not verify_candidate_witness(page.candidates[0],recipe,snapshot,caller_values={'text':'different'})
    with pytest.raises(ValueError,match='crossed the graph'):
        CandidateSnapshot(g,{'enabled':replace(domain,snapshot=replace(g.identity,tick=0))})
    changed = CandidateSnapshot(g,{'enabled':replace(domain,values=(True,))})
    assert not verify_candidate_witness(page.candidates[0],recipe,changed,caller_values=caller)


def test_truncated_native_enumerator_is_not_waiting_and_invalid_types_are_not_tuples():
    g = fixture_graph()
    extra = (RecipeField(name='enabled',storage_kind='bool',role='unconstrained',source='native_enumerator',evidence=(EVIDENCE,)),)
    recipe = recipe_for_graph(g,extra=extra)
    service = NativeCandidateService(lambda _:recipe)
    for values in ((),(123,)):
        snapshot = CandidateSnapshot(g,{'enabled':NativeValueDomain(g.identity,values,False,'native_query','e'*64)})
        page = service.candidates(recipe.command,0,snapshot)
        assert page.status == 'instantiation_gap:domain_incomplete' and not page.candidates


def test_recipe_rejects_ignored_constraints_cycles_and_array_guesses():
    recipe = recipe_for_graph(fixture_graph())
    body = recipe.model_dump(mode='json')
    body['fields'][1]['source']='native_enumerator'
    body['fields'][1]['evidence']=[EVIDENCE.model_dump(mode='json')]
    with pytest.raises(ValueError,match='ignore relation constraints'):
        CommandRecipe.model_validate_json(__import__('json').dumps(body))
    body=recipe.model_dump(mode='json')
    body['fields'][1]['constraints'][0]['anchor']='colony'
    body['fields'][1]['constraints'][0]['hops'][0]['owner_class']='CColony'
    with pytest.raises(ValueError,match='Cyclic'):
        CommandRecipe.model_validate_json(__import__('json').dumps(body))
    body=recipe.model_dump(mode='json')
    body['fields'][2]['constraints'][0]['anchor']='$actor'
    body['fields'][2]['constraints'][0]['hops']=[
        dict(owner_class='CCountry',token_path=[100],element_class='CColony'),
        dict(owner_class='CColony',token_path=[101],element_class='CDistrict')]
    with pytest.raises(ValueError,match='Unrelated object fields'):
        CommandRecipe.model_validate_json(__import__('json').dumps(body))


def test_recipes_are_append_only_in_existing_capability_store_and_identity_does_not_change(tmp_path):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
    from iag.stellaris.execution.tests.test_native_capabilities import candidate
    c = candidate()
    store = NativeCapabilityStore(tmp_path/'shared.sqlite',c.context)
    g = fixture_graph()
    g = replace(g, identity=replace(g.identity,build=c.context.build_id,sdk=c.context.sdk_fingerprint))
    recipe = recipe_for_graph(g,command=c.command_name)
    service = NativeCandidateService(store.recipe)
    assert service.candidates(c.command_name,0,CandidateSnapshot(g)).status.endswith('recipe_missing')
    store.put_recipe(recipe)
    assert store.recipe(c.command_name)==recipe
    assert len(service.candidates(c.command_name,0,CandidateSnapshot(g)).candidates)==2
    store.put_recipe(recipe)
    second = recipe.model_copy(update={'version':2,'unresolved':('new evidence requires re-evaluation',)})
    store.put_recipe(second)
    assert store.recipe(c.command_name)==second and store.recipe(c.command_name,version=1)==recipe
    assert recipe.contract_id == NativeCapabilityStore.contract_identity(c) == second.contract_id
    assert service.candidates(c.command_name,0,CandidateSnapshot(g)).status.endswith('recipe_unresolved')
    with pytest.raises(ValueError,match='overwrite'):
        store.put_recipe(second.model_copy(update={'unresolved':()}))


def test_compiler_binds_exact_field_types_without_command_names_or_default_ownership():
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    recovered = RelationSchema.from_evidence(schema())
    original = recipe_for_graph(fixture_graph())
    command = {'token_name':'a_new_command','fields':[
        {'name':f.name,'kind':f.storage_kind,'ref':f.native_type} for f in original.fields]}
    relations = {f.name:(f.role,f.constraints) for f in original.fields if f.source=='relation'}
    compiled = compile_reference_recipe(command,recovered,actor_field='country',relations=relations)
    assert compiled.fields == original.fields and not compiled.unresolved
    missing = compile_reference_recipe(command,recovered,actor_field='country',relations={})
    assert missing.unresolved and not missing.fields
    assert all('field_source_unrecovered' in gap for gap in missing.unresolved)


def test_sdk_and_field_bound_producer_domains_are_consumed_without_claiming_exhaustiveness():
    g = fixture_graph()
    recipe = recipe_for_graph(g,extra=(
        RecipeField(name='mode',storage_kind='i32',role='unconstrained',source='sdk_value',evidence=(EVIDENCE,)),
        RecipeField(name='enabled',storage_kind='bool',role='unconstrained',source='sdk_value',evidence=(EVIDENCE,)),
        RecipeField(name='date',storage_kind='game_date32',role='unconstrained',source='sdk_value',evidence=(EVIDENCE,))))
    mode = {'name':'mode','kind':'i32','callsite_parameter_evidence':[
        {'literal':{'value':7},'dereferenced':False},
        {'literal':{'value':-2},'dereferenced':False},
        {'literal':{'value':True},'dereferenced':False},
        {'literal':{'value':4096},'dereferenced':True},
        {'literal':{'value':1<<40},'dereferenced':False}], 'scalar_candidates':[{'value':7},{'value':9}]}
    command = {'token_name':recipe.command,'fields':[mode,{'name':'enabled','kind':'bool'},
        {'name':'date','kind':'game_date32'}]}
    domains = sdk_value_domains(recipe,command,g.identity)
    assert domains['mode'].values == (7,-2,9) and not domains['mode'].complete
    assert domains['enabled'].values == (False,True) and domains['enabled'].complete
    assert domains['date'].values == (g.identity.date,)
    snapshot = CandidateSnapshot(g,domains)
    page = NativeCandidateService(lambda _:recipe).candidates(recipe.command,0,snapshot)
    assert len(page.candidates) == 12 and page.gaps == ('domain_incomplete:mode',)
    assert {c.values['mode'] for c in page.candidates} == {7,-2,9}
    assert all(verify_candidate_witness(c,recipe,snapshot) for c in page.candidates)
    # A position in these exact observed scalar values may continue, while the
    # missing exhaustive domain remains a gap and never becomes native validity.
    assert candidate_domain_fingerprint(recipe,0,snapshot)
    changed = dict(command,fields=[dict(mode,callsite_parameter_evidence=[]),*command['fields'][1:]])
    assert sdk_value_domains(recipe,changed,g.identity)['mode'].sha256 != domains['mode'].sha256
    with pytest.raises(ValueError,match='exact SDK field'):
        sdk_value_domains(recipe,dict(command,fields=[dict(mode,kind='u32'),*command['fields'][1:]]),g.identity)


@pytest.mark.parametrize('fields, expected', [
    ([{'name':None,'kind':'u32'}], ('field_identity_unrecovered:0',)),
    ([{'name':'','kind':'ref','ref':'CCountry'}], ('field_identity_unrecovered:0',)),
    ([{'name':'same','kind':'bool'},{'name':'same','kind':'u32'}],
     ('field_identity_ambiguous:0:same','field_identity_ambiguous:1:same')),
])
def test_unrecovered_field_names_are_recipe_gaps_not_unresolved_actor_identity(fields, expected):
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    recipe = compile_reference_recipe({'token_name':'unknown_fields','fields':fields},
        RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    assert recipe.unresolved == expected and recipe.fields == ()


def test_unnamed_token_uses_existing_catalog_identity_without_mutating_sdk_or_inventing_semantics():
    from iag.stellaris.execution.native_sdk import catalog_fingerprint, recovered_command_metadata
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    sdk = {'commands':[{'token_name':None,'token':0,'fields':[{'name':'flag','kind':'bool'}]}]}
    fingerprint = catalog_fingerprint(sdk)
    metadata = recovered_command_metadata(sdk,'token_0_0')
    recipe = compile_reference_recipe(metadata,RelationSchema.from_evidence(schema()),actor_field=None,relations={})
    assert recipe.command == 'token_0_0' and not recipe.unresolved
    assert sdk['commands'][0]['token_name'] is None and catalog_fingerprint(sdk) == fingerprint
    with pytest.raises(ValueError,match='identity'):
        recovered_command_metadata(sdk,'invented_name')


def test_validation_controls_intersect_scalar_sources_and_cannot_enable_bypass():
    g = fixture_graph()
    recipe = recipe_for_graph(g,extra=(RecipeField(name='force',storage_kind='bool',role='unconstrained',
                                                 source='sdk_value',evidence=(EVIDENCE,)),))
    command = {'token_name':recipe.command,'fields':[{'name':'force','kind':'bool'}]}
    control = {'force':{'kind':'bool','value':0,'source':'exact native predicate branch','rva':123}}
    domains = sdk_value_domains(recipe,command,g.identity,controls=control)
    assert domains['force'].values == (False,)
    command['fields'][0]['scalar_candidates'] = [{'value':1}]
    assert sdk_value_domains(recipe,command,g.identity,controls=control)['force'].values == ()
    with pytest.raises(ValueError,match='differs'):
        sdk_value_domains(recipe,command,g.identity,controls={'force':dict(control['force'],kind='i32')})


def test_compiler_retains_scalar_producer_sources_in_the_shared_recipe():
    from iag.stellaris.execution.native_relation_graph import RelationSchema
    from iag.stellaris.execution.tests.test_native_relation_graph import schema
    recovered = RelationSchema.from_evidence(schema())
    command = {'token_name':'literal_command','fields':[
        {'name':'country','kind':'ref','ref':'CCountry'},
        {'name':'mode','kind':'i32','callsite_parameter_evidence':[{'literal':{'value':3},'dereferenced':False}]},
        {'name':'enabled','kind':'bool'}]}
    recipe = compile_reference_recipe(command,recovered,actor_field='country',relations={})
    assert not recipe.unresolved and len(recipe.fields) == 3
    assert recipe.fields[1].evidence[0].support == 1
    assert all(f.source == 'sdk_value' for f in recipe.fields[1:])
    domains = sdk_value_domains(recipe,command,fixture_graph().identity)
    assert domains['mode'].values == (3,) and not domains['mode'].complete
