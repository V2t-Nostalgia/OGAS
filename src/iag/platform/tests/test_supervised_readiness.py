"""Synthetic game composition; real Harness, PlanBook, Broker and NativePlay code."""
import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from iag.harness.contracts import AgentRole, StructuredPlan
from iag.harness.native import NativeHarnessAdapter
from iag.harness.experiment_deployments import local_multi_instance_platform_config
from iag.harness.tests._fixtures import observation
from iag.harness.tools import LazyToolRegistry, ModelToolSession, SandboxQueryError
from iag.platform.native_composition import ConfiguredNativeServices
from iag.platform.service import PlatformService, PlatformTools
from iag.platform.session_policy import SessionEvidenceProducer
from iag.platform.tests._guard_fixture import install_guard_provider
from iag.stellaris.execution.tests import test_native_play as native_fixtures


@pytest.fixture
def native():
    fixture = native_fixtures.NativePlayTests()
    fixture.setUp()
    fixture.service.control_native_ai = Mock(return_value={"active": True, "synthetic": True})
    try:
        yield fixture
    finally:
        fixture.doCleanups()


def compose(tmp_path, native, completion=None, *, domain='economy'):
    adapter = NativeHarnessAdapter({('play', '0', 'etc'): native.service},
                                   application_id='etc', domain=domain)
    platform = PlatformService(tmp_path, native_adapters=[adapter], completion_fn=completion)
    platform.save_settings({'session_id':'play'})
    install_guard_provider(platform)
    SessionEvidenceProducer(platform.gate, native_status_provider=lambda: {
        'single_player': True, 'authorized': True, 'authorized_country_ids': [0, 1],
        'multiplayer_guard': {'schema':'ogas.multiplayer_guard.v1', 'process_id': 67890,
            'process_start_ticks':'67890', 'installed':True, 'sticky_locked':False,
            'write_allowed':True, 'reason':'synthetic_fixture'},
    }).poll({})
    platform.register_empire({'country_id':0,'name':'Synthetic empire'})
    platform.register_empire({'country_id':1,'name':'Other synthetic empire'})
    profile = local_multi_instance_platform_config()
    profile.update(execution_authorized=True, allowed_actions=[native.cap.tool.action_type])
    platform.save_empire_config(0, profile)
    return platform, adapter


def plan(native, handle, *, identity='scheduled', due='2200.01.02', application='etc'):
    return StructuredPlan.model_validate({
        'plan_id':identity,'title':'Synthetic plan','objective':'Readiness regression',
        'role':'economy','tasks':[{'node_id':'operation','title':'Current offer', 'due':due,
            'action':{'action_type':native.cap.tool.action_type,'application_id':application,
                      'arguments':{'instance_id':handle}}}]})


def view(date='2200.01.01', country='0'):
    return observation(session_id='play',country_id=country,game_date=date)


def test_campaign_monthly_configuration_reaches_persistent_harness(tmp_path, native):
    platform, _ = compose(tmp_path, native)
    try:
        profile = local_multi_instance_platform_config()
        profile.update(leader_review_interval_months=2, diplomacy_interval_months=1,
                       department_review_interval_months=1, max_department_reviews_per_tick=3)
        platform.save_empire_config(0, profile)
        cfg = platform._harness_config(0)
        assert cfg.leader_review_interval_months == 2
        assert cfg.diplomacy_interval_months == cfg.department_review_interval_months == 1
        assert cfg.max_department_reviews_per_tick == 3
        actual = platform.harness(0).inspect_empire('play', '0')['config']
        assert actual['effective_review_months'] == {'supreme': 2, 'economy': 1, 'military': 1, 'diplomacy': 1}
    finally:
        platform.close()


def test_native_query_output_budget_reaches_live_harness_without_changing_authority(tmp_path, native):
    platform, _ = compose(tmp_path, native)
    try:
        harness = platform.harness(0)
        old_config = platform.empire_config(0)
        platform.save_empire_config(0, {'query_max_output_chars': 65_536})
        assert platform._harness_config(0).query_max_output_chars == 65_536
        assert harness._config('play', '0').query_max_output_chars == 65_536
        for field in ('roles', 'experts', 'allowed_actions', 'execution_authorized'):
            assert platform.empire_config(0)[field] == old_config[field]
        result = harness.run_readonly_query('play', '0', role=AgentRole.ECONOMY,
            code="result = {'bounded_page': 'x' * 20000}")
        assert len(result.result['bounded_page']) == 20000
        with pytest.raises(SandboxQueryError):
            harness.run_readonly_query('play', '0', role=AgentRole.ECONOMY,
                code="result = {'bounded_page': 'x' * 70000}")
        with pytest.raises(ValueError):
            platform.save_empire_config(0, {'query_max_output_chars': 100_001})
        assert harness._config('play', '0').query_max_output_chars == 65_536
    finally:
        platform.close()


