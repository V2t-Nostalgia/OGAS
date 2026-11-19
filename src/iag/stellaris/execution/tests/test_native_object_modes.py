import hashlib
import json
import struct
from pathlib import Path
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_object_state import NativeMemberDecoder, NativeObjectState, decode_native_members
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.native_world import ReadOnlyWorld
from iag.stellaris.execution.tests.test_native_object_state import NativeObjectQueryTests


def modern():
    response, payload, args = NativeObjectQueryTests().fixture()
    catalog = args['catalog'].model_copy(update={
        'probe_revision': 24, 'native_object_query_max_bytes': 524288,
        'native_object_output_modes': ('hash', 'full', 'paths'),
        'native_object_response_budget': 2097152, 'native_object_time_budget_us': 8000,
        'native_object_read_only_grants': True})
    args['catalog'] = catalog
    payload.update(schema='ogas.native_object.v2', tick=12, actor_country_id=9,
                   frozen_date_required=True, authorization='research', effective_max_bytes=8192,
                   expected_size_ceiling=1048576, previous_observed_bytes=4, profile_size_exceeded=False)
    return response, payload, args


def call_object(payload, args, response=None):
    response = response or modern()[0]
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request', return_value=response.model_copy(update={'target_echo': json.dumps(payload)})) as call:
        result = client.inspect_native_object(**args)
    return result, call.call_args.kwargs


def reference_scan():
    response, state, original = modern()
    args = {k:v for k,v in original.items() if k not in {'reference','max_bytes','operation','accessor'}}
    args['authorization'] = 'read_only'
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':31})
    payload = {k:state[k] for k in ('native_type','sdk_fingerprint','world_identity','instance_id',
                                   'game_date_before','game_date_after','tick','actor_country_id')}
    payload.update(schema='ogas.native_reference_domain.v1', reference=0, operation='enumerate',
        accessor='-', output_mode='hash', database_rva=1000, slot_count=600, scanned_slots=600,
        references=[0x04000000+i for i in range(1,600)], complete=True, stop_reason='complete',
        elapsed_ns=20, submitted=False, frozen_date_required=True, authorization='read_only')
    return response, payload, args


def test_complete_native_scan_preserves_full_references_beyond_old_prefix():
    response, payload, args = reference_scan()
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload)})) as call:
        result = client.enumerate_native_references(**args)
    assert result.complete and len(result.references) == 599 and result.references[-1] == 0x04000257
    assert call.call_args.kwargs['target_fields'][6:10] == ('0','enumerate','-','0')
    payload.update(complete=False, stop_reason='time_budget', scanned_slots=0, references=[])
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload)})):
        result = client.enumerate_native_references(**args)
    assert not result.complete and not result.references


def scoped_scan():
    response,state,original=modern()
    args={k:v for k,v in original.items() if k not in {'reference','max_bytes','operation','accessor','native_type'}}
    args.update(command='cancel_project_command',field='project')
    args['catalog']=args['catalog'].model_copy(update={'probe_revision':35,'native_scoped_parameter_queries':True})
    payload={k:state[k] for k in ('sdk_fingerprint','world_identity','instance_id','game_date_before',
                                'game_date_after','tick','actor_country_id')}
    payload.update(schema='ogas.native_scoped_domain.v1',native_type=args['command'],command_class='CCancelProjectCommand',
        reference=args['country_id'],operation='scoped_ids',accessor='project',storage_kind='u32',output_mode='hash',
        country_field_offset=32,field_offset=36,lookup_rva=1234,member_type='CSpecialProject',
        member_count=2,scanned_members=2,lookup_calls=2,values=[0xfe000123,60000],complete=True,stop_reason='complete',
        submitted=False,elapsed_ns=20,frozen_date_required=True,authorization='read_only')
    return response,payload,args


def test_current_scoped_query_reuses_d2_and_never_sends_arbitrary_ids_or_offsets():
    response,payload,args=scoped_scan()
    client=NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload)})) as call:
        result=client.scoped_native_parameters(**args)
    assert result.values==(0xfe000123,60000)
    assert call.call_args.kwargs['action']=='inspect_native_object'
    assert call.call_args.kwargs['target_fields'][6:10]==('9','scoped_ids','project','0')
    assert call.call_args.kwargs['target_fields'][-2:]==('read_only','frozen')
    for update in ({'probe_revision':34},{'native_scoped_parameter_queries':False}):
        with patch.object(client,'_request',side_effect=AssertionError('old Runtime queried')):
            with pytest.raises(NativeRuntimeError,match='lacks current scoped'):
                client.scoped_native_parameters(**(args|{'catalog':args['catalog'].model_copy(update=update)}))


