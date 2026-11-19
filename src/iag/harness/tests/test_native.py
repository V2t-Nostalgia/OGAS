import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from iag.applications.native_tools import INSTANCES, NativeApplicationToolbox
from iag.harness.contracts import AgentRole
from iag.harness.native import NativeHarnessAdapter
from iag.harness.tools import LazyToolRegistry, ModelToolSession


class NativeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.service = Mock(campaign_id='world', authority=SimpleNamespace(
            actor_country_id=16777219, application_id='fleet_operations'))
        self.adapter = NativeHarnessAdapter({('world', '16777219', 'fleet_operations'): self.service},
            application_id='fleet_operations', domain='military')
        self.request = SimpleNamespace(session_id='world', country_id='16777219',
            application_id='fleet_operations', arguments={'instance_id': 'a'*32},
            idempotency_key='intent', action_type='native_fixture')
        self.service._offer_action.return_value = SimpleNamespace(action_type='native_fixture')

    def outcome(self, tier):
        return Mock(outcome_tier=tier, run_id='harness-receipt', evidence={}, model_dump=Mock(return_value={'outcome_tier': tier}))

    def test_loaded_instance_schema_preserves_current_application_action_domain(self):
        self.service.capabilities.return_value = [
            {'action_type': 'move_fleet', 'description': 'Move a controlled fleet'},
            {'action_type': 'native_fixture', 'description': 'Fixture'},
        ]
        registry = LazyToolRegistry(self.adapter)
        session = ModelToolSession(registry, session_id='world', country_id='16777219', role=AgentRole.MILITARY)
        loaded = session.handle('load_tools', {'names': ['inspect_native_instances']})
        schema = loaded['schemas'][0]
        self.assertEqual(schema['function']['parameters']['properties']['action_type']['enum'],
                         ['move_fleet', 'native_fixture'])
        base = Mock(tool_names=(), schemas=Mock(return_value=[]))
        toolbox = NativeApplicationToolbox(base, self.service, allow_execute=False)
        self.assertIn(schema, toolbox.schemas())
        self.assertNotIn('enum', INSTANCES['function']['parameters']['properties']['action_type'])
        self.assertFalse(any(t['function']['name'] == 'execute_native_instance' for t in session.schemas()))
        self.service.available_instances.assert_not_called()
        self.service.execute_instance.assert_not_called()

        self.service.capabilities.return_value = [{'action_type': 'new_contract', 'description': 'New'}]
        registry.invalidate_catalog('world', '16777219')
        refreshed = ModelToolSession(registry, session_id='world', country_id='16777219', role=AgentRole.MILITARY)
        result = refreshed.handle('load_tools', {'names': ['inspect_native_instances']})
        self.assertEqual(result['schemas'][0]['function']['parameters']['properties']['action_type']['enum'],
                         ['new_contract'])

    def test_no_instance_query_when_no_actions_are_assigned(self):
        self.service.capabilities.return_value = []
        tools = self.adapter.catalog(session_id='world', country_id='16777219')
        self.assertEqual({tool.name for tool in tools}, {'inspect_native_capabilities', 'inspect_native_receipt'})
        self.service.available_instances.assert_not_called()
        self.service.execute_instance.assert_not_called()

    def test_general_application_queries_are_not_department_gateways(self):
        self.adapter.domain = 'general'
        self.service.capabilities.return_value = [
            {'action_type': 'form_research_agreement', 'description': 'Propose one agreement'},
        ]
        registry = LazyToolRegistry(self.adapter)
        for role in (AgentRole.DIPLOMACY, AgentRole.ECONOMY, AgentRole.MILITARY):
            with self.subTest(role=role):
                found = registry.search(session_id='world', country_id='16777219',
                                        role=role, query=role.value)
                self.assertEqual(found, [])
        self.service.available_instances.assert_not_called()
        self.service.execute_instance.assert_not_called()

    def test_query_tags_do_not_change_specialized_role_scope_or_empty_grants(self):
        self.service.capabilities.return_value = []
        registry = LazyToolRegistry(self.adapter)
        self.assertEqual(registry.search(session_id='world', country_id='16777219',
                                        role=AgentRole.ECONOMY, query='military'), [])
        self.adapter.domain = 'general'
        registry.invalidate_catalog()
        found = registry.search(session_id='world', country_id='16777219',
                                role=AgentRole.DIPLOMACY, query='diplomacy')
        self.assertEqual(found, [])
        self.service.available_instances.assert_not_called()
        self.service.execute_instance.assert_not_called()

    def test_dispatch_is_not_effect_and_verification_is_read_only(self):
        self.service.execute_instance.return_value = self.outcome('dispatched')
        receipt = self.adapter.submit(self.request)
        self.assertTrue(receipt.accepted)
        self.assertFalse(receipt.verified)
        self.service.execute_recorded_instance.return_value = self.outcome('dispatched')
        self.assertEqual(self.adapter.verify(self.request, receipt).state, 'pending')
        self.service.execute_recorded_instance.return_value = self.outcome('effect_verified')
        self.assertTrue(self.adapter.verify(self.request, receipt).verified)
        self.assertEqual(self.service.execute_instance.call_count, 1)

    def test_uncertain_is_not_a_failed_post_and_never_silently_retried(self):
        self.service.execute_instance.return_value = self.outcome('indeterminate')
        with self.assertRaisesRegex(RuntimeError, 'without replay'):
            self.adapter.submit(self.request)
        self.assertEqual(self.service.execute_instance.call_count, 1)

    def test_scatter_effect_does_not_release_requested_rendezvous_dependencies(self):
        self.request.action_type = 'native_queue_fleet_order_command'
        self.service._offer_action.return_value.action_type = self.request.action_type
        self.service.execute_instance.return_value = self.outcome('dispatched')
        receipt = self.adapter.submit(self.request)
        self.service.verify_movement_instance.return_value = {
            'verified': True, 'state': 'verified', 'reason': 'native_completion',
            'actual_system_id': 21, 'requested_destination_system_id': 20,
            'requested_destination_reached': False}
        result = self.adapter.verify(self.request, receipt)
        self.assertFalse(result.verified)
        self.assertEqual(result.state, 'failed')
        self.assertEqual(result.evidence['outcome_tier'], 'effect_verified')
        self.assertFalse(result.evidence['strategic_target_reached'])
        self.service.verify_movement_instance.return_value['requested_destination_reached'] = True
        self.assertTrue(self.adapter.verify(self.request, receipt).verified)
        self.assertEqual(self.service.execute_instance.call_count, 1)

    def test_prior_world_dispatch_remains_pending_without_stale_offer_replay(self):
        from iag.harness.contracts import SubmissionReceipt
        self.service.provider.context = {'world_identity': 300, 'instance_id': 400}
        native = dict(outcome_tier='dispatched', run_id='old-receipt', campaign_id='world',
            application_id='fleet_operations', evidence=dict(action_type='native_fixture',
                backend_evidence=dict(outcome_tier='dispatched', execution_receipt=dict(
                    before={'country_id': 16777219, 'world_identity': 100, 'instance_id': 200}))))
        receipt = SubmissionReceipt(accepted=True, verified=False, run_id='old-receipt',
            evidence={'instance_id': 'a'*32, 'native_result': native})
        result = self.adapter.verify(self.request, receipt)
        self.assertEqual(result.state, 'pending')
        self.assertFalse(result.verified)
        self.service.execute_recorded_instance.assert_not_called()
        self.service.execute_instance.assert_not_called()
        self.assertEqual(receipt.evidence['native_result'], native)

        self.service.provider.context = {'world_identity': 100, 'instance_id': 200}
        self.service.execute_recorded_instance.side_effect = FileNotFoundError('missing current offer')
        with self.assertRaises(FileNotFoundError):
            self.adapter.verify(self.request, receipt)
        self.service.provider.context = {'world_identity': 300, 'instance_id': 400}
        native['evidence']['backend_evidence']['execution_receipt']['before']['country_id'] = 0
        with self.assertRaises(FileNotFoundError):
            self.adapter.verify(self.request, receipt)

    def test_queries_cannot_post_or_cross_country_scope(self):
        with self.assertRaises(KeyError):
            self.adapter.invoke(session_id='world', country_id='0', name='inspect_native_capabilities', arguments={})
        with self.assertRaisesRegex(ValueError, 'cannot execute'):
            self.adapter.invoke(session_id='world', country_id='16777219', name='execute_native_instance', arguments={})
        self.service.execute_instance.assert_not_called()

    def test_capability_query_explains_the_same_offer_contract_as_catalog(self):
        raw = {'action_type': 'native_fixture', 'description': 'Observed command',
               'parameters': [{'name': 'semantic_field'}], 'candidate_ids': ['historical']}
        self.service.capabilities.return_value = [raw]
        result = self.adapter.invoke(session_id='world', country_id='16777219',
                                     name='inspect_native_capabilities', arguments={})
        action = next(tool for tool in self.adapter.catalog(session_id='world', country_id='16777219')
                      if not tool.read_only)
        self.assertEqual(result['capabilities'], [raw])
        self.assertEqual(result['plan_actions'][0]['arguments_schema'], action.parameters)
        self.assertEqual(result['plan_actions'][0]['action_type'], action.name)
        self.assertEqual(action.parameters['required'], ['instance_id'])
        self.assertIn('not executable handles', result['planning_policy'])
        self.service.execute_instance.assert_not_called()
        self.service.available_instances.assert_not_called()