def test_diplomacy_discovery_reaches_native_queries_with_optional_backend_unavailable(tmp_path, native):
    platform, _ = compose(tmp_path, native, domain='diplomacy')
    try:
        tools = ModelToolSession(LazyToolRegistry(PlatformTools(platform)),
                                 session_id='play', country_id='0', role=AgentRole.DIPLOMACY)
        result = tools.handle('search_tools', {'query': 'diplomacy'})
        names = {tool['name'] for tool in result['tools']}
        assert {'etc__inspect_native_capabilities', 'etc__inspect_native_instances'} <= names
        tools.handle('load_tools', {'names': ['political_context', 'etc__inspect_native_instances']})
        with patch.object(platform, 'diplomacy', side_effect=RuntimeError('Galaxy Meeting is not activated')):
            political = tools.handle('political_context', {})['result']
        assert political['status'] == 'unavailable'
        assert political['source'] == 'galaxy_meeting'
        assert political['observation_complete'] is False
        assert political['availability_scope'] == 'optional_formal_commitments_backend_only'
        assert 'not observed empty game relations' in political['meaning']
        with native.provider.using_operator(native.op):
            offered = tools.handle('etc__inspect_native_instances',
                                   {'action_type': native.cap.tool.action_type})['result']
        assert offered['instances']
        assert native.op.calls == 0
    finally:
        platform.close()


def test_cross_day_broker_execution_restart_and_offer_deduplication(tmp_path, native):
    platform, _ = compose(tmp_path, native)
    handle = native.offer()['instance_id']
    harness = platform.harness(0)
    harness.plan_book.persist('play','0',plan(native,handle),current_date='2200.01.01')
    first = harness.tick('play','0',view(),run_models=False)
    assert not first.submitted and native.op.calls == 0
    platform.close()
    platform, _ = compose(tmp_path,native)
    try:
        harness = platform.harness(0)
        with native.provider.using_operator(native.op):
            second = harness.tick('play','0',view('2200.01.02'),run_models=False)
        assert second.submitted[0]['accepted'] and native.op.calls == 1
        assert native.client.checks == 2  # offer check and fresh Broker check
        harness.plan_book.persist('play','0',plan(native,handle,identity='another-plan',due='immediate'),
                                  current_date='2200.01.03')
        # A different plan ID cannot replay an already submitted offer.
        with patch.object(native.service,'_frame',side_effect=AssertionError('No native call on replay')):
            replay = harness.tick('play','0',view('2200.01.03'),run_models=False)
        assert replay.submitted[0]['accepted'] and native.op.calls == 1
        assert platform.native_ports.catalog('play','1') == []
        assert not harness.inspect_empire('play','1')['baseline']
    finally:
        platform.close()


def test_lost_confirmation_reconciles_after_restart_without_post(tmp_path,native):
    platform,adapter = compose(tmp_path,native)
    handle = native.offer()['instance_id']
    harness = platform.harness(0)
    harness.plan_book.persist('play','0',plan(native,handle,due='immediate'),current_date='2200.01.01')
    submit = adapter.submit

    def lost(request):
        submit(request)
        raise TimeoutError('Synthetic confirmation lost after Broker completed')

    with patch.object(adapter,'submit',side_effect=lost), native.provider.using_operator(native.op):
        result = harness.tick('play','0',view(),run_models=False)
    assert result.submitted[0]['state'] == 'uncertain'
    assert native.op.calls == 1
    platform.close()
    platform,_ = compose(tmp_path,native)
    try:
        with patch.object(native.service,'execute_instance',side_effect=AssertionError('No Post during reconciliation')):
            recovered = platform.harness(0).tick('play','0',view('2200.01.02'),run_models=False)
        assert recovered.submitted[0]['accepted']
        assert not platform.harness(0).store.uncertain_submissions('play','0')
        assert native.op.calls == 1
    finally:
        platform.close()


