import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import ExecutionAuthority, IdempotencyConflict, _COMPLETED_REQUESTS
from iag.stellaris.execution.capability_provider import capability_context
from iag.stellaris.execution.native_capabilities import NativeCapabilityStore, generated_capability
from iag.stellaris.execution.native_instances import current_targets, InstanceSourceGap
from iag.stellaris.execution.native_operations import NativePlayOperator
from iag.stellaris.execution.native_process import SessionChanged
from iag.stellaris.execution.native_play import NativePlayProvider, NativePlayService
from iag.stellaris.execution.native_runtime import NativeProbeBinding as B, NativeRecoveredCapabilityTransport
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
        self.authority = ExecutionAuthority(application_id='etc', execution_authorized=True,
            granted_action_types=(self.cap.tool.action_type,), allowed_risk_classes=(ActionRisk(self.cap.tool.risk_class),),
            actor_country_id=0)
        self.service = NativePlayService(self.provider, self.authority, campaign_id='play')

    def offer(self):
        with self.provider.using_operator(self.op):
            result = self.service.available_instances(self.cap.tool.action_type)
        self.assertEqual(result['status'], 'native_valid')
        return result['instances'][0]

    def test_generated_native_valid_tool_current_query_and_fresh_dispatch(self):
        self.assertIn(self.cap.tool.action_type, {t['action_type'] for t in self.service.capabilities()})
        value = self.offer()
        self.assertEqual(self.client.checks, 1)
        with self.provider.using_operator(self.op):
            result = self.service.execute_instance(value['instance_id'])
        self.assertEqual(result.status, 'confirmed_by_packet', result.model_dump_json())
        self.assertEqual(self.client.checks, 2)
        self.assertEqual(self.op.calls, 1)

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
        with self.assertRaisesRegex(InstanceSourceGap, 'parameter_domain_missing'):
            current_targets(self.world, sdk, cap, 0)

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
        sdk = {**self.sdk, 'commands': [{**self.sdk['commands'][0], 'fields': [
            *self.sdk['commands'][0]['fields'], {'name': 'colony', 'kind': 'ref', 'ref': 'CColony'}]}]}
        for actor, fullref in ((0, 16777219), (1, 33554436)):
            with patch.object(self.world, 'country_colonies', create=True, return_value=[fullref]) as query:
                page = current_targets(self.world, sdk, cap, actor)
            query.assert_called_once_with(actor)
            self.assertEqual(page['targets'], [{'field_colony': fullref}])
            self.assertNotIn(99, page['targets'][0].values())