@pytest.mark.parametrize('changes',[
    {'world_identity':98},{'instance_id':99},{'actor_country_id':0},{'reference':0},
    {'native_type':'other_command'},{'accessor':'other_field'},{'sdk_fingerprint':'b'*64},
    {'game_date_after':123},{'frozen_date_required':False},{'authorization':'research'},
    {'lookup_calls':0},{'values':[1,1]},{'values':[0x100000000]},
    {'complete':False},{'scanned_members':1},
])
def test_scoped_query_rejects_incoherent_or_cross_context_response(changes):
    response,payload,args=scoped_scan()
    client=NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload|changes)})):
        with pytest.raises(NativeRuntimeError):
            client.scoped_native_parameters(**args)


@pytest.mark.parametrize('change', [
    {'complete':False}, {'references':[0xffffffff]}, {'references':[0x04000001,0x05000001]},
    {'references':[0x04000010,0x04000001]}, {'references':[0x04000258]},
    {'scanned_slots':599}, {'world_identity':98}, {'instance_id':99}, {'actor_country_id':0},
    {'game_date_after':123}, {'authorization':'research'}, {'frozen_date_required':False},
])
def test_native_reference_scan_rejects_stale_or_incoherent_domain(change):
    response, payload, args = reference_scan()
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload|change)})):
        with pytest.raises(NativeRuntimeError):
            client.enumerate_native_references(**args)


def test_native_reference_scan_is_gated_by_actual_loaded_runtime():
    _, _, args = reference_scan()
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',side_effect=AssertionError('old Runtime called')):
        with pytest.raises(NativeRuntimeError,match='lacks complete'):
            client.enumerate_native_references(**(args|{'catalog':args['catalog'].model_copy(update={'probe_revision':30})}))


def test_reference_catalog_does_not_claim_writer_support_or_call_unlisted_database():
    response,payload,args = reference_scan()
    args.update(native_type='CMission',catalog=args['catalog'].model_copy(update={
        'probe_revision':32,'native_reference_query_types':('CMission',)}))
    payload['native_type'] = 'CMission'
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(payload)})) as request:
        assert client.enumerate_native_references(**args).native_type == 'CMission'
        assert request.call_count == 1
        with pytest.raises(NativeRuntimeError,match='lacks complete'):
            client.enumerate_native_references(**(args|{'native_type':'CUnknown'}))
        assert request.call_count == 1
    assert 'CMission' not in args['catalog'].native_object_query_types


def test_running_read_is_not_bound_to_stale_date_or_research_grant():
    response, payload, args = modern()
    payload.update(authorization='read_only', frozen_date_required=False, game_date_before=9, game_date_after=9)
    result, request = call_object(payload, args | {'authorization':'read_only', 'frozen':False}, response)
    assert result.game_date_after == 9 and result.tick == 12
    assert request['target_fields'][-6:] == ('hash','-','2097152','8000','read_only','running')
    with pytest.raises(NativeRuntimeError):
        call_object(payload, args, response)


def test_extended_snapshot_budget_is_opt_in_frozen_and_mapped_revision_bound():
    response, payload, args = modern()
    updated = args['catalog'].model_copy(update={'probe_revision':29,
                                                'native_object_frozen_time_budget_us':2_000_000})
    _, request = call_object(payload, args | {'catalog':updated, 'time_budget_us':500_000}, response)
    assert request['target_fields'][-3:] == ('500000','research','frozen')
    _, default = call_object(payload, args | {'catalog':updated}, response)
    assert default['target_fields'][-3] == '8000'
    for extra in ({'frozen':False}, {'catalog':args['catalog']}, {'time_budget_us':2_000_001}):
        with pytest.raises(NativeRuntimeError, match='budget invalid'):
            call_object(payload, args | {'catalog':updated,'time_budget_us':500_000} | extra, response)