def test_actual_tool_loop_to_planbook_scheduler_and_mock_native_broker(tmp_path,native):
    seen = []

    def completion(endpoint,messages,**kwargs):
        text = '\n'.join(str(m.get('content','')) for m in messages)
        seen.append(endpoint.model)
        if 'independent HIMA proposer' in text:
            return {'content':json.dumps({'actions':[],'assessment':'synthetic only'})}
        if 'Form a concise department brief' in text:
            return {'content':json.dumps({'brief':'Choose a current offer using the tool provider'})}
        tool_results = {m.get('name'):json.loads(m['content']) for m in messages if m['role']=='tool'}
        query = 'etc__inspect_native_instances'
        if 'load_tools' not in tool_results:
            name,args = 'load_tools',{'names':[query]}
        elif query not in tool_results:
            name,args = query,{'action_type':native.cap.tool.action_type}
        else:
            handle = tool_results[query]['result']['instances'][0]['instance_id']
            payload = plan(native,handle,due='immediate').model_dump(mode='json')
            # Models propose inputs; internal IDs, ownership and execution state
            # are assigned by the existing Harness, not by the completion.
            payload = {key: payload[key] for key in ('title', 'objective', 'strategy_summary', 'tasks')}
            payload['tasks'] = [{key: task[key] for key in
                ('node_id', 'title', 'objective', 'action', 'due', 'depends_on')} for task in payload['tasks']]
            for task in payload['tasks']:
                task['action'].pop('application_id', None)
            return {'content':json.dumps(payload)}
        return {'content':'','tool_calls':[{'id':'call-'+name,'type':'function',
                'function':{'name':name,'arguments':json.dumps(args)}}]}

    platform,_ = compose(tmp_path,native,completion)
    try:
        harness = platform.harness(0)
        with native.provider.using_operator(native.op):
            result = harness.tick('play','0',view(), event={
                'event_id':'user-plan','event_chain_id':'user-plan','kind':'player_message',
                'payload':{'role':'economy','message':'Choose a current synthetic native offer'}})
        assert not result.errors, result.errors
        assert result.submitted[0]['accepted'] and native.op.calls == 1
        assert set(seen) == {platform._harness_config(0).economy.endpoint.model}
        assert result.model_calls == len(seen)
        assert harness.plan_book.inspect('play','0')['plans']
    finally:
        platform.close()


def config(tmp_path):
    return {'schema_version':'ogas.platform.native_play.v1','bindings':[{
        'session_id':'play','country_id':0,'application_id':'etc','domain':'general',
        'action_types':['native_fixture'],'risk_classes':['state_change'],
        'config':{'native_capability_campaign_id':'play','native_runtime_endpoint':'tcp://127.0.0.1:1',
                  **{name:str(tmp_path/name) for name in ('native_capability_session_path',
                     'native_capability_sdk_path','native_capability_ledger_path','native_capability_evidence_path')}}}]}


def test_default_backend_config_is_lazy_and_preflight_never_binds(tmp_path):
    payload = config(tmp_path)
    (tmp_path/'native-play.json').write_text(json.dumps(payload))
    with patch('iag.platform.native_composition.build_native_play_service',side_effect=AssertionError('No native binding')):
        service = PlatformService(tmp_path)
        try:
            report = service.preflight()
            assert report['native']['configured']
            assert report['native']['bound_services'] == 0
            assert not report['native']['native_probe_performed']
            assert not report['gameplay_started'] and service._thread is None
        finally:
            service.close()


def test_configured_factory_binds_exact_scope_once(tmp_path):
    payload = config(tmp_path)
    factory = Mock(return_value=SimpleNamespace())
    services = ConfiguredNativeServices(payload,service_factory=factory)
    key = ('play','0','etc')
    assert services[key] is services[key]
    factory.assert_called_once()
    assert factory.call_args.args[2]['execution_authorized'] is False
    with pytest.raises(KeyError):
        services[('another-world','0','etc')]
    bad = deepcopy(payload)
    bad['bindings'][0]['config']['native_capability_campaign_id'] = 'other'
    with pytest.raises(ValueError,match='must match'):
        ConfiguredNativeServices(bad)


def test_shared_weights_are_not_claimed_as_independent_checkpoints(tmp_path):
    service = PlatformService(tmp_path)
    try:
        service.register_empire({'country_id':0,'name':'Fixture'})
        profile = local_multi_instance_platform_config()
        service.save_empire_config(0,profile)
        cfg = service._harness_config(0)
        assert not cfg.setup_errors()
        assert len({e.endpoint.model for e in cfg.experts}) == 3
        assert len({e.endpoint.model_id for e in cfg.experts}) == 1
        assert not cfg.expert_provenance()['original_hima_training_reproduced']
        profile['expert_mode'] = 'distinct_checkpoints'
        with pytest.raises(ValueError,match='same weights'):
            service.save_empire_config(0,profile)
    finally:
        service.close()


def test_plan_cannot_spoof_compiled_owner_or_role(tmp_path,native):
    platform,adapter = compose(tmp_path,native)
    try:
        handle = native.offer()['instance_id']
        harness = platform.harness(0)
        with pytest.raises(ValueError,match='compiled owner'):
            harness.plan_book.persist('play','0',plan(native,handle,application='fleet_operations'),current_date='2200.01.01')
        adapter.domain = 'military'
        with pytest.raises(ValueError,match='department'):
            harness.plan_book.persist('play','0',plan(native,handle),current_date='2200.01.01')
        assert native.op.calls == 0
    finally:
        platform.close()


