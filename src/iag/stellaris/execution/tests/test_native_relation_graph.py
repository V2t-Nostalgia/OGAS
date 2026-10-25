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
                 'DEFINITION_CONTEXT_QUERIES','ReadOnlyWorld','references','u32','u64','read'}
    assert not any(isinstance(node,ast.Name) and node.id in forbidden or
                   isinstance(node,ast.Attribute) and node.attr in forbidden for node in ast.walk(tree))
