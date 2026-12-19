"""World-level persistent roots use D2 without inventing TPdxRefs or owners."""
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_object_state import NativeMemberDecoder, NativeObjectState
from iag.stellaris.execution.native_relation_graph import NativeNode, RelationGraphError
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError
from iag.stellaris.execution.tests.test_native_object_modes import call_object, modern
from iag.stellaris.execution.serialized_scope import member_scope


def root_fixture():
    response, payload, args = modern()
    args.update(native_type='CSlaveMarketManager', reference=None, operation='serialize_root',
                authorization='read_only')
    args['catalog'] = args['catalog'].model_copy(update={
        'probe_revision':41, 'native_world_root_query_types':('CMarket','CSlaveMarketManager')})
    payload.update(native_type=args['native_type'], reference=None, operation='serialize_root',
        authorization='read_only', world_root=dict(kind='game_state_persistent_member',
            token=0x3c39, writer_load_rva=28345897, consumer_rva=62909408, vtable_rva=86028528))
    return response, payload, args


def test_root_query_uses_existing_read_only_lane_and_no_object_reference():
    response, payload, args = root_fixture()
    result, request = call_object(payload,args,response)
    assert result.reference is None and result.world_root.token == 0x3c39
    assert request['action'] == 'inspect_native_object'
    assert request['target_fields'][6:9] == ('0','serialize_root','-')
    assert request['target_fields'][-2:] == ('read_only','frozen')
    assert not result.submitted and result.qualified_accessors == ()
    with pytest.raises(RelationGraphError,match='invalid_full_native_reference'):
        NativeNode(result.native_type,result.reference)


@pytest.mark.parametrize('catalog_change',[{'probe_revision':40},{'native_world_root_query_types':()}])
def test_old_or_unqualified_runtime_cannot_read_world_roots(catalog_change):
    _,_,args=root_fixture()
    args['catalog']=args['catalog'].model_copy(update=catalog_change)
    client=NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',side_effect=AssertionError('Unqualified root queried')):
        with pytest.raises(NativeRuntimeError,match='unsupported native object query'):
            client.inspect_native_object(**args)


@pytest.mark.parametrize('change',[
    {'reference':0}, {'reference':16777216}, {'world_root':None}, {'operation':'serialize'},
    {'world_identity':99}, {'instance_id':98}, {'game_date_after':10}, {'tick':None},
    {'actor_country_id':0}, {'authorization':'research'}, {'schema':'ogas.native_object.v1'},
    {'world_root':{'kind':'owner','token':0x3c39,'writer_load_rva':1,'consumer_rva':2,'vtable_rva':3}},
])
def test_root_response_cannot_claim_reference_ownership_or_cross_context(change):
    response,payload,args=root_fixture()
    with pytest.raises(NativeRuntimeError):
        call_object(payload|change,args,response)


def test_typed_object_response_cannot_gain_a_root_annotation():
    _,payload,_=modern()
    _,root,_=root_fixture()
    with pytest.raises(ValueError,match='World roots'):
        NativeObjectState.model_validate(payload|{'world_root':root['world_root']})


@pytest.mark.parametrize('change',[{'reference':0},{'native_type':'CCountry'},
                                  {'operation':'resolve'},{'operation':'serialize'}])
def test_root_request_cannot_select_a_pointer_or_a_typed_object(change):
    _,_,args=root_fixture()
    client=NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',side_effect=AssertionError('Invalid selector queried')):
        with pytest.raises(NativeRuntimeError):
            client.inspect_native_object(**(args|change))


