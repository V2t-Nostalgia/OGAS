import tempfile
import unittest
from pathlib import Path

from iag.stellaris.execution.capability_gaps import CapabilityGapLedger


def command(name, native_type='CFleet'):
    return {'class': 'C' + name, 'token_name': name, 'factory': 1, 'vtable': 2, 'size': 32,
        'is_valid': 3, 'deleting_destructor': 4, 'lifecycle_probe_safe': True,
        'fields': [{'name': 'subject', 'kind': 'ref', 'ref': native_type,
                    'confidence': 'direct_dataflow', 'linux_off': 28}]}


class GapLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.sdk = {'build_id': 'fixture', 'platform': 'linux-x86_64', 'commands': [
            command('fleet_a'), command('fleet_b'), command('leader', 'CLeader'), command('waiting')]}
        self.path = Path(self.temp.name) / 'gaps.sqlite'
        self.ledger = CapabilityGapLedger(self.path, self.sdk)

    def test_one_gap_per_type_shared_fanout_and_restart(self):
        assessments = {'fleet_a': {'status': 'resolver_gap', 'reason': 'missing_query:CFleet'},
                       'fleet_b': {'status': 'resolver_gap', 'reason': 'missing_query:CFleet'},
                       'waiting': {'status': 'rule_not_satisfied', 'reason': 'not_unlocked'}}
        value = self.ledger.refresh(assessments=assessments, provenance={'world': 42})
        self.assertEqual(len(value['commands']), 4)
        self.assertEqual(value['ranked_backlog'][0]['fan_out'], 2)
        self.assertEqual(value['funnel']['primary_gaps']['state_waiting'], 1)
        self.assertEqual(CapabilityGapLedger(self.path, self.sdk).snapshot(), value)

    def test_daily_code_gaps_wait_and_only_relevant_source_reopens(self):
        self.ledger.refresh(assessments={'waiting': {'status': 'rule_not_satisfied'}})
        versions = {'object:CFleet': 'fleet-v1', 'object:CLeader': 'leader-v1', 'transport': 'v17'}
        for name in self.ledger.commands:
            self.assertTrue(self.ledger.decision(name, versions=versions, state='day-n')[0])
            self.ledger.evaluated(name, versions=versions, state='day-n')
        reopened = CapabilityGapLedger(self.path, self.sdk)
        for name in ('fleet_a', 'fleet_b', 'leader'):
            self.assertFalse(reopened.decision(name, versions=versions, state='day-n+1')[0])
        self.assertEqual(reopened.decision('waiting', versions=versions, state='day-n+1'),
                         (True, 'native_state_changed'))
        changed = {**versions, 'object:CFleet': 'fleet-v2'}
        self.assertTrue(reopened.decision('fleet_a', versions=changed, state='day-n+1')[0])
        self.assertTrue(reopened.decision('fleet_b', versions=changed, state='day-n+1')[0])
        self.assertFalse(reopened.decision('leader', versions=changed, state='day-n+1')[0])

    def test_independent_native_true_never_becomes_executable(self):
        row = self.ledger.refresh(assessments={'fleet_a': {'status': 'native_valid'}})['commands'][0]
        self.assertEqual(row['primary_gap'], 'knowledge_gap')
        self.assertEqual(row['gap_root'], 'unregistered_native_true')

    def test_wrong_sdk_cannot_reuse_projection(self):
        self.ledger.refresh()
        with self.assertRaisesRegex(ValueError, 'another Build/SDK'):
            CapabilityGapLedger(self.path, {**self.sdk, 'build_id': 'different'})

    def test_native_incident_never_reopens_on_source_or_state_change(self):
        rows = self.ledger.refresh(quarantines={'fleet_a': {'reason': 'Native loss after Post'}})
        row = next(r for r in rows['commands'] if r['command_name'] == 'fleet_a')
        self.assertEqual(row['primary_gap'], 'authority_gap')
        self.assertEqual(self.ledger.decision('fleet_a', versions={'transport': 'new'}, state='new-day'),
                         (False, 'native_incident_requires_review'))

    def test_interrupted_refresh_rolls_back_whole_projection(self):
        before = self.ledger.refresh()
        from unittest.mock import patch
        from iag.stellaris.execution.capability_gaps import primary_gap
        calls = []
        def interrupted(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise RuntimeError('interrupted derived projection')
            return primary_gap(*args, **kwargs)
        with patch('iag.stellaris.execution.capability_gaps.primary_gap', side_effect=interrupted):
            with self.assertRaises(RuntimeError):
                self.ledger.refresh(assessments={'fleet_a': {'status': 'rule_not_satisfied'}})
        self.assertEqual(CapabilityGapLedger(self.path, self.sdk).snapshot(), before)