@pytest.mark.parametrize('change', [
    {'schema':'ogas.native_object.v1'}, {'tick':None}, {'actor_country_id':0},
    {'authorization':'read_only'}, {'effective_max_bytes':None}, {'effective_max_bytes':8193},
    {'profile_size_exceeded':True}, {'game_date_after':10}, {'expected_size_ceiling':None},
])
def test_v2_rejects_missing_identity_budget_or_legacy_downgrade(change):
    response, payload, args = modern()
    with pytest.raises(NativeRuntimeError):
        call_object(payload | change, args, response)


def test_full_explicit_response_budget_truncation():
    response, payload, args = modern()
    body = bytes(1500)
    prefix = body[:1024]
    payload.update(output_mode='full', total_bytes=len(body), returned_bytes=len(prefix), effective_max_bytes=1024,
                   data_hex=prefix.hex(), sha256=hashlib.sha256(body).hexdigest(),
                   prefix_sha256=hashlib.sha256(prefix).hexdigest(), truncated=True)
    result, _ = call_object(payload, args | {'output_mode':'full', 'response_budget':4096}, response)
    assert result.truncated and result.max_bytes == 8192 and result.effective_max_bytes == 1024


def test_native_projection_timing_is_disjoint_and_bounded():
    response, payload, args = modern()
    timing = dict(writer_ns=20, digest_ns=30, projection_ns=40, encoding_ns=50)
    payload.update(timing=timing, elapsed_ns=150)
    result, _ = call_object(payload, args, response)
    assert result.timing.writer_ns == 20
    for change in ({'writer_ns':-1}, {'encoding_ns':100}, {'other':1}):
        with pytest.raises(NativeRuntimeError):
            call_object(payload | {'timing':timing | change}, args, response)
    legacy, _ = call_object(payload | {'timing':None}, args, response)
    assert legacy.timing is None


def test_full_country_frame_crosses_legacy_response_limit_only_on_read_action():
    response, payload, args = modern()
    raw = bytes(300000)
    payload.update(total_bytes=len(raw), returned_bytes=len(raw), max_bytes=524288, effective_max_bytes=524288,
                   output_mode='full', data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest(),
                   prefix_sha256=hashlib.sha256(raw).hexdigest())
    line = '\t'.join(('IAG1','object-test','inspect_native_object','confirmed',response.build_id,'9',json.dumps(payload),'read_only'))
    parsed = NativeRuntimeClient._parse_response(line, request_id='object-test', action='inspect_native_object', country_id=9)
    result, _ = call_object(payload, args | {'output_mode':'full','max_bytes':524288},parsed)
    assert result.returned_bytes == 300000
    with pytest.raises(NativeRuntimeError, match='action payload budget'):
        NativeRuntimeClient._parse_response(line.replace('inspect_native_object','start_research'),
            request_id='object-test', action='start_research',country_id=9)


def test_world_read_grant_does_not_require_or_replace_research_authorization():
    response, payload, args = modern()
    world = ReadOnlyWorld.__new__(ReadOnlyWorld)
    from iag.stellaris.execution.native_world_layout import LAYOUT_452
    world.layout = LAYOUT_452
    world.sdk = {'build_id':args['catalog'].build_id}
    world.context = {'pid':5,'instance_id':6,'world_identity':7,'country_id':9,'sdk_fingerprint':'a'*64}
    frame = {'world_identity':7,'instance_id':6,'game_date':8,'single_player':True,'paused':False,'authorized':False}
    client = NativeRuntimeClient(Path('unused.sock'))
    grant = dict(schema='ogas.native_read_grant.v1',world_identity=7,instance_id=6,actor_country_id=9,
                 controller_country_id=0,game_date=8,read_only=True,submitted=False,post_budget=None)
    with patch('iag.stellaris.execution.native_world.check_process'), patch.object(client,'_request',
            return_value=response.model_copy(update={'action':'bind_native_read','target_echo':json.dumps(grant)})):
        world.authorize_native_reads(client,args['catalog'],frame,controller_country_id=0,request_id='bind')
    payload.update(authorization='read_only',frozen_date_required=False)
    with patch('iag.stellaris.execution.native_world.check_process'), patch.object(client,'_request',
            return_value=response.model_copy(update={'target_echo':json.dumps(payload)})) as call:
        result = world.native_object_state(client,args['catalog'],frame,'CFleet',0x04000001,
            frozen=False,authorization='read_only',request_id='object-test')
        assert result.actor_country_id == 9
        assert call.call_args.kwargs['target_fields'][4] == world._native_read_binding[3]
        assert 'token' not in world.context
        for context_change in ({'country_id':0},{'instance_id':99}):
            prior = world.context
            world.context = prior | context_change
            with pytest.raises(ValueError):
                world.native_object_state(client,args['catalog'],frame,'CFleet',0x04000001,
                    frozen=False,authorization='read_only',request_id='object-test')
            world.context = prior