def test_semantic_plan_compiles_to_persistent_current_handle(tmp_path, native):
    platform, _ = compose(tmp_path, native)
    try:
        handle = native.offer()['instance_id']
        value = plan(native, handle)
        value.tasks[0].action.arguments = dict(native.cap.target)
        harness = platform.harness(0)
        with patch('iag.applications.native_discovery.query_native_actions', return_value={
                'status': 'native_valid', 'instances': [{'instance_id': handle}]}) as query:
            result = harness.plan_book.persist('play', '0', value, current_date='2200.01.01')
        query.assert_called_once_with(native.service, action_type=native.cap.tool.action_type,
                                      target=native.cap.target)
        assert result['plans'][0]['plan']['tasks'][0]['action']['arguments'] == {'instance_id': handle}
        assert native.op.calls == 0
    finally:
        platform.close()


def test_revoked_grant_defers_without_native_submission(tmp_path, native):
    platform, adapter = compose(tmp_path, native)
    try:
        harness = platform.harness(0)
        harness.plan_book.persist('play', '0', plan(native, native.offer()['instance_id'], due='immediate'),
                                  current_date='2200.01.01')
        profile = local_multi_instance_platform_config()
        platform.save_empire_config(0, profile)
        with patch.object(adapter, 'submit', side_effect=AssertionError('No Post without grant')):
            result = harness.tick('play', '0', view(), run_models=False)
        assert not result.submitted
        assert result.deferred
        assert native.op.calls == 0
    finally:
        platform.close()


def test_plan_target_handle_is_validated_not_guessed(native):
    adapter = NativeHarnessAdapter({('play','0','etc'):native.service}, application_id='etc',domain='general')
    handle = native.offer()['instance_id']
    action = plan(native, handle).tasks[0].action.model_copy(update={'arguments':{}, 'target_id':handle})
    with patch.object(native.service, 'available_instances', side_effect=AssertionError('Do not retarget')):
        result = adapter.prepare_action('play','0', action)
    assert result.arguments == {'instance_id':handle}
    with pytest.raises((ValueError,FileNotFoundError)):
        adapter.prepare_action('play','0',action.model_copy(update={'target_id':'invented-ref'}))


def test_zero_experts_no_action_and_scheduled_plan_survival(tmp_path, native):
    seen = []

    def completion(endpoint, messages, **kwargs):
        text = '\n'.join(str(m.get('content', '')) for m in messages)
        seen.append(endpoint.model)
        if 'independent HIMA proposer' in text:
            raise AssertionError('No leader consultation grant')
        if 'Form a concise department brief' in text:
            return {'content': json.dumps({'brief': 'Wait for later scheduled action'})}
        return {'content': json.dumps({'objective': 'No new justified action now', 'tasks': []})}

    platform, _ = compose(tmp_path, native, completion)
    try:
        harness = platform.harness(0)
        harness.plan_book.persist('play', '0', plan(native, native.offer()['instance_id']),
                                  current_date='2200.01.01')
        result = harness.tick('play', '0', view(), event={
            'event_id': 'wait', 'event_chain_id': 'wait', 'kind': 'player_message',
            'payload': {'role': 'economy', 'message': 'Reassess without forcing an action'}})
        assert not result.errors, result.errors
        assert result.model_calls == len(seen) == 1
        assert not result.submitted and native.op.calls == 0
        assert harness.plan_book.inspect('play', '0')['plans'][0]['plan_id'] == 'scheduled'
        assert result.planned_roles
    finally:
        platform.close()


def test_model_candidate_pagination_is_rejected_before_native_query(native):
    adapter = NativeHarnessAdapter({('play','0','etc'): native.service}, application_id='etc',domain='general')
    with patch('iag.applications.native_discovery.query_native_actions') as query:
        with pytest.raises(ValueError):
            adapter.invoke(session_id='play', country_id='0', name='inspect_native_instances',
                           arguments={'action_type':'fixture', 'continuation':'cursor', 'offset':32})
        query.assert_not_called()
    assert native.op.calls == 0


def test_native_domain_window_is_released(native):
    native.provider.context['token'] = 'a' * 64
    native.provider.enable_native_domain()
    domain = native.provider.native_domain_provider
    assert domain.effect_checker(SimpleNamespace(scope='ordinary_new_building'), {}, {}) is None
    with native.provider.using_operator(native.op):
        assert domain.operator is native.op
        assert domain._state() == native.op.status()
    assert domain.operator is None
