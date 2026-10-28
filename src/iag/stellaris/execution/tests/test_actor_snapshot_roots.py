"""A foreign selector can choose a graph root, never grant authority itself."""
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from iag.stellaris.execution.capability_provider import PhaseTwoCapabilityProvider
from iag.stellaris.execution.native_candidates import CandidateSnapshot, derive_binding_actor
from iag.stellaris.execution.native_fleet_roles import qualify_fleet_domains
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.tests.test_native_fleet_roles import fixture


def setup(tmp_path):
    graph,scan=fixture()
    initial=CandidateSnapshot(qualify_fleet_domains(graph,scan,scan))
    other,other_scan=fixture(actor=0x1000001)
    foreign=CandidateSnapshot(qualify_fleet_domains(other,other_scan,other_scan))
    provider=PhaseTwoCapabilityProvider.__new__(PhaseTwoCapabilityProvider)
    provider.output=tmp_path
    provider.sdk={}
    provider.store=Mock()
    provider.store.relation_schema.return_value=SimpleNamespace(sha256=graph.identity.schema_sha256)
    provider._capture_revision=Mock(return_value=(1,2,3))
    provider._read_grant=Mock(return_value='private-test-grant')
    provider.day_candidate_snapshot=Mock(side_effect=lambda actor,*a,**kw:foreign if actor==0x1000001 else initial)
    provider.client=Mock()
    def query(**kwargs):
        states=tuple(SimpleNamespace(native_type=kind,reference=ref,truncated=False,
            qualified_accessors=graph.qualified_accessors.get(NativeNode(kind,ref),()))
            for kind,ref in kwargs['objects'])
        return SimpleNamespace(stop_reason='complete',unresolved_count=0,objects=states,
            model_dump=lambda **kw:dict(test_only=True,objects=kwargs['objects']))
    provider.client.inspect_native_objects.side_effect=query
    operator=Mock()
    operator.catalog=SimpleNamespace(build_id=graph.identity.build,sdk_fingerprint=graph.identity.sdk,
                                    native_object_query_max_bytes=524288,
                                    native_object_frozen_time_budget_us=2_000_000)
    frame=dict(world_identity=9,instance_id=10,game_date=11,paused=True,post_invocations=0)
    operator.status.return_value=frame
    fields=(NativeProbeBinding(field='fleet',storage_kind='ref',reference_type='CFleet',value=0x3000003),)
    return provider,operator,frame,fields,initial,foreign,graph


def run(provider,operator,frame,fields,initial,graph,cache):
    with patch('iag.stellaris.execution.capability_provider.owns_frozen_fixture',return_value=True), \
         patch('iag.stellaris.execution.native_object_state.NativeMemberDecoder.from_sdk'), \
         patch('iag.stellaris.execution.native_relation_graph.NativeRelationGraph.from_batches',return_value=graph):
        return provider.binding_actor_snapshot(fields,initial,operator,frame,cache=cache)


def test_foreign_controller_is_rebound_then_verified_not_defaulted(tmp_path):
    p,op,frame,fields,initial,foreign,graph=setup(tmp_path)
    cache={}
    assert derive_binding_actor(fields,initial).country is None
    result=run(p,op,frame,fields,initial,graph,cache)
    assert result is foreign and derive_binding_actor(fields,result).country==0x1000001
    assert run(p,op,frame,fields,initial,graph,cache) is foreign
    assert p.client.inspect_native_objects.call_count==1
    query = p.client.inspect_native_objects.call_args.kwargs
    assert query['time_budget_us']==op.catalog.native_object_frozen_time_budget_us
    assert query['frozen'] is True and query['authorization']=='read_only'
    assert p.day_candidate_snapshot.call_count==2
    assert all(call.kwargs=={'role_types':{'CFleet','CShip'}}
               for call in p.day_candidate_snapshot.call_args_list)


def test_getter_hints_do_not_qualify_an_incomplete_foreign_domain(tmp_path):
    p,op,frame,fields,initial,foreign,graph=setup(tmp_path)
    roles=dict(foreign.graph.role_domains)
    roles['CFleet','controlled']=replace(roles['CFleet','controlled'],complete=False,gaps=('missing_country',))
    foreign=replace(foreign,graph=replace(foreign.graph,role_domains=roles))
    p.day_candidate_snapshot.side_effect=lambda actor,*a,**kw:foreign if actor else initial
    assert run(p,op,frame,fields,initial,graph,{}) is initial


def test_native_post_during_selector_lookup_invalidates_all_cached_roots(tmp_path):
    p,op,frame,fields,initial,_,graph=setup(tmp_path)
    op.status.return_value=dict(frame,post_invocations=1)
    cache={}
    with pytest.raises(ValueError,match='actor_selector_frame_changed'):
        run(p,op,frame,fields,initial,graph,cache)
    assert cache=={}
    p.day_candidate_snapshot.assert_not_called()


def test_partial_native_selector_batch_does_not_select_a_root(tmp_path):
    p,op,frame,fields,initial,_,graph=setup(tmp_path)
    p.client.inspect_native_objects.side_effect=None
    p.client.inspect_native_objects.return_value=SimpleNamespace(stop_reason='time_budget',
        unresolved_count=0,model_dump=lambda **kw:dict(stop_reason='time_budget'))
    with pytest.raises(ValueError,match='actor_selector_query_incomplete'):
        run(p,op,frame,fields,initial,graph,{})
    p.day_candidate_snapshot.assert_not_called()


def test_country_serialization_must_not_consume_the_running_budget(tmp_path):
    p,op,frame,fields,initial,foreign,graph=setup(tmp_path)
    original = p.client.inspect_native_objects.side_effect

    def measured_query(**kwargs):
        # S2's Country Writer alone takes ~34 ms. The 8 ms running budget
        # would end a two-object batch before the Fleet selector is visited.
        if kwargs.get('time_budget_us',8000) < 35_000:
            return SimpleNamespace(stop_reason='time_budget',unresolved_count=0,
                model_dump=lambda **kw:dict(stop_reason='time_budget',completed_count=1))
        return original(**kwargs)

    p.client.inspect_native_objects.side_effect=measured_query
    assert run(p,op,frame,fields,initial,graph,{}) is foreign


def test_unfrozen_selector_never_requests_extended_time_budget(tmp_path):
    p,op,frame,fields,initial,_,_=setup(tmp_path)
    with patch('iag.stellaris.execution.capability_provider.owns_frozen_fixture',return_value=False):
        with pytest.raises(ValueError,match='authorized frozen window'):
            p.binding_actor_snapshot(fields,initial,op,frame)
    p.client.inspect_native_objects.assert_not_called()


def test_changed_world_never_uses_old_role_members(tmp_path):
    p,op,frame,fields,initial,_,graph=setup(tmp_path)
    with pytest.raises(ValueError,match='actor_selector_snapshot_changed'):
        run(p,op,dict(frame,world_identity=10),fields,initial,graph,{})
    p.client.inspect_native_objects.assert_not_called()


def test_ship_uses_current_backlink_and_qualified_fleet_controller(tmp_path):
    p,op,frame,_,initial,foreign,graph=setup(tmp_path)
    fields=(NativeProbeBinding(field='ships',storage_kind='reference_array',reference_type='CShip',
                               reference_ids=(0x300000d,),value=0),)
    assert run(p,op,frame,fields,initial,graph,{}) is foreign
    assert p.client.inspect_native_objects.call_count==2
