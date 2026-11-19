from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock

from iag.stellaris.execution.native_domain import NativeDomainProvider


class NativePreparationFeedbackTests(TestCase):
    def setUp(self):
        self.target = {'colony_id': 0, 'zone_id': 1, 'building_id': 'building_research_lab_1'}
        self.identity = 'country=0;colony=0;zone=1;building=building_research_lab_1;mode=new'
        self.candidate = SimpleNamespace(
            tool=SimpleNamespace(action_type='build_building'),
            construction_source='native_domain', command_name='add_buildable_to_queue_command',
            actor_country_id=0, target=self.target, candidate_index=103,
            native_identity=self.identity)
        self.provider = NativeDomainProvider.__new__(NativeDomainProvider)
        self.provider.store = SimpleNamespace(path=Path('unused.sqlite'),
            contracts=lambda: [('contract', self.candidate)], candidates=lambda: [self.candidate])
        self.provider._candidate_catalog = lambda: SimpleNamespace(semantic_validation_sources=('native_domain',))
        self.page = {'candidates': [], 'rejected': []}
        self.provider._semantic_candidate_page = Mock(return_value=self.page)

    def prepare(self):
        return self.provider.prepare(action_type='build_building', country_id=0, target=self.target)

    def test_exact_rejection_keeps_native_reason(self):
        reason = '\x13trigger_no\x13 \x11RLacking\x11! \x11R\x13minerals|1 370\x11!'
        self.page['rejected'] = [dict(status='native_invalid', native_rule_false=True,
            candidate_identity=self.identity, reason=reason)]
        with self.assertRaises(ValueError) as caught:
            self.prepare()
        self.assertIn(reason, str(caught.exception))
        self.assertEqual(self.provider._semantic_candidate_page.call_count, 1)

    def test_reordered_position_does_not_attribute_another_targets_reason(self):
        self.page['rejected'] = [dict(status='native_invalid', native_rule_false=True,
            candidate_identity=self.identity.replace('zone=1', 'zone=2'), reason='unrelated failure')]
        with self.assertRaises(ValueError) as caught:
            self.prepare()
        self.assertNotIn('unrelated failure', str(caught.exception))
        self.assertIn('rediscover', str(caught.exception))

    def test_not_started_is_not_native_illegality(self):
        self.page['rejected'] = [dict(status='not_started', native_rule_false=False, reason='budget')]
        with self.assertRaisesRegex(ValueError, 'remains unevaluated'):
            self.prepare()

    def test_valid_exact_target_still_returns_current_candidate(self):
        current = SimpleNamespace(target=dict(self.target))
        self.page['candidates'] = [current]
        self.assertIs(self.prepare(), current)

    def test_unclassified_failure_without_identity_does_not_gain_a_cause(self):
        self.page['rejected'] = [dict(status='native_invalid', native_rule_false=True, reason='unbound cause')]
        with self.assertRaises(ValueError) as caught:
            self.prepare()
        self.assertNotIn('unbound cause', str(caught.exception))
