import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from iag.harness.native import NativeHarnessAdapter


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

    def test_queries_cannot_post_or_cross_country_scope(self):
        with self.assertRaises(KeyError):
            self.adapter.invoke(session_id='world', country_id='0', name='inspect_native_capabilities', arguments={})
        with self.assertRaisesRegex(ValueError, 'cannot execute'):
            self.adapter.invoke(session_id='world', country_id='16777219', name='execute_native_instance', arguments={})
        self.service.execute_instance.assert_not_called()