def test_path_projection_tracks_missing_and_omitted_repeated_fields():
    response, payload, args = modern()
    raw = bytes.fromhex('64000100140003000000')
    payload.update(output_mode='paths', total_bytes=100, returned_bytes=len(raw), data_hex='',
                   prefix_sha256=hashlib.sha256(b'').hexdigest(), truncated=True, matched_paths=2,
                   selections=[{'path':[100], 'begin':0, 'end':len(raw), 'data_hex':raw.hex(),
                                'sha256':hashlib.sha256(raw).hexdigest()}], missing_paths=[[101]])
    result, request = call_object(payload, args | {'output_mode':'paths','paths':((100,), (101,))}, response)
    assert request['target_fields'][-5] == '100+101'
    assert result.missing_paths == ((101,),) and result.truncated
    for change in ({'matched_paths':1}, {'truncated':False}, {'missing_paths':[[102]]},
                   {'returned_bytes':0}, {'data_hex':'00'}):
        with pytest.raises(NativeRuntimeError):
            call_object(payload | change, args | {'output_mode':'paths','paths':((100,), (101,))}, response)


def test_batch_over_eight_and_explicit_budget_progress():
    response, payload, args = modern()
    args.pop('reference')
    args.pop('native_type')
    objects = tuple(('CFleet', n) for n in range(20))
    payload.update(max_bytes=4096, effective_max_bytes=4096)
    batch = dict(schema='ogas.native_objects.v2', submitted=False,
                 objects=[payload | {'reference':n} for n in range(11)],
                 requested_count=20, completed_count=11, next_index=11, stop_reason='time_budget',
                 response_budget=2097152, time_budget_us=8000, elapsed_ns=9000000,
                 world_identity=7, instance_id=6, game_date=8, tick=12, actor_country_id=9, sdk_fingerprint='a'*64)
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request', return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(batch)})) as call:
        result = client.inspect_native_objects(**args, objects=objects)
    assert result.next_index == 11 and len(result.objects) == 11
    assert 'CFleet:19' in call.call_args.kwargs['target_fields'][6]
    for change in ({'next_index':12}, {'stop_reason':'complete'}, {'world_identity':99}, {'completed_count':10}):
        with patch.object(client, '_request', return_value=response.model_copy(update={
                'action':'inspect_native_objects','target_echo':json.dumps(batch | change)})), pytest.raises(NativeRuntimeError):
            client.inspect_native_objects(**args, objects=objects)


def test_read_only_grant_has_no_post_budget_and_rejects_changed_actor():
    response, _, args = modern()
    args.pop('reference')
    args.pop('native_type')
    grant = dict(schema='ogas.native_read_grant.v1', world_identity=7, instance_id=6,
                 actor_country_id=9, controller_country_id=0, game_date=10,
                 read_only=True, submitted=False, post_budget=None)
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client, '_request', return_value=response.model_copy(update={
            'action':'bind_native_read','target_echo':json.dumps(grant)})) as call:
        assert client.bind_native_read(**args, controller_country_id=0) == grant
    assert call.call_args.kwargs['action'] == 'bind_native_read'
    for change in ({'post_budget':1}, {'actor_country_id':0}, {'instance_id':7}, {'submitted':True}):
        with patch.object(client, '_request', return_value=response.model_copy(update={
                'action':'bind_native_read','target_echo':json.dumps(grant | change)})), pytest.raises(NativeRuntimeError):
            client.bind_native_read(**args, controller_country_id=0)


