import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from iag.stellaris.execution.action_registry import ActionRisk, BuildBuildingTarget, ResearchTarget
from iag.stellaris.execution.broker import ExecutionAuthority, IdempotencyConflict, _COMPLETED_REQUESTS
from iag.stellaris.execution.capability_provider import capability_context
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore, generated_capability
from iag.stellaris.execution.native_instances import current_targets, InstanceSourceGap
from iag.stellaris.execution.native_candidates import (
    CandidateSnapshot, CommandRecipe, NativeCandidateService, RecipeField, RecipeConstraint,
    RecipeHop, RecipeEvidence,
)
from iag.stellaris.execution.native_relation_graph import (
    NativeNode, NativeCollection, NativeRelationGraph, RelationEdge, GraphIdentity,
)
from iag.stellaris.execution.native_operations import NativePlayOperator
from iag.stellaris.execution.native_process import SessionChanged
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_runtime import (
    NativeProbeBinding as B, NativeRecoveredCapabilityTransport, NativeRuntimeParameter,
)
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.tests.test_native_capabilities import manifest, receipt, validation


class NativePlayTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.sdk = {'build_id': manifest().build_id, 'platform': 'linux-x86_64', 'commands': [{
            'class': 'CFixture', 'token_name': 'toggle_ai_needs_stations_command', 'fields': [
                {'name': 'country', 'kind': 'ref', 'ref': 'CCountry', 'linux_off': 28,
                 'confidence': 'direct_dataflow'}]}]}
        self.context = {'pid': 10, 'start_ticks': '100', 'world_identity': 20, 'instance_id': 30,
                        'country_id': 0, 'sdk_fingerprint': catalog_fingerprint(self.sdk)}
        self.store = NativeCapabilityStore(self.path / 'capabilities.sqlite', capability_context(self.context, self.sdk))
        self.cap = generated_capability(self.store.context, 'toggle_ai_needs_stations_command', 'CFixture',
            (B(field='country', storage_kind='ref', reference_type='CCountry', value=0),), 'country')
        self.store.validated(self.cap, validation(self.cap))
        outer = self

        class World:
            context = outer.context
            flag = False
            def refresh(self): pass
            def object(self, kind, ref): return ref + 100
            def country_ai_needs_stations(self, country): return self.flag
            def invalidate_observations(self): pass

        class Client:
            _provider = None
            checks = 0
            def configure_capabilities(self, provider): self._provider = provider
            def available(self): return True
            def ensure_available(self): return True
            def describe_tools(self, **kwargs):
                compiled = manifest()
                compiled = compiled.model_copy(update={'recovered_capabilities':
                    NativeRecoveredCapabilityTransport(sdk_fingerprint=outer.context['sdk_fingerprint'],
                        command_count=1, validation_action='validate_recovered_command',
                        submission_action='post_recovered_candidate', game_thread='CGameIdler',
                        candidate_bound=True, single_player_only=True, actor_binding='command_parameter')})
                return self._provider.manifest(compiled) if self._provider else compiled
            def validate_constraint_candidate(self, **kwargs):
                self.checks += 1
                cap = outer.store.get(kwargs['candidate_identity'])
                return validation(cap).model_copy(update={'country_id': kwargs['country_id']})
            def execute_recovered(self, **kwargs): return self._provider.execute(**kwargs)

        class Operator:
            calls = 0
            catalog = SimpleNamespace()
            output = outer.path / 'operator'
            def status(self):
                return {'world_identity': 20, 'instance_id': 30, 'country_id': 0,
                        'game_date': 42, 'paused': True, 'pause_owned': False,
                        'single_player': True, 'authorized': True}
            def owns_frozen_fixture(self, state): return True
            def submit_typed(self, *args, **kwargs):
                self.calls += 1
                before = self.status()
                outer.world.flag = not outer.world.flag
                after = self.status()
                result = receipt(outer.cap)
                result.update(before=before, after=after, effect_query=args[6](before, after))
                return result
            def resume(self): raise AssertionError('Unowned pause must not be resumed in this held window')
            def close(self): pass

        self.world, self.client, self.op = World(), Client(), Operator()
        self.provider = NativePlayProvider(self.client, self.context, self.sdk, self.store,
                                          self.path / 'native', world=self.world)
        self.recipe = CommandRecipe(command=self.cap.command_name,build=self.store.context.build_id,
            sdk=self.store.context.sdk_fingerprint,relation_schema_sha256='a'*64,version=1,
            fields=(RecipeField(name='country',storage_kind='ref',native_type='CCountry',role='actor',source='actor'),))
        self.store.put_recipe(self.recipe)
        self.root=NativeNode('CCountry',0)
        self.graph=NativeRelationGraph(GraphIdentity(20,30,42,1,self.store.context.build_id,
            self.store.context.sdk_fingerprint,'a'*64),self.root,{self.root:'b'*64},{},(),())
        self.snapshot_patch=patch.object(self.provider,'candidate_snapshot',
            side_effect=lambda _command,_actor,_op,frame:CandidateSnapshot(
                replace(self.graph,identity=replace(self.graph.identity,date=frame['game_date']))))
        self.snapshot_patch.start()
        self.addCleanup(self.snapshot_patch.stop)
        self.authority = ExecutionAuthority(application_id='etc', execution_authorized=True,
            granted_action_types=(self.cap.tool.action_type,), allowed_risk_classes=(ActionRisk(self.cap.tool.risk_class),),
            actor_country_id=0)
        self.service = NativePlayService(self.provider, self.authority, campaign_id='play')
        # This fixture simulates command dispatch; native control protocol tests
        # exercise the real lifecycle methods independently.
        self.claim = Mock(return_value={'active': True})
        def claim(service, **kwargs):
            return self.claim(service, **kwargs)
        claim_patch = patch.object(NativePlayService, 'control_native_ai', new=claim)
        claim_patch.start()
        self.addCleanup(claim_patch.stop)
        retire_patch = patch.object(NativePlayService, 'retire_native_ai', autospec=True,
                                    return_value={'active': False, 'registered': False})
        retire_patch.start()
        self.addCleanup(retire_patch.stop)

    def offer(self):
        with self.provider.using_operator(self.op):
            result = self.service.available_instances(self.cap.tool.action_type)
        self.assertEqual(result['status'], 'native_valid')
        return result['instances'][0]

    def test_unknown_action_feedback_uses_only_current_grants_without_native_calls(self):
        for invalid in ('production_monitoring', 'research_status', '', 'monitor', 'inspect_capabilities', 'query', []):
            with self.subTest(invalid=invalid):
                with self.assertRaisesRegex(ValueError, 'assignment/risk/authority') as failure:
                    self.service.available_instances(invalid)
                message = str(failure.exception)
                self.assertIn('inspect_native_capabilities', message)
                self.assertIn(json.dumps([self.cap.tool.action_type]), message)
        denied = NativePlayService(self.provider, self.authority.model_copy(update={'granted_action_types': ()}), campaign_id='play')
        with self.assertRaises(ValueError) as failure:
            denied.available_instances(self.cap.tool.action_type)
        self.assertIn('values: []', str(failure.exception))
        self.assertNotIn(self.cap.tool.action_type, str(failure.exception))
        self.assertEqual(self.client.checks, 0)
        self.assertEqual(self.op.calls, 0)

    def test_native_domain_effect_hooks_are_injected_at_construction(self):
        self.provider.context['token'] = 'b' * 64
        area = lambda *_: 'physics'
        reader = lambda _: {'save': 'fixture.sav', 'items': []}
        checker = lambda *_: True
        self.provider.enable_native_domain(area_for=area, effect_reader=reader, effect_checker=checker)
        domain = self.provider.native_domain_provider
        self.assertIs(domain.area_for, area)
        self.assertIs(domain.effect_reader, reader)
        self.assertIs(domain.effect_checker, checker)
        self.assertTrue(domain._custom_effect_reader)
        self.assertIs(domain.store, self.store)
        self.assertIs(domain.client, self.client)
        with self.provider.using_operator(self.op):
            self.assertEqual(domain._state(), self.op.status())
        self.assertIsNone(domain.operator)

    def test_native_domain_default_does_not_claim_nonresearch_effects(self):
        self.provider.context['token'] = 'b' * 64
        self.provider.enable_native_domain()
        domain = self.provider.native_domain_provider
        self.assertFalse(domain._custom_effect_reader)
        self.assertIsNone(domain.effect_checker(SimpleNamespace(scope='ordinary_new_building'), {}, {}))

    def test_generated_native_valid_tool_current_query_and_fresh_dispatch(self):
        self.assertIn(self.cap.tool.action_type, {t['action_type'] for t in self.service.capabilities()})
        value = self.offer()
        self.assertEqual(self.client.checks, 1)
        with self.provider.using_operator(self.op):
            result = self.service.execute_instance(value['instance_id'])
        self.assertEqual(result.status, 'confirmed_by_packet', result.model_dump_json())
        self.assertEqual(self.client.checks, 2)
        self.assertEqual(self.op.calls, 1)
        self.claim.assert_called_once_with(self.service)
        evidence=list(self.provider.output.glob('prepare-*/parameter-witness.json'))
        self.assertEqual(len(evidence),1)
        self.assertFalse(json.loads(evidence[0].read_text())['native_validity_reused'])
        dispatch=list(self.provider.output.glob('request-*/parameter-witness.json'))
        self.assertEqual(len(dispatch),1)

    def test_exact_candidate_witness_is_consumed_before_native_preparation(self):
        snapshot=CandidateSnapshot(self.graph,frozen_frame=self.provider._frozen_frame(self.op.status()),
            capture_revision=(1,2,3))
        witness=NativeCandidateService(self.store.recipe).candidates(self.cap.command_name,0,snapshot).candidates[0]
        with patch.object(self.provider,'_capture_revision',return_value=(1,2,3)):
            for incorrect in (
                replace(witness,actor=NativeNode('CCountry',1)),
                replace(witness,snapshot=replace(self.graph.identity,tick=2)),
                replace(witness,values={'country':NativeNode('CCountry',1)}),
                replace(witness,template_version=2),
            ):
                with self.assertRaisesRegex(ValueError,'witness|parameters'):
                    self.provider.prepare(action_type=self.cap.tool.action_type,country_id=0,target={},operator=self.op,
                        parameter_witness=(incorrect,snapshot))
            stale=replace(snapshot,frozen_frame=(20,30,41,None,True))
            with self.assertRaisesRegex(ValueError,'snapshot is stale'):
                self.provider.prepare(action_type=self.cap.tool.action_type,country_id=0,target={},operator=self.op,
                    parameter_witness=(witness,stale))
        with patch.object(self.provider,'_capture_revision',return_value=(1,3,4)):
            with self.assertRaisesRegex(ValueError,'snapshot is stale'):
                self.provider.prepare(action_type=self.cap.tool.action_type,country_id=0,target={},operator=self.op,
                    parameter_witness=(witness,snapshot))
        self.assertEqual(self.client.checks,0)
        self.assertEqual(self.op.calls,0)

    def test_same_date_unpaused_dispatch_freezes_before_claim(self):
        offer = self.offer()
        frame = dict(self.op.status(), paused=False)
        def claim(service, **kwargs):
            self.assertTrue(frame['paused'])
            self.assertEqual(self.op.calls, 0)
        self.claim.side_effect = claim
        with patch.object(self.op, 'status', side_effect=lambda: dict(frame)), \
                patch.object(self.op, 'pause', create=True,
                             side_effect=lambda: frame.update(paused=True) or True) as pause, \
                self.provider.using_operator(self.op):
            result = self.service.execute_instance(offer['instance_id'])
        self.assertEqual(result.status, 'confirmed_by_packet')
        pause.assert_called_once()
        self.claim.assert_called_once_with(self.service)

    def test_claim_failure_never_reaches_broker_post(self):
        offer = self.offer()
        self.claim.side_effect = ValueError('multiplayer_join_attempt')
        with self.provider.using_operator(self.op), self.assertRaisesRegex(ValueError, 'multiplayer_join_attempt'):
            self.service.execute_instance(offer['instance_id'])
        self.assertEqual(self.op.calls, 0)

    def test_revoked_authority_does_not_claim(self):
        offer = self.offer()
        self.service.authority = self.authority.model_copy(update={'execution_authorized': False})
        with self.provider.using_operator(self.op):
            result = self.service.execute_instance(offer['instance_id'])
        self.assertEqual(result.status, 'rejected')
        self.claim.assert_not_called()
        self.assertEqual(self.op.calls, 0)

    def test_reviewed_native_domain_offers_use_broker_semantic_models_offline(self):
        for action_type, target, model in (
            ('start_research', {'area':'physics', 'technology_id':'tech_fixture',
                                'expected_current_technology_id':None}, ResearchTarget),
            ('stop_research', {'area':'physics', 'technology_id':'tech_fixture',
                               'expected_current_technology_id':None}, ResearchTarget),
            ('build_building', {'colony_id':3, 'zone_id':4, 'building_id':'building_fixture'},
             BuildBuildingTarget),
        ):
            with self.subTest(action=action_type):
                parameters = tuple(NativeRuntimeParameter(name=name,
                    parameter_type='uint32' if isinstance(value, int) else 'string',
                    required=True, description='Native semantic input.',
                    **({'minimum':0,'maximum':0xFFFFFFFF} if isinstance(value,int)
                       else {'maximum_length':160}))
                    for name, value in target.items() if name != 'expected_current_technology_id')
                cap = self.cap.model_copy(update={'target':target, 'construction_source':'native_domain',
                    'tool':self.cap.tool.model_copy(update={'action_type':action_type,'parameters':parameters})})
                offer_id = {'start_research':'a', 'stop_research':'b', 'build_building':'c'}[action_type]*32
                offer = {'candidate_id':cap.candidate_id, 'action_type':action_type, 'parameters':target,
                    'snapshot':self.service._snapshot(self.op.status()).model_dump(mode='json')}
                (self.service.offers/(offer_id+'.json')).write_text(json.dumps(offer))
                with patch.object(self.store,'get',return_value=cap), \
                        patch.object(self.service,'_frame',side_effect=AssertionError('No live read for receipt')):
                    action = self.service._offer_action(offer_id)
                    self.assertIsInstance(action.target,model)
                    self.assertEqual(action.target.model_dump(mode='json'),target)
                    restarted = NativePlayService(self.provider,self.authority,campaign_id='play')
                    self.assertEqual(restarted._offer_action(offer_id),action)
                self.assertEqual(self.client.checks,0)
                self.assertEqual(self.op.calls,0)

    def test_reviewed_offer_does_not_weaken_semantic_validation(self):
        offer_id = 'd'*32
        cap = self.cap.model_copy(update={'tool':self.cap.tool.model_copy(update={'action_type':'start_research'})})
        for parameters in (
            {'area':'unknown', 'technology_id':'tech_fixture'},
            {'area':'physics', 'technology_id':'tech_fixture', 'arbitrary_extra':1},
        ):
            with self.subTest(parameters=parameters):
                (self.service.offers/(offer_id+'.json')).write_text(json.dumps({
                    'candidate_id':cap.candidate_id, 'action_type':'start_research', 'parameters':parameters,
                    'snapshot':self.service._snapshot(self.op.status()).model_dump(mode='json')}))
                with patch.object(self.store,'get',return_value=cap), self.assertRaises(ValueError):
                    self.service._offer_action(offer_id)
        self.assertEqual(self.client.checks,0)
        self.assertEqual(self.op.calls,0)

    def test_research_public_parameter_semantics_preserve_durable_offer(self):
        target = {'area':'society', 'technology_id':'tech_fixture',
                  'expected_current_technology_id':None}
        cap = self.cap.model_copy(update={'target':target})
        row = self.service._record_offer('start_research', cap, self.op.status(),
            {'verification_state':'native_valid', 'execution_observed':False},
            {'strategy':'native_domain'})
        durable = json.loads((self.service.offers/(row['instance_id']+'.json')).read_text())
        self.assertEqual(durable['parameters'], target)
        self.assertEqual(row['parameters'], target)
        self.assertEqual(row['parameter_semantics']['decision_owner'], 'Economy Department')
        self.assertIn('not the observed current selection', row['parameter_semantics']['technology_id'])
        self.assertNotIn('parameter_semantics', durable)
        self.assertEqual(self.op.calls, 0)
        self.assertEqual(self.client.checks, 0)

    def test_native_domain_uses_its_semantic_enumerator_not_flat_sdk_fields(self):
        native = self.cap.model_copy(update={'construction_source':'native_domain'})
        domain=SimpleNamespace(native_suspended=False)
        def candidates(**kwargs):
            self.assertEqual(kwargs['country_id'],0)
            return {'candidates':[self.cap], 'sources':[{'strategy':'native_domain'}],
                'rejected':[], 'evaluated':2, 'next_offset':2, 'candidate_count':3}
        domain.candidate_page=candidates
        self.provider.native_domain_provider=domain
        with patch.object(self.store,'contracts',return_value=(('native_valid',native),)), \
                patch('iag.stellaris.execution.native_play.current_variant_targets',
                      side_effect=AssertionError('Semantic fields are not SDK offsets')), \
                patch.object(self.service,'capabilities',return_value=[{
                    'action_type':self.cap.tool.action_type,'execution_ready':True,
                    'verification_state':'native_valid','execution_observed':False}]), \
                patch.object(self.service,'_instance_result',side_effect=lambda _action,result:result):
            with self.provider.using_operator(self.op):
                result=self.service.available_instances(self.cap.tool.action_type,limit=1)
        self.assertEqual(len(result['instances']),1)
        self.assertEqual(result['evaluated'],2)
        self.assertEqual(result['next_offset'],2)
        self.assertEqual(self.op.calls,0)

    def test_advertised_pipeline_uses_same_contract_and_keeps_post_serial(self):
        self.op.catalog = SimpleNamespace(request_pipeline_limit=8)
        def validate_many(*, catalog, requests):
            return tuple(self.client.validate_constraint_candidate(**request) for request in requests)
        with patch.object(self.client, 'validate_constraint_candidates', side_effect=validate_many, create=True) as batch:
            value = self.offer()
        self.assertEqual(batch.call_count, 1)
        self.assertEqual(self.client.checks, 1)
        self.assertEqual(self.op.calls, 0)
        with self.provider.using_operator(self.op):
            result = self.service.execute_instance(value['instance_id'])
        self.assertEqual(result.status, 'confirmed_by_packet')
        self.assertEqual(self.op.calls, 1)

    def test_native_enumerator_can_discover_without_historical_contract_or_live_flag(self):
        from unittest.mock import Mock

        domain = SimpleNamespace(native_suspended=False, candidate_page=Mock(),
            command_for_action=Mock(return_value='native_fixture'),
            command_candidate_page=Mock(return_value={'candidates':[self.cap],
                'sources':[{'strategy':'native_domain'}], 'rejected':[],
                'evaluated':1, 'next_offset':None, 'candidate_count':1}))
        self.provider.native_domain_provider = domain
        with patch.object(self.store, 'contracts', return_value=()), patch.object(
            self.service, 'capabilities', return_value=[{'action_type':self.cap.tool.action_type,
                'execution_ready':False, 'verification_state':'native_valid', 'execution_observed':False}]), \
                patch.object(self.service, '_instance_result', side_effect=lambda _action,result:result):
            with self.provider.using_operator(self.op):
                result = self.service.available_instances(self.cap.tool.action_type)
                self.assertEqual(len(result['instances']), 1)
                self.assertEqual(result['status'], 'native_valid')
                with self.assertRaisesRegex(ValueError, 'assignment/risk/authority'):
                    self.service.available_instances('unauthorized_action')
        domain.command_for_action.assert_called_once_with(self.cap.tool.action_type)
        domain.command_candidate_page.assert_called_once()
        domain.candidate_page.assert_not_called()
        self.assertEqual(self.op.calls, 0)

    def test_unadvertised_enumerator_does_not_enable_unavailable_contract(self):
        from unittest.mock import Mock

        domain = SimpleNamespace(command_for_action=Mock(return_value=None))
        self.provider.native_domain_provider = domain
        with patch.object(self.service, 'capabilities', return_value=[{
            'action_type':self.cap.tool.action_type, 'execution_ready':False}]), \
                patch.object(self.service, '_instance_result', side_effect=lambda _action,result:result):
            result = self.service.available_instances(self.cap.tool.action_type)
        self.assertEqual(result['reason'], 'invocation_path_unavailable')
        self.assertEqual(result['instances'], [])
        self.assertEqual(self.op.calls, 0)

    def test_terminal_result_survives_restart_without_status_or_post(self):
        offer = self.offer()
        with self.provider.using_operator(self.op):
            first = self.service.execute_instance(offer['instance_id'])
        _COMPLETED_REQUESTS.clear()
        reopened = NativeCapabilityStore(self.store.path, self.store.context)
        self.provider.store = reopened
        restarted = NativePlayService(self.provider, self.authority, campaign_id='play')
        # No operator exists after restart. Durable truth must not inspect state.
        repeated = restarted.execute_instance(offer['instance_id'])
        self.assertEqual(repeated, first)
        self.assertEqual(self.op.calls, 1)
        self.claim.assert_called_once_with(self.service)

    def test_page_preflight_failure_closes_evidence_without_native_isolation(self):
        from iag.stellaris.execution.native_runtime import NativeValidationNotStarted
        with patch.object(self.client, 'validate_constraint_candidates',
                side_effect=NativeValidationNotStarted('invalid page'), create=True):
            results = self.provider.prepare_many(action_type=self.cap.tool.action_type,
                country_id=0, targets=[{}, {}], operator=self.op)
        self.assertTrue(all(isinstance(r, NativeValidationNotStarted) for r in results))
        self.assertFalse(self.provider.native_suspended)
        self.assertEqual(self.client.checks, 0)
        self.assertEqual(self.op.calls, 0)
        completed = list(self.provider.output.glob('prepare-*/native-completed.json'))
        self.assertEqual(len(completed), 2)
        for path in completed:
            row = json.loads(path.read_text())
            self.assertEqual(row['result']['status'], 'not_started')
            self.assertFalse(row['native_request_sent'])
        self.assertFalse(list(self.provider.output.glob('prepare-*/native-uncertain.json')))

    def test_reservation_crash_survives_restart_and_never_posts(self):
        offer = self.offer()
        path = self.service.offers / (offer['instance_id'] + '.json')
        # Capture the exact action fingerprint without entering the Broker.
        with patch.object(self.service.broker, 'execute') as call:
            with self.provider.using_operator(self.op):
                self.service.execute_instance(offer['instance_id'])
        action = call.call_args.args[0]
        self.store.reserve_broker(action.request_id, self.service.broker._fingerprint(action))
        _COMPLETED_REQUESTS.clear()
        service = NativePlayService(self.provider, self.authority, campaign_id='play')
        outcome = service.execute_instance(json.loads(path.read_text())['instance_id'])
        self.assertEqual(outcome.status, 'rejected')
        self.assertEqual(outcome.outcome_tier, 'rejected_before_post')
        self.assertEqual(outcome.evidence['reason'], 'not_submitted')
        self.assertFalse(outcome.evidence['automatic_retry_permitted'])
        with self.assertRaisesRegex(ValueError, 'closed before native reserve'):
            self.store.reserve(action.request_id, self.cap, 0, self.cap.target)
        self.assertEqual(self.op.calls, 0)

    def test_read_only_receipt_advances_from_authoritative_native_row_without_replay(self):
        offer = self.offer()
        with patch.object(self.service.broker, 'execute') as call:
            with self.provider.using_operator(self.op):
                self.service.execute_instance(offer['instance_id'])
        action = call.call_args.args[0]
        fingerprint = self.service.broker._fingerprint(action)
        self.store.reserve_broker(action.request_id, fingerprint)
        self.store.reserve(action.request_id, self.cap, 0, self.cap.target)
        pending = receipt(self.cap)
        pending.update(execution_dispatch_observed=False, executed=False, postcondition_verified=False, effect_query=None)
        self.store.finish(action.request_id, self.cap, pending)
        value = self.service.inspect_receipt(instance_id=offer['instance_id'])
        self.assertEqual(value.outcome_tier, 'accepted_unverified')
        self.store.finish_broker(action.request_id, fingerprint, value.model_dump(mode='json'))
        observed = receipt(self.cap)
        observed.update(postcondition_verified=False, effect_query=None)
        self.store.finish(action.request_id, self.cap, observed)
        value = self.service.inspect_receipt(request_id=action.request_id)
        self.assertEqual(value.outcome_tier, 'dispatched')
        self.assertEqual(value.status, 'execution_observed')
        from iag.applications.native_tools import receipt_payload
        payload = receipt_payload(value)
        self.assertTrue(payload['success'])
        self.assertFalse(payload['effect_verified'])
        from iag.core.application_plan import _execution_is_provisional, _provisional_resolution
        self.assertTrue(_execution_is_provisional(payload))
        self.assertEqual(_provisional_resolution({'/run_id': action.request_id,
            '/state': 'confirmed_by_packet', '/outcome_tier': 'dispatched'}, action.request_id)[0], 'pending')
        self.store.finish(action.request_id, self.cap, receipt(self.cap))
        _COMPLETED_REQUESTS.clear()
        value = self.service.execute_instance(offer['instance_id'])
        self.assertEqual(value.outcome_tier, 'effect_verified')
        self.assertTrue(receipt_payload(value)['effect_verified'])
        self.assertEqual(self.op.calls, 0)
        self.assertEqual(self.client.checks, 1)

    def test_compiled_native_lane_does_not_infer_no_post_from_absent_recovered_row(self):
        offer = self.offer()
        action = self.service._offer_action(offer['instance_id'])
        fingerprint = self.service.broker._fingerprint(action)
        self.store.reserve_broker(action.request_id, fingerprint, source='compiled')
        snapshot = self.service.broker._result(action, 'confirmed_by_packet')
        self.store.finish_broker(action.request_id, fingerprint, snapshot.model_dump(mode='json'))
        outcome = self.service.inspect_receipt(instance_id=offer['instance_id'])
        self.assertEqual(outcome.outcome_tier, 'effect_verified')
        self.assertEqual(outcome.status, 'confirmed_by_packet')
        with self.store._connect() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM native_broker_closed_before_post WHERE request_id=?',
                                        (action.request_id,)).fetchone())
        self.assertEqual(self.op.calls, 0)
        self.assertEqual(self.client.checks, 1)

    def test_registered_play_gap_is_observed_and_instance_success_is_measured(self):
        self.offer()
        from iag.stellaris.execution.capability_gaps import CapabilityGapLedger
        ledger = CapabilityGapLedger(self.store.path.with_name(self.store.path.stem+'.gaps-'+
            catalog_fingerprint(self.sdk)+'.sqlite'), self.sdk)
        row = ledger.snapshot()['commands'][0]
        self.assertEqual(row['primary_gap'], 'registered')
        self.assertEqual(row['assessment']['current_native_valid_instances'], 1)
        self.assertEqual(row['assessment_basis'], 'observed')
        self.service._instance_result(self.cap.tool.action_type,
            {'status': 'resolver_gap', 'reason': 'exact_current_source_missing', 'instances': []})
        row = ledger.snapshot()['commands'][0]
        self.assertEqual(row['primary_gap'], 'instantiation_gap')
        self.assertEqual(ledger.snapshot()['ranked_backlog'][0]['work'], 'instance_source')

    def test_date_change_reprepares_but_changed_actor_cannot_post(self):
        value = self.offer()
        with patch.object(self.op, 'status', return_value={**self.op.status(), 'game_date': 43}):
            original = self.client.validate_constraint_candidate
            def valid_now(**kwargs):
                return original(**kwargs).model_copy(update={'game_date_before': 43, 'game_date_after': 43})
            with patch.object(self.client, 'validate_constraint_candidate', side_effect=valid_now):
                with self.provider.using_operator(self.op):
                    outcome = self.service.execute_instance(value['instance_id'])
        self.assertNotEqual(outcome.status, 'rejected', outcome.model_dump_json())
        self.assertEqual(self.op.calls, 1)
        self.assertGreaterEqual(self.client.checks, 3)
        other = NativePlayService(self.provider, self.authority.model_copy(update={'actor_country_id': 1}),
                                  campaign_id='play')
        with self.provider.using_operator(self.op):
            self.assertEqual(other.execute_instance(value['instance_id'], request_id='other-country').status, 'rejected')
        self.assertEqual(self.op.calls, 1)

    def test_disappeared_target_on_new_day_returns_reprepare_reason_without_post(self):
        value = self.offer()
        with patch.object(self.op, 'status', return_value={**self.op.status(), 'game_date': 43}), patch.object(
                self.provider, 'prepare', side_effect=ValueError('exact_generation_missing')):
            with self.provider.using_operator(self.op):
                outcome = self.service.execute_instance(value['instance_id'])
        self.assertEqual(outcome.status, 'rejected')
        self.assertIn('exact_generation_missing', outcome.evidence['error'])
        self.assertEqual(self.op.calls, 0)

    def test_user_pause_observation_never_implies_pause_ownership(self):
        op = NativePlayOperator.__new__(NativePlayOperator)
        op.context = self.context
        self.assertTrue(op.owns_frozen_fixture(self.op.status()))
        with patch.object(op, 'status', return_value=self.op.status()), patch(
                'iag.stellaris.execution.native_operations.request') as request:
            self.assertFalse(op.resume())
            request.assert_not_called()

    def test_unknown_scalar_is_gap_not_historical_parameter_domain(self):
        binding = B(field='scalar', storage_kind='u32', reference_type='', value=123)
        cap = generated_capability(self.store.context, 'scalar_fixture', 'CFixture',
            (*self.cap.bindings, binding), 'country')
        sdk = {**self.sdk, 'commands': [{**self.sdk['commands'][0], 'fields': [
            *self.sdk['commands'][0]['fields'], {'name': 'scalar', 'kind': 'u32'}]}]}
        self.assertIn('scalar',str(sdk))
        with self.assertRaisesRegex(InstanceSourceGap, 'recipe_missing'):
            current_targets(NativeCandidateService(self.store.recipe),CandidateSnapshot(self.graph),cap,0)

    def test_changed_semantic_payload_does_not_reuse_durable_request(self):
        value = self.offer()
        with self.provider.using_operator(self.op):
            self.service.execute_instance(value['instance_id'])
        _COMPLETED_REQUESTS.clear()
        other = NativePlayService(self.provider,
            self.authority.model_copy(update={'permission_revision': 1}), campaign_id='play')
        with self.assertRaises((IdempotencyConflict, ValueError)):
            other.execute_instance(value['instance_id'])
        self.assertEqual(self.op.calls, 1)

    def test_post_return_session_loss_quarantines_without_replaying_incomplete_receipt(self):
        self.store.reserve('post-returned', self.cap, 0, self.cap.target)
        before = self.store.indeterminate('post-returned', self.cap, 'Post returned; dispatch not yet observed')
        pending = self.store.pending()[0]
        self.provider.context = {**self.context, 'executable': '/exact/stellaris'}
        with patch('iag.stellaris.execution.native_process.check_process',
                   side_effect=SessionChanged('Exact game identity no longer exists')):
            self.assertIsNone(self.provider.reconcile(self.op, pending))
            self.assertIsNone(self.provider.reconcile(self.op, pending))
        self.assertTrue(self.provider.native_suspended)
        incident = self.store.execution_quarantines()[self.store.variant_identity(self.cap)]
        evidence = json.loads(Path(incident['source']).read_text())
        self.assertEqual(evidence['window'], 'Post_through_first_dispatch_pass')
        self.assertFalse(evidence['retry_permitted'])
        self.assertEqual(len(list(self.provider.output.glob('lost-dispatch-*.json'))), 1)
        self.assertEqual(self.store.recorded_response('post-returned', self.cap, 0, self.cap.target), before)
        self.assertEqual(self.op.calls, 0)

    def test_current_country_members_replace_every_historical_object_example(self):
        cap = generated_capability(self.store.context, 'colony_fixture', 'CFixture', (
            *self.cap.bindings, B(field='colony', storage_kind='ref', reference_type='CColony', value=99)), 'country')
        recipe=CommandRecipe(command=cap.command_name,build=self.recipe.build,sdk=self.recipe.sdk,
            relation_schema_sha256=self.recipe.relation_schema_sha256,version=1,fields=(
                self.recipe.fields[0],RecipeField(name='colony',storage_kind='ref',native_type='CColony',
                    role='owned',source='relation',constraints=(RecipeConstraint(anchor='$actor',
                        hops=(RecipeHop(owner_class='CCountry',token_path=(100,),element_class='CColony'),),
                        evidence=(RecipeEvidence(source='oracle_table',references=('fixture',)),)),))))
        self.store.put_recipe(recipe)
        for actor, fullref in ((0, 16777219), (1, 33554436)):
            node,target=NativeNode('CCountry',actor),NativeNode('CColony',fullref)
            edge=RelationEdge(node,target,(100,),0,(0,4),'b'*64,(1,))
            graph=replace(self.graph,actor=node,objects={node:'b'*64},members={
                (node,(100,)):NativeCollection(node,(100,),'CColony','list',(edge,),True,())})
            with patch.object(self.world,'country_colonies',create=True,side_effect=AssertionError('No raw membership read')):
                page=current_targets(NativeCandidateService(self.store.recipe),CandidateSnapshot(graph),cap,actor)
            self.assertEqual(page['targets'], [{'field_colony': fullref}])
            self.assertNotIn(99, page['targets'][0].values())

    def test_deleted_recipe_is_a_play_gap_without_native_validation_or_fallback(self):
        self.snapshot_patch.stop()
        with self.store._connect() as db:
            db.execute('DELETE FROM native_command_recipes')
        with self.provider.using_operator(self.op):
            result=self.service.available_instances(self.cap.tool.action_type)
        self.assertEqual(result['status'],'resolver_gap')
        self.assertEqual(result['reason'],'instantiation_gap:recipe_missing')
        self.assertEqual(self.client.checks,0)
        self.assertEqual(self.op.calls,0)

    def test_instance_limit_does_not_skip_unprepared_page_members_and_new_tick_revalidates(self):
        cap = generated_capability(self.store.context,'colony_fixture','CFixture',(
            *self.cap.bindings,B(field='colony',storage_kind='ref',reference_type='CColony',value=99)),'country')
        recipe = self.recipe.model_copy(update={'command':cap.command_name,'fields':(
            self.recipe.fields[0],RecipeField(name='colony',storage_kind='ref',native_type='CColony',
                role='owned',source='relation',constraints=(RecipeConstraint(anchor='$actor',
                    hops=(RecipeHop(owner_class='CCountry',token_path=(100,),element_class='CColony'),),
                    evidence=(RecipeEvidence(source='oracle_table',references=('fixture',)),)),)))})
        self.store.put_recipe(recipe)
        members = [NativeNode('CColony',0x1000000+i) for i in range(1,7)]
        edges = tuple(RelationEdge(self.root,node,(100,),i,(i*4,i*4+4),'b'*64,(1,))
                      for i,node in enumerate(members))
        self.graph=replace(self.graph,members={(self.root,(100,)):NativeCollection(
            self.root,(100,),'CColony','list',edges,True,())})
        checks=[]
        def prepare(**kwargs):
            checks.append(kwargs['target']['field_colony'])
            return cap.model_copy(update={'target':kwargs['target']})
        with patch.object(self.service,'capabilities',return_value=[{
                'action_type':cap.tool.action_type,'execution_ready':True,
                'verification_state':'native_valid','execution_observed':False}]), \
                patch.object(self.store,'contracts',return_value=(('native_valid',cap),)), \
                patch.object(self.service,'_instance_result',side_effect=lambda _action,result:result), \
                patch.object(self.provider,'prepare',side_effect=prepare), \
                self.provider.using_operator(self.op):
            first=self.service.available_instances(cap.tool.action_type,limit=2,budget=6)
            self.assertEqual(first['next_offset'],2)
            self.assertEqual(checks,[node.reference for node in members[:2]])
            self.graph=replace(self.graph,identity=replace(self.graph.identity,tick=2))
            second=self.service.available_instances(cap.tool.action_type,offset=2,
                continuation=first['continuation'],limit=2,budget=6)
            self.assertEqual(second['next_offset'],4)
            self.assertEqual(checks,[node.reference for node in members[:4]])
            for instance in second['instances']:
                self.assertEqual(instance['parameter_sources']['candidate_witness']['snapshot']['tick'],2)
            # A newly available member must not be silently skipped using an
            # old position. No cached native result authorizes another query.
            self.graph=replace(self.graph,members={(self.root,(100,)):NativeCollection(
                self.root,(100,),'CColony','list',edges[1:],True,())})
            changed=self.service.available_instances(cap.tool.action_type,offset=4,
                continuation=second['continuation'],limit=2,budget=6)
            self.assertEqual(changed['status'],'resolver_gap')
            self.assertIn('domain changed',changed['reason'])
            self.assertEqual(checks,[node.reference for node in members[:4]])
        self.assertEqual(self.op.calls,0)
