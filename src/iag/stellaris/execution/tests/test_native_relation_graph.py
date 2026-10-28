import ast
import hashlib
import inspect
import json
import struct
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import native_relation_graph as module
from iag.stellaris.execution.native_object_state import NativeMemberDecoder, NativeObjectBatch
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.native_relation_graph import (
    NativeNode, NativeRelationGraph, RelationGraphError, RelationSchema,
    capture_native_relation_graph,
)


SDK = {'commands': [], 'token_name_source': 'unrecovered'}
FINGERPRINT = catalog_fingerprint(SDK)
WORDS = lambda *args: struct.pack('<'+'H'*len(args), *args)


def unsigned(ref):
    return WORDS(0x14)+struct.pack('<I', ref)


def field(token, value):
    return WORDS(token, 1)+value


def collection(token, refs):
    return field(token, WORDS(3)+b''.join(unsigned(ref) for ref in refs)+WORDS(4))


def schema(*extra):
    rows = [('CCountry', [100], 'CColony', 'list'), ('CColony', [101], 'CDistrict', 'list'),
            ('CColony', [102], 'CCountry', 'single'), *extra]
    report = dict(schema_version='iag.native_relation_schema.v1', build_id='a'*40,
        sdk_fingerprint=FINGERPRINT, classes={kind:{'serializer_rvas':[1000+index]}
            for index,kind in enumerate(('CCountry', 'CColony', 'CDistrict'))},
        entries=[dict(owner_class=owner, token_path=path, element_class=element, cardinality=cardinality,
                      call_rva=2000+index, call_bytes='e800000000', callee='typed_writer')
                 for index,(owner,path,element,cardinality) in enumerate(rows)])
    report['schema_sha256'] = hashlib.sha256(json.dumps(report, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return report


def batch(objects, **context):
    context = dict(world_identity=9, instance_id=10, game_date=11, tick=12,
                   actor_country_id=0, sdk_fingerprint=FINGERPRINT) | context
    states = []
    for index,(kind,ref,body,options) in enumerate(objects):
        state = dict(schema='ogas.native_object.v2', native_type=kind, reference=ref, operation='serialize', accessor='-',
            sdk_fingerprint=context['sdk_fingerprint'], world_identity=context['world_identity'],
            instance_id=context['instance_id'], game_date_before=context['game_date'], game_date_after=context['game_date'],
            tick=context['tick'], actor_country_id=context['actor_country_id'], frozen_date_required=True,
            authorization='read_only', resolved=True, submitted=False, elapsed_ns=123, encoding='cbinwriter_members',
            function_rva=1000+('CCountry','CColony','CDistrict').index(kind), output_mode='full',
            total_bytes=len(body), returned_bytes=len(body), max_bytes=524288, effective_max_bytes=524288,
            expected_size_ceiling=1048576, previous_observed_bytes=0, profile_size_exceeded=False,
            truncated=False, sha256=hashlib.sha256(body).hexdigest(), prefix_sha256=hashlib.sha256(body).hexdigest(),
            data_hex=body.hex())
        states.append(state | options)
    payload = dict(schema='ogas.native_objects.v2', submitted=False, objects=states, requested_count=len(states),
                   completed_count=len(states), next_index=None, stop_reason='complete', response_budget=2097152,
                   time_budget_us=8000, elapsed_ns=456, **context)
    return NativeObjectBatch.model_validate_json(json.dumps(payload))


def graph(*batches, evidence=None):
    return NativeRelationGraph.from_batches(batches, RelationSchema.from_evidence(evidence or schema()),
                                             NativeMemberDecoder.from_sdk(SDK))


def test_typed_generation_membership_and_per_field_serialized_witness():
    colony, district = 0xaa000002, 0xbb000007
    data = batch([('CCountry',0,collection(100,[colony]),{}),
                  ('CColony',colony,collection(101,[district])+field(102,unsigned(0)),{}),
                  ('CDistrict',district,collection(103,[]),{})])
    result = graph(data)
    root = NativeNode('CCountry',0)
    assert result.collections(root)[(100,)].references == (colony,)
    path = result.path(root, NativeNode('CDistrict',district))
    assert [edge.token_path for edge in path] == [(100,), (101,)]
    assert all(edge.byte_range[1] > edge.byte_range[0] and edge.object_sha256 and edge.evidence_calls for edge in path)
    assert not result.incomplete_objects and not result.missing_objects
    assert result.snapshot_identity().tick == 12
    with pytest.raises(TypeError):
        result.members[root,(100,)] = None
    with pytest.raises(RelationGraphError, match='actor_differs'):
        result.collections(NativeNode('CCountry',1))


def wrapper_schema():
    report = schema()
    row = report['entries'][0]
    row['source'] = 'typed_serializer_wrapper'
    row['wrapper_evidence'] = dict(source=row['source'],vptr_rva=0x1000,
        element_class='CColony',vtable_sha256='b'*64,
        runtime_requirement='every_non_null_reference_resolves_in_same_typed_snapshot',
        installation=dict(vptr_rva=0x1000,lea_rva=1,lea_bytes='aa',store_rva=2,store_bytes='bb',
            policy='all_reaching_cfg_paths_same_explicit_local_vptr'),
        read=dict(element_class='CColony',sha256='c'*64,callee='void CReader::Read<CColony>(TPdxRef<CColony>&)'),
        write=dict(sha256='d'*64,callee='CWriter::Write(unsigned int)'))
    return report


def seal_schema(report):
    report = {key:value for key,value in report.items() if key!='schema_sha256'}
    return report|{'schema_sha256':hashlib.sha256(json.dumps(report,sort_keys=True,separators=(',',':')).encode()).hexdigest()}


def test_wrapper_requires_every_non_null_full_ref_to_resolve_without_weakening_the_collection():
    evidence=seal_schema(wrapper_schema())
    full=0x1000007
    data=batch([('CCountry',0,collection(100,[full,0xffffffff]),{})])
    result=graph(data,evidence=evidence)
    member=result.neighbors(result.actor,(100,))
    assert not member.complete and member.unresolved_references==(full,)
    assert member.references==(full,) and member.null_references==1
    assert member.gaps==('typed_wrapper_reference_unresolved',)
    # A matching low ID in another generation is not a resolution.
    other=batch([('CColony',7,collection(101,[])+field(102,unsigned(0)),{})])
    assert graph(data,other,evidence=evidence).neighbors(result.actor,(100,)).unresolved_references==(full,)
    resolved=batch([('CColony',full,collection(101,[])+field(102,unsigned(0)),{})])
    member=graph(data,resolved,evidence=evidence).neighbors(result.actor,(100,))
    assert member.complete and not member.unresolved_references
    nulls=graph(batch([('CCountry',0,collection(100,[0xffffffff]),{})]),evidence=evidence)
    assert nulls.neighbors(nulls.actor,(100,)).complete


@pytest.mark.parametrize('key',['installation','read','write','runtime_requirement'])
def test_partial_typed_wrapper_evidence_is_not_an_admissible_schema(key):
    report=wrapper_schema()
    del report['entries'][0]['wrapper_evidence'][key]
    with pytest.raises(RelationGraphError,match='typed_wrapper_evidence_incomplete'):
        RelationSchema.from_evidence(seal_schema(report))


def reader_destination_schema():
    report = schema()
    row = report['entries'][0]
    row['source'] = 'typed_reader_destination'
    row['typed_witness'] = dict(source=row['source'],element_class='CColony',token=100,member_offset=16,
        writer={'sha256':'b'*64},reader={'sha256':'c'*64},writer_count={'rva':1},writer_copy={'rva':2},
        writer_token={'rva':3},reader_dispatch={'rva':4},reader_array={'rva':5},reader_copy={'rva':6},
        typed_insert={'rva':7},mutation={'rva':8},backlink_path=[102],
        runtime_requirement='same_snapshot_typed_resolution_and_reciprocal_reference')
    return seal_schema(report)


def test_typed_reader_destination_requires_current_reciprocal_full_reference():
    full = 0x2000007
    evidence = reader_destination_schema()
    root = batch([('CCountry',0,collection(100,[full]),{})])
    missing = graph(root,evidence=evidence).neighbors(NativeNode('CCountry',0),(100,))
    assert not missing.complete and missing.unresolved_references == (full,)
    for reverse in (None,0x1000000,1):
        child = collection(101,[]) + (field(102,unsigned(reverse)) if reverse is not None else b'')
        result = graph(root,batch([('CColony',full,child,{})]),evidence=evidence)
        member = result.neighbors(result.actor,(100,))
        assert not member.complete and member.references == (full,)
        assert member.unresolved_references == (full,)
        assert 'native_reciprocal_reference_mismatch' in member.gaps
    result = graph(root,batch([('CColony',full,collection(101,[])+field(102,unsigned(0)),{})]),evidence=evidence)
    assert result.neighbors(result.actor,(100,)).complete


@pytest.mark.parametrize('key',['reader_dispatch','reader_copy','typed_insert','mutation','backlink_path'])
def test_typed_reader_partial_proof_is_rejected(key):
    evidence = reader_destination_schema()
    del evidence['entries'][0]['typed_witness'][key]
    with pytest.raises(RelationGraphError,match='native_typed_relation_'):
        RelationSchema.from_evidence(seal_schema(evidence))


def capture_fixture(*responses):
    calls = []
    class Client:
        def inspect_native_objects(self, **kwargs):
            calls.append(kwargs)
            return responses[len(calls)-1]
    catalog = SimpleNamespace(build_id='a'*40, sdk_fingerprint=FINGERPRINT, probe_revision=29,
        native_object_query_types=('CCountry','CColony','CDistrict'), native_object_query_max_bytes=524288)
    def run(**options):
        return capture_native_relation_graph(Client(), catalog, RelationSchema.from_evidence(schema()),
            NativeMemberDecoder.from_sdk(SDK), actor=0, world=9, date=11, token='a'*64,
            request_id=lambda:'read-'+str(len(calls)), **options)
    return calls, run


def test_capture_reacquires_entire_closure_and_discards_old_object_data():
    first = batch([('CCountry',0,collection(100,[7]),{})], tick=1)
    second = batch([('CCountry',0,collection(100,[8]),{}),
                    ('CColony',7,collection(101,[])+field(102,unsigned(0)),{})], tick=2)
    final = batch([('CCountry',0,collection(100,[8]),{}),
                   ('CColony',8,collection(101,[])+field(102,unsigned(0)),{})], tick=3)
    calls, run = capture_fixture(first,second,final)
    result = run()
    assert result.status == 'snapshot_captured' and result.graph.identity.tick == 3
    assert calls[-1]['objects'] == (('CCountry',0), ('CColony',8))
    assert NativeNode('CColony',7) not in result.graph.objects
    assert result.requests == ('read-0','read-1','read-2') and not result.unresolved_nodes
    assert result.native_ns == 3*456


def test_capture_budget_exhaustion_is_never_merged_or_called_complete():
    first = batch([('CCountry',0,collection(100,[7]),{})], tick=1)
    partial = batch([('CCountry',0,collection(100,[7]),{})], tick=2).model_copy(update={
        'requested_count':2, 'completed_count':1, 'next_index':1, 'stop_reason':'time_budget'})
    calls, run = capture_fixture(first,partial)
    result = run()
    assert result.status == 'snapshot_time_budget' and len(calls) == 2
    assert result.graph.identity.tick == 2 and result.unresolved_nodes == (NativeNode('CColony',7),)
    _, bounded = capture_fixture(first)
    assert bounded(max_nodes=1).status == 'node_budget'


def test_capture_does_not_expand_foreign_country_or_unrecovered_types():
    first = batch([('CCountry',0,collection(100,[7]),{})], tick=1)
    second = batch([('CCountry',0,collection(100,[7]),{}),
                    ('CColony',7,collection(101,[9])+field(102,unsigned(2)),{})], tick=2)
    _, run = capture_fixture(first,second)
    result = run()
    assert result.status == 'snapshot_captured'
    assert result.boundary_nodes == (NativeNode('CCountry',2), NativeNode('CDistrict',9))
    assert not result.unresolved_nodes


def test_capture_missing_relationship_remains_a_gap():
    _, run = capture_fixture(batch([('CCountry',0,collection(109,[]),{})]))
    result = run()
    assert result.unresolved_nodes == (NativeNode('CCountry',0),)
    assert not result.graph.neighbors(result.graph.actor,(100,)).complete
    _, run = capture_fixture()
    with pytest.raises(RelationGraphError, match='unrecovered_projection_path'):
        run(paths_by_type={'CCountry':((999,),)})


def test_explicit_foreign_country_path_closes_all_country_colonies_in_one_final_frame():
    from iag.stellaris.execution.tests.test_native_fleet_roles import domain
    calls, scans = [], []
    initial = batch([('CCountry', 0, collection(100, []), {}),
                     ('CCountry', 0x1000001, collection(100, [7]), {})], tick=1)
    final = batch([('CCountry', 0, collection(100, []), {}),
                   ('CCountry', 0x1000001, collection(100, [7]), {}),
                   ('CColony', 7, collection(101, [])+field(102, unsigned(0x1000001)), {})], tick=3)
    class Client:
        def inspect_native_objects(self, **kwargs):
            calls.append(kwargs)
            return (initial, final)[len(calls)-1]

        def enumerate_native_references(self, **kwargs):
            scans.append(kwargs)
            return domain(sdk_fingerprint=FINGERPRINT)

    catalog = SimpleNamespace(build_id='a'*40, sdk_fingerprint=FINGERPRINT, probe_revision=39,
        native_object_query_types=('CCountry', 'CColony'), native_object_query_max_bytes=524288)
    result = capture_native_relation_graph(Client(), catalog, RelationSchema.from_evidence(schema()),
        NativeMemberDecoder.from_sdk(SDK), actor=0, world=9, date=11, token='a'*64,
        request_id=lambda: 'read-'+str(len(calls)+len(scans)),
        paths_by_type={'CCountry': ((100,),), 'CColony': ((102,),)}, all_country_paths=((100,),))
    assert len(scans) == len(calls) == 2
    assert calls[-1]['paths_by_object'] == {('CCountry', 0x1000001): ((100,),)}
    assert ('CColony', 7) in calls[-1]['objects']
    assert result.graph.country_domain == (0, 0x1000001)
    assert result.graph.identity.tick == 3 and result.status == 'snapshot_captured'


def test_stale_full_reference_is_local_incomplete_evidence_not_an_empty_object():
    first = batch([('CCountry',0,collection(100,[7,8]),{})],tick=1)
    good = batch([('CCountry',0,collection(100,[7,8]),{}),
                  ('CColony',8,collection(101,[9])+field(102,unsigned(0)),{})],tick=2)
    payload = good.model_dump(mode='json',by_alias=True)
    failed = dict(schema='ogas.native_object_unresolved.v1',native_type='CColony',reference=7,
        operation='serialize',resolved=False,submitted=False,reason='native_object_reference_stale',
        sdk_fingerprint=FINGERPRINT,world_identity=9,instance_id=10,game_date_before=11,game_date_after=11,
        tick=2,actor_country_id=0,frozen_date_required=True,authorization='read_only',
        output_mode='full',max_bytes=524288)
    payload.update(schema='ogas.native_objects.v3',objects=[payload['objects'][0],failed,payload['objects'][1]],
                   requested_count=3,completed_count=3,unresolved_count=1)
    partial = NativeObjectBatch.model_validate_json(json.dumps(payload))
    calls,run = capture_fixture(first,partial)
    result = run()
    assert len(calls)==2 and result.status=='snapshot_incomplete'
    dead = NativeNode('CColony',7)
    assert result.graph.unavailable_objects[dead]=='native_object_reference_stale'
    assert dead not in result.graph.objects and dead in result.unresolved_nodes
    member = result.graph.neighbors(result.graph.actor,(100,))
    assert not member.complete and member.references==(7,8)
    assert member.gaps==('native_collection_reference_stale',)
    assert result.graph.neighbors(NativeNode('CColony',8),(101,)).references==(9,)
    assert result.graph.path(result.graph.actor,dead) is None
    for change in ({'unresolved_count':0},{'schema':'ogas.native_objects.v2'}):
        with pytest.raises(ValueError,match='Unresolved native'):
            NativeObjectBatch.model_validate_json(json.dumps(payload|change))
    for change in ({'tick':3},{'reason':'native_object_vtable_mismatch'},{'resolved':True},{'data_hex':''}):
        broken = payload|{'objects':[payload['objects'][0],failed|change,payload['objects'][2]]}
        with pytest.raises(ValueError):
            NativeObjectBatch.model_validate_json(json.dumps(broken))


@pytest.mark.parametrize('change', [{'tick':13}, {'game_date':12}, {'world_identity':8},
                                    {'instance_id':9}, {'actor_country_id':1}])
def test_frames_never_merge_even_when_both_claim_frozen(change):
    first = batch([('CCountry',0,collection(100,[1]),{})])
    other = batch([('CColony',1,collection(101,[])+field(102,unsigned(0)),{})], **change)
    with pytest.raises(RelationGraphError, match='snapshot_crossed'):
        graph(first,other)


def test_complete_empty_is_distinct_from_missing_and_partial():
    complete = graph(batch([('CCountry',0,collection(100,[]),{})]))
    assert complete.neighbors(complete.actor,(100,)).complete
    missing = graph(batch([('CCountry',0,collection(109,[]),{})]))
    assert not missing.neighbors(missing.actor,(100,)).complete
    raw = collection(100,[5])
    partial = graph(batch([('CCountry',0,raw,dict(total_bytes=len(raw)+100,truncated=True,max_bytes=len(raw),
        effective_max_bytes=len(raw),sha256='b'*64))]))
    assert not partial.neighbors(partial.actor,(100,)).complete
    assert partial.neighbors(partial.actor,(100,)).gaps == ('native_projection_truncated',)
    assert not complete.neighbors(NativeNode('CColony',5),(101,)).complete


def test_path_projection_preserves_original_byte_ranges_and_missing_sibling():
    raw = collection(100,[7])
    state = dict(output_mode='paths', total_bytes=1000, returned_bytes=len(raw), data_hex='',
                 sha256='b'*64, prefix_sha256=hashlib.sha256(b'').hexdigest(), matched_paths=1,
                 selections=[dict(path=[100],begin=250,end=250+len(raw),data_hex=raw.hex(),
                                  sha256=hashlib.sha256(raw).hexdigest())], missing_paths=[[105]])
    result = graph(batch([('CCountry',0,raw,state)]), evidence=schema(('CCountry',[105],'CColony','list')))
    member = result.neighbors(result.actor,(100,))
    assert member.complete and member.references == (7,)
    assert member.edges[0].byte_range == (256,262)
    assert not result.neighbors(result.actor,(105,)).complete


def omission_schema():
    evidence = schema()
    row = evidence['entries'][0]
    row.update(writer_rva=1000, callee_rva=3000, parent_calls=[])
    row['omission'] = dict(policy='unconditional_native_list_omits_nonpositive_count',
        call_rva=row['call_rva'], caller_rva=1000, callee_rva=3000,
        caller_sha256='a'*64, callee_sha256='b'*64, guard_bytes='85c97e10')
    evidence.pop('schema_sha256')
    evidence['schema_sha256'] = hashlib.sha256(json.dumps(evidence, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()
    return evidence


@pytest.mark.parametrize('mode', ['full', 'paths'])
def test_proven_native_empty_omission_requires_complete_selected_member(mode):
    raw = collection(109,[])
    options = {} if mode == 'full' else dict(output_mode='paths', data_hex='',
        returned_bytes=0, matched_paths=0, selections=[], missing_paths=[[100]],
        prefix_sha256=hashlib.sha256(b'').hexdigest())
    result = graph(batch([('CCountry',0,raw,options)]), evidence=omission_schema())
    member = result.neighbors(result.actor,(100,))
    assert member.complete and not member.references and not member.gaps
    if mode == 'paths':
        options['missing_paths'] = [[109]]
        unselected = graph(batch([('CCountry',0,raw,options)]), evidence=omission_schema())
        assert not unselected.neighbors(unselected.actor,(100,)).complete
    options.update(truncated=True, total_bytes=len(raw)+100, sha256='b'*64)
    if mode == 'paths':
        options.update(matched_paths=1, missing_paths=[[100]])
    else:
        options.update(max_bytes=len(raw), effective_max_bytes=len(raw))
    partial = graph(batch([('CCountry',0,raw,options)]), evidence=omission_schema())
    assert not partial.neighbors(partial.actor,(100,)).complete


def test_missing_or_mismatched_native_omission_evidence_does_not_prove_empty():
    evidence = omission_schema()
    evidence['entries'][0]['omission']['caller_rva'] += 1
    evidence.pop('schema_sha256')
    evidence['schema_sha256'] = hashlib.sha256(json.dumps(evidence, sort_keys=True,
        separators=(',', ':')).encode()).hexdigest()
    result = graph(batch([('CCountry',0,collection(109,[]),{})]), evidence=evidence)
    assert not result.neighbors(result.actor,(100,)).complete


def test_unqualified_nested_numbers_cannot_be_relabelled_references():
    raw = field(100,WORDS(3)+field(222,unsigned(123))+WORDS(4))
    result = graph(batch([('CCountry',0,raw,{})]))
    member = result.neighbors(result.actor,(100,))
    assert not member.complete and not member.edges
    assert member.gaps == ('typed_reference_nested_member_unresolved',)


def test_anonymous_scopes_and_typed_nested_paths_preserve_cardinality():
    raw = field(100,WORDS(3,3)+collection(110,[9])+WORDS(4,4))
    result = graph(batch([('CCountry',0,raw,{})]), evidence=schema(('CCountry',[100,110],'CColony','list')))
    member = result.neighbors(result.actor,(100,110))
    assert member.complete and member.references == (9,)


def persistent_record_schema():
    evidence = schema(('CCountry',[100,110],'CColony','list'),
                      ('CCountry',[100,111],'CCountry','list'))
    for row in evidence['entries'][-2:]:
        row['parent_calls'] = [dict(dispatch='native_persistent_value_array',list_context=True,
            token_path=[100],persistent_calls=[{'rva':4000}],array_writer_sha256='d'*64)]
    return seal_schema(evidence)


def persistent_records(*entries):
    return field(100, WORDS(3)+b''.join(WORDS(3)+entry+WORDS(4) for entry in entries)+WORDS(4))


@pytest.mark.parametrize('mode',['full','paths'])
def test_persistent_entry_attributes_remain_attached_to_their_own_reference(mode):
    first = field(110,unsigned(0x1000009))+field(112,WORDS(0x41a1))
    second = field(110,unsigned(0x200000a))+field(111,unsigned(0x3000002))+field(112,WORDS(0x41c6))
    raw = persistent_records(first,second)
    offset = 250 if mode=='paths' else 0
    options = {} if mode=='full' else dict(output_mode='paths',total_bytes=1000,returned_bytes=len(raw),
        data_hex='',sha256='b'*64,prefix_sha256=hashlib.sha256(b'').hexdigest(),matched_paths=1,
        selections=[dict(path=[100],begin=offset,end=offset+len(raw),data_hex=raw.hex(),
                         sha256=hashlib.sha256(raw).hexdigest())],missing_paths=[])
    result = graph(batch([('CCountry',0,raw,options)]),evidence=persistent_record_schema())
    member = result.neighbors(result.actor,(100,110))
    assert member.complete and member.references == (0x1000009,0x200000a)
    assert [edge.record_ordinal for edge in member.edges] == [0,1]
    countries = result.neighbors(result.actor,(100,111))
    assert countries.references == (0x3000002,) and countries.edges[0].record_ordinal == 1
    assert not countries.complete and 'native_record_member_missing' in countries.gaps
    records = result.records[result.actor,(100,)]
    assert len(records)==2 and records[0].byte_range==(offset+6,offset+10+len(first))
    assert member.edges[0].byte_range==(offset+8,offset+18)
    assert [r.members()[-1]['value']['token'] for r in records] == [0x41a1,0x41c6]
    records[0].members().clear()
    assert len(records[0].members())==2
    with pytest.raises(TypeError):
        result.records[result.actor,(100,)] = ()


def test_persistent_empty_array_is_complete_but_missing_or_truncated_is_not():
    evidence = persistent_record_schema()
    empty = graph(batch([('CCountry',0,persistent_records(),{})]),evidence=evidence)
    assert empty.neighbors(empty.actor,(100,110)).complete
    assert empty.records[empty.actor,(100,)] == ()
    missing = graph(batch([('CCountry',0,collection(109,[]),{})]),evidence=evidence)
    assert not missing.neighbors(missing.actor,(100,110)).complete
    raw = persistent_records()
    partial = graph(batch([('CCountry',0,raw,dict(total_bytes=len(raw)+100,truncated=True,
        max_bytes=len(raw),effective_max_bytes=len(raw),sha256='b'*64))]),evidence=evidence)
    assert not partial.neighbors(partial.actor,(100,110)).complete


def inline_record_schema():
    evidence=persistent_record_schema()
    for row in evidence['entries'][-2:]:
        row['parent_calls']=[dict(dispatch='explicit_local_wrapper_vtable',list_context=True,
            token_path=[100],call_rva=3000,vptr_rva=5000,
            record_context=dict(policy='anonymous_persistent_values_in_explicit_native_list',
                token_path=[100],caller_rva=2000,caller_sha256='e'*64,
                call_rva=3000,call_bytes='e800000000',label_bytes='e800000000',open_bytes='e800000000',
                serializer_rva=4000,serializer_sha256='d'*64,
                installation=dict(policy='all_reaching_cfg_paths_same_explicit_local_vptr',vptr_rva=5000,
                    lea_bytes='488d00',store_bytes='488900'),
                omission=dict(policy='native_record_list_omits_zero_count',dominates_returns=True,
                    test_bytes='837f0400',branch_bytes='7410',end_bytes='e800000000',end_rva=3010,skip_target=3020)))]
    return seal_schema(evidence)


def test_inline_persistent_records_keep_repeated_values_in_distinct_records():
    evidence=inline_record_schema()
    first=field(110,unsigned(7))+field(111,unsigned(0))+field(112,WORDS(0x77))
    second=field(110,unsigned(8))+field(111,unsigned(0))+field(112,WORDS(0x3805))
    result=graph(batch([('CCountry',0,persistent_records(first,second),{})]),evidence=evidence)
    collection=result.neighbors(result.actor,(100,111))
    assert collection.complete and collection.references==(0,0)
    assert [edge.record_ordinal for edge in collection.edges]==[0,1]
    assert len(result.records[result.actor,(100,)])==2
    # Repeating the same attribute within one record remains ambiguous.
    bad=persistent_records(first+field(111,unsigned(0)))
    invalid=graph(batch([('CCountry',0,bad,{})]),evidence=evidence)
    assert not invalid.neighbors(invalid.actor,(100,111)).complete
    missing=graph(batch([('CCountry',0,collection_bytes:=WORDS(3,4),{})]),evidence=evidence)
    assert missing.neighbors(missing.actor,(100,111)).complete
    for row in evidence['entries'][-2:]:
        row['parent_calls'][0]['record_context']['omission']['dominates_returns']=False
    unknown=graph(batch([('CCountry',0,collection_bytes,{})]),evidence=seal_schema(evidence))
    assert not unknown.neighbors(unknown.actor,(100,111)).complete


def test_inline_record_schema_rejects_unqualified_wrapper_or_mismatched_identity():
    evidence=inline_record_schema()
    evidence['entries'][-1]['parent_calls'][0]['record_context']['installation']['vptr_rva']=999
    with pytest.raises(RelationGraphError,match='record_witness'):
        RelationSchema.from_evidence(seal_schema(evidence))


def test_proven_record_boundary_refines_flat_edges_without_replacing_known_boundaries():
    from copy import deepcopy
    from dataclasses import replace
    current=inline_record_schema()
    previous=deepcopy(current)
    for row in previous['entries'][-2:]:
        row['parent_calls'][0].pop('record_context')
    old,new=RelationSchema.from_evidence(seal_schema(previous)),RelationSchema.from_evidence(current)
    assert new.refines(old)
    assert not old.refines(new)
    moved=replace(new,definitions=tuple(replace(d,record_path=(99,),record_ancestors=((99,),))
        if d.record_path else d for d in new.definitions))
    assert not moved.refines(new)
    raw=persistent_records(field(110,unsigned(7))+field(111,unsigned(0)),
        field(110,unsigned(8))+field(111,unsigned(1)))
    before=graph(batch([('CCountry',0,raw,{})]),evidence=seal_schema(previous))
    after=graph(batch([('CCountry',0,raw,{})]),evidence=current)
    for path in ((100,110),(100,111)):
        assert before.neighbors(before.actor,path).references==after.neighbors(after.actor,path).references


def test_guarded_count_omission_requires_exact_call_skip():
    evidence=omission_schema()
    row=evidence['entries'][0]
    row['omission'].update(policy='native_list_omits_nonpositive_count_with_caller_zero_guard',
        caller_guard=dict(count_argument='ecx',dominates_returns=True,test_bytes='85c9',branch_bytes='7405',
            skip_target=row['call_rva']+len(bytes.fromhex(row['call_bytes']))))
    result=graph(batch([('CCountry',0,WORDS(3,4),{})]),evidence=seal_schema(evidence))
    assert result.neighbors(result.actor,tuple(row['token_path'])).complete
    row['omission']['caller_guard']['skip_target']+=1
    result=graph(batch([('CCountry',0,WORDS(3,4),{})]),evidence=seal_schema(evidence))
    assert not result.neighbors(result.actor,tuple(row['token_path'])).complete


def proven_record_omission_schema():
    evidence=persistent_record_schema()
    for row in evidence['entries'][-2:]:
        record=row['parent_calls'][0]
        record.update(call_rva=3000,array_writer_rva=4000,
            omission=dict(policy='unconditional_native_list_omits_nonpositive_count',
                call_rva=3000,caller_rva=2000,callee_rva=4000,callee_sha256='d'*64,
                caller_sha256='e'*64,guard_bytes='85c97e05'))
        row['parent_calls'].insert(0,dict(call_rva=1500,token_path=[90],
            unconditional_call=dict(call_rva=1500,caller_sha256='f'*64,dominates_returns=True)))
    return seal_schema(evidence)


def test_omitted_record_collection_requires_proven_count_guard_and_parent_dominance():
    evidence=proven_record_omission_schema()
    raw=collection(109,[])
    result=graph(batch([('CCountry',0,raw,{})]),evidence=evidence)
    assert result.neighbors(result.actor,(100,110)).complete
    assert result.neighbors(result.actor,(100,110)).references==()
    for target in ('dominates_returns','call_rva'):
        changed=proven_record_omission_schema()
        for row in changed['entries'][-2:]:
            row['parent_calls'][0]['unconditional_call'][target]=False if target=='dominates_returns' else 1234
        result=graph(batch([('CCountry',0,raw,{})]),evidence=seal_schema(changed))
        assert not result.neighbors(result.actor,(100,110)).complete
    # A full body prefix, or an unrequested projection, still proves nothing.
    result=graph(batch([('CCountry',0,raw,dict(total_bytes=len(raw)+100,truncated=True,
        max_bytes=len(raw),effective_max_bytes=len(raw),sha256='b'*64))]),evidence=evidence)
    assert not result.neighbors(result.actor,(100,110)).complete


def test_record_schema_uses_parent_projection_without_losing_unselected_attributes():
    evidence = persistent_record_schema()
    raw = persistent_records(field(110,unsigned(7))+field(112,WORDS(0x41a1)))
    projection = dict(output_mode='paths',total_bytes=1000,returned_bytes=len(raw),data_hex='',sha256='b'*64,
        prefix_sha256=hashlib.sha256(b'').hexdigest(),matched_paths=1,
        selections=[dict(path=[100],begin=250,end=250+len(raw),data_hex=raw.hex(),
                         sha256=hashlib.sha256(raw).hexdigest())],missing_paths=[])
    calls=[]
    class Client:
        def inspect_native_objects(self,**kwargs):
            calls.append(kwargs)
            return batch([('CCountry',0,raw,projection)])
    catalog=SimpleNamespace(build_id='a'*40,sdk_fingerprint=FINGERPRINT,probe_revision=29,
        native_object_query_types=('CCountry','CColony'),native_object_query_max_bytes=524288)
    capture=capture_native_relation_graph(Client(),catalog,RelationSchema.from_evidence(evidence),
        NativeMemberDecoder.from_sdk(SDK),actor=0,world=9,date=11,token='a'*64,request_id=lambda:'read-1',
        paths_by_type={'CCountry':((100,110),(100,111))})
    assert len(calls)==1 and calls[0]['paths_by_type']=={'CCountry':((100,),)}
    assert capture.graph.records[capture.graph.actor,(100,)][0].members()[-1]['value']['token']==0x41a1


def test_nested_record_chains_keep_each_container_and_nearest_entry_identity():
    evidence=schema(('CCountry',[100,110,120],'CColony','list'))
    row=evidence['entries'][-1]
    row['parent_calls']=[dict(dispatch='native_persistent_value_array',list_context=True,
        token_path=path,persistent_calls=[{'rva':4000}],array_writer_sha256='d'*64)
        for path in ([100],[100,110])]
    evidence=seal_schema(evidence)
    def entries(token,*values):
        return field(token,WORDS(3)+b''.join(WORDS(3)+value+WORDS(4) for value in values)+WORDS(4))
    raw=entries(100,field(111,unsigned(10))+entries(110,field(120,unsigned(7)),field(120,unsigned(8))),
        field(111,unsigned(20))+entries(110,field(120,unsigned(9))))
    result=graph(batch([('CCountry',0,raw,{})]),evidence=evidence)
    definition=next(d for d in RelationSchema.from_evidence(evidence).definitions if d.token_path==(100,110,120))
    assert definition.record_path==(100,110) and definition.record_ancestors==((100,),(100,110))
    member=result.neighbors(result.actor,(100,110,120))
    assert member.complete and member.references==(7,8,9)
    assert [edge.record_ordinal for edge in member.edges]==[0,1,2]
    outer=result.records[result.actor,(100,)];inner=result.records[result.actor,(100,110)]
    assert [r.members()[0]['value']['value_uint'] for r in outer]==[10,20]
    assert len(inner)==3
    assert all(outer[0].byte_range[0]<r.byte_range[0]<r.byte_range[1]<outer[0].byte_range[1] for r in inner[:2])
    assert outer[1].byte_range[0]<inner[2].byte_range[0]<inner[2].byte_range[1]<outer[1].byte_range[1]


def test_conflicting_record_ancestry_is_not_silently_combined():
    evidence=persistent_record_schema()
    row=dict(evidence['entries'][-1],parent_calls=[])
    evidence['entries'].append(row)
    with pytest.raises(RelationGraphError,match='record_path_ambiguous'):
        RelationSchema.from_evidence(seal_schema(evidence))


def test_null_is_not_actor_zero_and_duplicate_refs_are_visible():
    result = graph(batch([('CCountry',0,collection(100,[0xffffffff,7,7]),{})]))
    member = result.neighbors(result.actor,(100,))
    assert member.null_references == 1 and member.references == (7,7)
    assert not member.complete and 'duplicate_native_collection_reference' in member.gaps


def test_schema_conflicting_type_and_digest_fail_closed():
    result = graph(batch([('CCountry',0,collection(100,[7]),{})]),
                   evidence=schema(('CCountry',[100],'CDistrict','list')))
    assert result.neighbors(result.actor,(100,)).gaps == ('ambiguous_writer_reference_type',)
    evidence = schema()
    evidence['entries'][0]['element_class'] = 'CDistrict'
    with pytest.raises(RelationGraphError, match='digest_mismatch'):
        RelationSchema.from_evidence(evidence)


@pytest.mark.parametrize('options', [{'function_rva':777}, {'output_mode':'hash'}])
def test_other_writer_and_hash_prefix_are_not_graph_state(options):
    with pytest.raises(RelationGraphError, match='serializer_or_mode'):
        graph(batch([('CCountry',0,collection(100,[7]),options)]))


def test_nrg_has_no_offset_or_raw_process_dependency():
    tree = ast.parse(inspect.getsource(module))
    forbidden = {'OBJECT_COUNTRY_QUERIES','REFERENCE_MEMBERSHIP_QUERIES','REFERENCE_ROLE_QUERIES',
                 'DEFINITION_CONTEXT_QUERIES','ReadOnlyWorld','u32','u64','read'}
    assert not any(isinstance(node,ast.Name) and node.id in forbidden or
                   isinstance(node,ast.Attribute) and node.attr in forbidden for node in ast.walk(tree))
    # NativeReferenceDomain.references is immutable response data, not the
    # prohibited out-of-process world.references(...) enumeration method.
    assert not any(isinstance(node,ast.Call) and isinstance(node.func,ast.Attribute)
                   and node.func.attr=='references' for node in ast.walk(tree))