def test_batch_reports_stale_selector_in_place_only_with_current_codec():
    response,payload,args = modern()
    args.pop('reference')
    args.pop('native_type')
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':34})
    payload.update(max_bytes=4096,effective_max_bytes=4096,output_mode='hash')
    dead = {key:payload[key] for key in ('native_type','reference','operation','sdk_fingerprint',
        'world_identity','instance_id','game_date_before','game_date_after','tick','actor_country_id',
        'frozen_date_required','authorization','output_mode','max_bytes')}
    dead.update(schema='ogas.native_object_unresolved.v1',reference=0xfe000008,resolved=False,
                submitted=False,reason='native_object_reference_stale')
    batch = dict(schema='ogas.native_objects.v3',submitted=False,objects=[dead,payload],
        requested_count=2,completed_count=2,unresolved_count=1,next_index=None,stop_reason='complete',
        response_budget=2097152,time_budget_us=8000,elapsed_ns=9000000,
        world_identity=7,instance_id=6,game_date=8,tick=12,actor_country_id=9,sdk_fingerprint='a'*64)
    client = NativeRuntimeClient(Path('unused.sock'))
    objects = (('CFleet',dead['reference']),('CFleet',payload['reference']))
    with patch.object(client,'_request',return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(batch)})):
        result = client.inspect_native_objects(**args,objects=objects)
        assert result.unresolved_count==1 and not result.objects[0].resolved and result.objects[1].resolved
        with pytest.raises(NativeRuntimeError,match='identity changed'):
            client.inspect_native_objects(**(args|{'catalog':args['catalog'].model_copy(update={'probe_revision':33})}),
                objects=objects)
        with pytest.raises(NativeRuntimeError,match='identity changed'):
            client.inspect_native_objects(**args,objects=objects[::-1])


def test_grouped_snapshot_selectors_share_metadata_without_dropping_full_refs():
    response, _, args = modern()
    args.pop('reference')
    args.pop('native_type')
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':33})
    objects = tuple(('CFleet',0xfe000000+i) for i in range(4096))
    paths = {'CFleet':((100,101),(102,))}
    payload = dict(schema='ogas.native_objects.v2',submitted=False,objects=[],requested_count=len(objects),
        completed_count=0,next_index=0,stop_reason='time_budget',response_budget=2097152,time_budget_us=8000,
        elapsed_ns=8000000,world_identity=7,instance_id=6,game_date=8,tick=12,actor_country_id=9,sdk_fingerprint='a'*64)
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(payload)})) as call:
        result = client.inspect_native_objects(**args,objects=objects,output_mode='paths',paths_by_type=paths)
        wire = call.call_args.kwargs['target_fields'][6]
        assert call.call_count == 1 and wire.startswith('v2;CFleet~100/101+102:')
        assert wire.count('CFleet') == 1 and 32768 < len(wire) < 60000
        assert tuple(int(ref) for ref in wire.split(':')[1].split('+')) == tuple(ref for _,ref in objects)
        assert result.requested_count == 4096 and result.completed_count == 0
        with pytest.raises(NativeRuntimeError,match='wire budget'):
            client.inspect_native_objects(**(args|{'catalog':args['catalog'].model_copy(update={'probe_revision':32})}),
                objects=objects,output_mode='paths',paths_by_type=paths)
        assert call.call_count == 1


def test_grouped_selectors_keep_caller_order_and_reject_oversize_before_io():
    response, _, args = modern()
    args.pop('reference')
    args.pop('native_type')
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':33,
        'native_object_query_types':('CFleet','CCountry')})
    objects = (('CFleet',0xfe000001),('CCountry',9),('CFleet',0xfe000002))
    payload = dict(schema='ogas.native_objects.v2',submitted=False,objects=[],requested_count=3,
        completed_count=0,next_index=0,stop_reason='time_budget',response_budget=2097152,time_budget_us=8000,
        elapsed_ns=8000000,world_identity=7,instance_id=6,game_date=8,tick=12,actor_country_id=9,sdk_fingerprint='a'*64)
    client = NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(payload)})) as call:
        client.inspect_native_objects(**args,objects=objects)
        assert call.call_args.kwargs['target_fields'][6] == 'v2;CFleet:4261412865;CCountry:9;CFleet:4261412866'
        with pytest.raises(NativeRuntimeError,match='wire budget'):
            client.inspect_native_objects(**args,objects=tuple(('CFleet',0xfe000000+i) for i in range(6000)))
        assert call.call_count == 1