@pytest.mark.parametrize('mode',['full','paths'])
def test_zero_byte_writer_is_complete_member_output_not_a_command_or_domain_proof(mode):
    response,payload,args=root_fixture()
    path=(0x3c3a,)
    args.update(output_mode=mode,paths=(path,) if mode=='paths' else ())
    payload.update(output_mode=mode,total_bytes=0,returned_bytes=0,data_hex='',truncated=False,
                   sha256=hashlib.sha256(b'').hexdigest(),prefix_sha256=hashlib.sha256(b'').hexdigest())
    if mode=='paths':payload.update(matched_paths=0,selections=[],missing_paths=[list(path)])
    result,_=call_object(payload,args,response)
    decoded=NativeMemberDecoder(result.sdk_fingerprint,None,{}).decode(result)
    assert result.total_bytes==0 and not result.truncated
    assert all(not item['members'] for item in decoded['content'])
    with pytest.raises(ValueError,match='serialized_body_outside_scope_budget'):
        member_scope(bytes.fromhex(result.data_hex))


def test_world_roots_and_typed_objects_share_one_batch_without_identity_aliasing():
    response, root, args = root_fixture()
    args['catalog'] = args['catalog'].model_copy(update={'probe_revision':42})
    for key in ('native_type','reference','operation'):
        args.pop(key)
    _, typed, _ = modern()
    typed.update(authorization='read_only',max_bytes=4096,effective_max_bytes=4096)
    root.update(max_bytes=4096,effective_max_bytes=4096)
    objects=(('CFleet',typed['reference']),('CSlaveMarketManager',None))
    payload=dict(schema='ogas.native_objects.v3',submitted=False,objects=[typed,root],
        unresolved_count=0,requested_count=2,completed_count=2,next_index=None,stop_reason='complete',
        response_budget=2097152,time_budget_us=8000,elapsed_ns=200,
        world_identity=7,instance_id=6,game_date=8,tick=12,actor_country_id=9,sdk_fingerprint='a'*64)
    client=NativeRuntimeClient(Path('unused.sock'))
    with patch.object(client,'_request',return_value=response.model_copy(update={
            'action':'inspect_native_objects','target_echo':json.dumps(payload)})) as call:
        result=client.inspect_native_objects(**args,objects=objects)
    assert result.completed_count==2 and result.objects[1].reference is None
    assert call.call_args.kwargs['target_fields'][6]==f'v2;CFleet:{typed["reference"]};CSlaveMarketManager:@'
    for change in ({'world_identity':99},{'tick':13},{'reference':0},{'operation':'serialize'}):
        changed=payload|{'objects':[typed,root|change]}
        with patch.object(client,'_request',return_value=response.model_copy(update={'target_echo':json.dumps(changed)})):
            with pytest.raises(NativeRuntimeError):
                client.inspect_native_objects(**args,objects=objects)
    args['catalog']=args['catalog'].model_copy(update={'probe_revision':41})
    with patch.object(client,'_request',side_effect=AssertionError('Old batch runtime queried')):
        with pytest.raises(NativeRuntimeError):
            client.inspect_native_objects(**args,objects=objects)


def test_paused_market_and_votes_are_fresh_on_same_date():
    from types import SimpleNamespace
    from iag.stellaris.execution.live_world_reader import LiveWorldReader, _ReadMetrics

    calls = []
    def inspect(*, native_type, **kwargs):
        calls.append(native_type)
        return SimpleNamespace(data_hex=str(len(calls)).encode().hex(), elapsed_ns=1, game_date_after=5)

    reader = SimpleNamespace(client=SimpleNamespace(inspect_native_object=inspect),
                             _galaxy_config=None, slice_budget_us=100)
    catalog = SimpleNamespace(native_world_root_query_types=("CMarket", "CGalacticCommunity",
                              "CSlaveMarketManager", "CGalaxyConfig"), native_object_time_budget_us=100,
                              native_object_query_max_bytes=500, native_object_response_budget=1000)
    def read():
        return LiveWorldReader._fetch_world_roots(reader, catalog=catalog, country_id=12,
            world_identity=1, native_date=5, token="test", metrics=_ReadMetrics())

    before, after = read(), read()
    assert before["galaxy"] == after["galaxy"]
    for key in ("market", "galactic_community", "slave_market_manager"):
        assert before[key] != after[key]