def test_per_object_paths_keep_foreign_country_projection_narrow_in_one_batch():
    response, _, args = modern()
    args.pop('reference')
    args.pop('native_type')
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':36,
        'native_object_query_types':('CCountry',)})
    objects = (('CCountry',9),('CCountry',0x1000001),('CCountry',0x2000002))
    payload = dict(schema='ogas.native_objects.v3',submitted=False,objects=[],requested_count=3,
        completed_count=0,unresolved_count=0,next_index=0,stop_reason='time_budget',response_budget=2097152,
        time_budget_us=8000,elapsed_ns=8000000,world_identity=7,instance_id=6,game_date=8,tick=12,
        actor_country_id=9,sdk_fingerprint='a'*64)
    client = NativeRuntimeClient(Path('unused.sock'))
    paths = {'CCountry':((12634,),(16797,12630))}
    overrides = {item:((16797,12630),) for item in objects[1:]}
    with patch.object(client,'_request',return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(payload)})) as call:
        client.inspect_native_objects(**args,objects=objects,output_mode='paths',
            paths_by_type=paths,paths_by_object=overrides)
        assert call.call_args.kwargs['target_fields'][6] == (
            'v2;CCountry~12634+16797/12630:9;CCountry~16797/12630:16777217+33554434')
        for invalid in ({('CCountry',99):((12634,),)}, {objects[0]:()}, []):
            with pytest.raises(NativeRuntimeError):
                client.inspect_native_objects(**args,objects=objects,output_mode='paths',
                    paths_by_type=paths,paths_by_object=invalid)
        with pytest.raises(NativeRuntimeError):
            client.inspect_native_objects(**(args|{'catalog':args['catalog'].model_copy(update={'probe_revision':32})}),
                objects=objects,output_mode='paths',paths_by_type=paths,paths_by_object=overrides)
        assert call.call_count == 1


def test_same_serialization_response_preserves_qualified_native_getters():
    response,payload,args = modern()
    getters = [dict(accessor='owner_ref',value=0x1000001,value_type='CCountry_ref',function_rva=0x2917940),
               dict(accessor='controller_ref',value=9,value_type='CCountry_ref',function_rva=0x2916560)]
    result,_ = call_object(payload|{'qualified_accessors':getters},args,response)
    assert [(v.accessor,v.value) for v in result.qualified_accessors] == [('owner_ref',0x1000001),('controller_ref',9)]
    for invalid in (getters+getters[:1], [getters[0]|{'value':0x100000000}],
                    [getters[0]|{'accessor':'offset_10'}], [getters[0]|{'function_rva':0}]):
        with pytest.raises(NativeRuntimeError):
            call_object(payload|{'qualified_accessors':invalid},args,response)


def test_decoder_preserves_unknown_labels_dynamic_keys_repetition_and_generation_bits():
    sdk = {'token_name_source':'current_matching_windows_token_registry',
           'commands':[{'token':100, 'token_name':'fleet', 'fields':[{'token':101,'name':'ships'}],
                        'population_fields':[{'token':101,'name':'synthetic_binding_alias'}]}]}
    words = lambda *values: struct.pack('<'+'H'*len(values), *values)
    raw = (words(100,1,3,101,1,3,0x14) + struct.pack('<I',0xff000001) + words(4,999,1,0x17,4,3,4) +
           words(101,1,3,4,0x17,3) + b'key' + words(1,0x0e) + b'\x01' + words(4))
    _, payload, _ = modern()
    payload.update(sdk_fingerprint=catalog_fingerprint(sdk), total_bytes=len(raw), returned_bytes=len(raw),
                   data_hex=raw.hex(), sha256=hashlib.sha256(raw).hexdigest(), prefix_sha256=hashlib.sha256(raw).hexdigest())
    state = NativeObjectState.model_validate_json(json.dumps(payload))
    decoded = decode_native_members(state,sdk)
    decoder = NativeMemberDecoder.from_sdk(sdk)
    with patch('iag.stellaris.execution.native_object_state.catalog_fingerprint', side_effect=AssertionError('recompiled')):
        assert decoder.decode(state) == decoded
    with pytest.raises(TypeError):
        decoder.names[101] = 'changed'
    children = decoded['content'][0]['members'][0]['value']['entries']
    assert children[0]['key']['name'] == 'ships'
    assert children[0]['value']['entries'][0]['value']['value_uint'] == 0xff000001
    assert children[1]['key']['name'] is None and children[1]['key']['labelled'] is False
    assert children[1]['value']['data_hex'] == '03000400'
    assert children[2]['value']['entries'] == []
    assert children[3]['key']['text'] == 'key' and children[3]['value']['value'] is True
    with pytest.raises(ValueError, match='exact serialization SDK'):
        decode_native_members(state, sdk | {'changed':True})
    with pytest.raises(ValueError, match='Truncated'):
        decode_native_members(state.model_copy(update={'truncated':True}), sdk)
