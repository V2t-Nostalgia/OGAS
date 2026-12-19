import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from iag.stellaris.execution.capability_gaps import CapabilityGapLedger, ObservationBudgetExceeded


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

    def test_incremental_refresh_keeps_other_commands_and_bootstraps_empty_ledger(self):
        first = {"status": "resolver_gap", "reason": "missing_query:CFleet"}
        self.ledger.refresh(assessments={"fleet_a": first}, changed={"fleet_a"})
        before = {row["command_name"]: row for row in self.ledger.snapshot()["commands"]}
        self.assertEqual(len(before), 4)
        self.ledger.refresh(assessments={"fleet_b": first}, changed={"fleet_b"})
        after = {row["command_name"]: row for row in self.ledger.snapshot()["commands"]}
        self.assertEqual(before["fleet_a"], after["fleet_a"])
        self.assertNotEqual(before["fleet_b"], after["fleet_b"])

    def test_one_gap_per_type_shared_fanout_and_restart(self):
        assessments = {'fleet_a': {'status': 'resolver_gap', 'reason': 'missing_query:CFleet'},
                       'fleet_b': {'status': 'resolver_gap', 'reason': 'missing_query:CFleet'},
                       'waiting': {'status': 'rule_not_satisfied', 'reason': 'not_unlocked'}}
        value = self.ledger.refresh(assessments=assessments, provenance={'world': 42})
        self.assertEqual(len(value['commands']), 4)
        self.assertEqual(value['ranked_backlog'][0]['fan_out'], 2)
        self.assertEqual(value['funnel']['primary_gaps']['state_waiting'], 1)
        self.assertEqual(CapabilityGapLedger(self.path, self.sdk).snapshot(), value)

    def test_native_reason_is_consumed_verbatim_without_guessing_cause(self):
        value = self.ledger.refresh(assessments={'fleet_a': {
            'status': 'native_invalid', 'reason': 'native_is_valid_false_unclassified',
            'native_reason': 'Native localized rejection, object 42',
            'parameter_relationships_understood': False}})
        row = next(r for r in value['commands'] if r['command_name'] == 'fleet_a')
        self.assertEqual(row['assessment']['reason'], 'native_is_valid_false_with_reason')
        self.assertEqual(row['assessment']['native_reason_status'], 'provided')
        self.assertEqual(row['gap_root'], 'parameter_relationship_unproven')
        self.assertIn('Native localized rejection, object 42', row['detail'])
        value = self.ledger.refresh(assessments={'fleet_a': {'status': 'native_invalid'}})
        row = next(r for r in value['commands'] if r['command_name'] == 'fleet_a')
        self.assertEqual(row['assessment']['native_reason_status'], 'not_populated_by_native_predicate')
        self.assertEqual(row['assessment']['reason'], 'native_is_valid_false_reason_empty')

    def test_partial_frozen_gameplay_census_does_not_guess_unknown_or_block_session(self):
        sdk = {**self.sdk, 'commands': [command('add_monthly_trade_command'),
            command('chat_message'), command('unclassified_fixture')]}
        ledger = CapabilityGapLedger(Path(self.temp.name)/'scope.sqlite', sdk)
        value = ledger.refresh()
        scope = value['funnel']['gameplay']
        self.assertEqual(scope['known_gameplay_types'], 1)
        self.assertEqual(scope['known_non_gameplay_types'], 1)
        self.assertEqual(scope['unclassified_types'], 1)
        self.assertFalse(scope['classification_complete'])
        self.assertEqual(scope['gameplay_technical_blocked'], 1)
        self.assertFalse(ledger.decision('chat_message', versions={}, state='today')[0])
        self.assertNotIn('chat_message', [n for row in value['ranked_backlog'] for n in row['types']])
        self.assertTrue(ledger.decision('unclassified_fixture', versions={}, state='tomorrow')[0])

    def test_decloaking_is_gameplay_without_granting_native_legality(self):
        from iag.stellaris.execution.command_classification import frozen_classification, operation_domain

        self.assertEqual(len(frozen_classification()), 120)
        self.assertEqual(operation_domain('deactivate_cloaking'), 'gameplay')
        sdk = {**self.sdk, 'commands': [command('deactivate_cloaking'),
            command('chat_message'), command('execute_button_effect'), command('unknown_fixture')]}
        ledger = CapabilityGapLedger(Path(self.temp.name)/'decloaking.sqlite', sdk)
        value = ledger.refresh(assessments={'deactivate_cloaking': {
            'status': 'native_invalid', 'reason': 'native_is_valid_false_unclassified'}})
        row = next(r for r in value['commands'] if r['command_name'] == 'deactivate_cloaking')
        self.assertEqual(row['primary_gap'], 'knowledge_gap')
        self.assertEqual(row['gap_root'], 'parameter_relationship_unproven')
        value = ledger.refresh(assessments={'deactivate_cloaking': {
            'status': 'native_invalid', 'parameter_relationships_understood': True}})
        row = next(r for r in value['commands'] if r['command_name'] == 'deactivate_cloaking')
        self.assertEqual(row['primary_gap'], 'state_waiting')
        self.assertEqual(row['contract_count'], 0)
        scope = value['funnel']['gameplay']
        self.assertEqual(scope['known_gameplay_types'], 1)
        self.assertEqual(scope['gameplay_registered'], 0)
        self.assertEqual(scope['gameplay_state_waiting'], 1)
        self.assertEqual(scope['known_non_gameplay_types'], 2)
        self.assertEqual(scope['unclassified_types'], 1)
        for name in ('chat_message', 'execute_button_effect'):
            self.assertFalse(ledger.decision(name, versions={}, state='today')[0])
        self.assertEqual(operation_domain('unknown_fixture'), 'unclassified')

    def test_coarse_complete_inputs_reopen_all_types_without_unproved_narrowing(self):
        self.ledger.refresh(assessments={'waiting': {'status': 'rule_not_satisfied'}})
        versions = {'complete': True, 'complete_identity': 'all-paths-and-native-content-v1'}
        for name in self.ledger.commands:
            self.assertTrue(self.ledger.decision(name, versions=versions, state='day-n')[0])
            self.ledger.evaluated(name, versions=versions, state='day-n')
        reopened = CapabilityGapLedger(self.path, self.sdk)
        for name in ('fleet_a', 'fleet_b', 'leader'):
            self.assertFalse(reopened.decision(name, versions=versions, state='day-n+1')[0])
        self.assertEqual(reopened.decision('waiting', versions=versions, state='day-n+1'),
                         (True, 'native_state_changed'))
        changed = {**versions, 'complete_identity': 'including-helper-change-v2'}
        self.assertTrue(reopened.decision('fleet_a', versions=changed, state='day-n+1')[0])
        self.assertTrue(reopened.decision('fleet_b', versions=changed, state='day-n+1')[0])
        self.assertTrue(reopened.decision('leader', versions=changed, state='day-n+1')[0])
        self.assertTrue(reopened.decision('leader', versions={'complete': False}, state='day-n+1')[0])

    def test_immutable_watch_ingestion_labels_observed_roots_and_deduplicates(self):
        import json
        source = Path(self.temp.name)/'evaluated.json'
        source.write_text(json.dumps({'assessments': [
            {'command_name': 'leader', 'status': 'resolver_gap', 'reason': 'actual_source_missing:CLeader'},
            {'command_name': 'waiting', 'status': 'rule_not_satisfied', 'reason': 'native_predicate_false'}]}))
        self.assertEqual(self.ledger.ingest(source), 2)
        self.ledger.ingest(source)
        value = self.ledger.refresh()
        self.assertEqual(value['funnel']['assessment_basis'], {'prior': 2, 'observed': 2})
        with self.ledger._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_observations').fetchone()[0], 2)
        leader = next(r for r in value['commands'] if r['command_name'] == 'leader')
        self.assertEqual(leader['gap_root'], 'actual_source_missing')
        self.assertEqual(leader['observation_source']['source'], str(source))

    def test_source_identity_includes_helpers_planner_native_and_content(self):
        from iag.stellaris.execution.capability_gaps import dependency_versions
        root = Path(self.temp.name)/'source'
        helper = root/'services/stellaris_native_runtime/tools/script_candidates/helper.py'
        helper.parent.mkdir(parents=True)
        helper.write_text('VALUE = 1\n')
        args = dict(source_root=root, runtime_sha256='runtime', probe_sha256='probe',
                    rule_knowledge_identity='rules', loaded_content_identity='content')
        first = dependency_versions(self.sdk, {}, **args)
        self.assertTrue(first['complete'])
        helper.write_text('VALUE = 2\n')
        self.assertNotEqual(first, dependency_versions(self.sdk, {}, **args))
        for key in ('runtime_sha256', 'probe_sha256', 'rule_knowledge_identity', 'loaded_content_identity'):
            changed = dependency_versions(self.sdk, {}, **{**args, key: 'different'})
            self.assertNotEqual(changed, dependency_versions(self.sdk, {}, **args))

    def test_over_budget_input_is_never_opened_and_prior_observations_survive(self):
        before = self.ledger.refresh()
        source = Path(self.temp.name)/'large.json'
        source.write_bytes(b'x' * 65)
        with patch('iag.stellaris.execution.capability_gaps.MAX_OBSERVATION_BYTES', 64), patch.object(
                Path, 'open', side_effect=AssertionError('Oversize source must not be read')):
            with self.assertRaises(ObservationBudgetExceeded) as error:
                self.ledger.ingest(source)
        self.assertEqual(error.exception.observed_bytes, 65)
        self.assertEqual(error.exception.limit_bytes, 64)
        self.assertEqual(self.ledger.snapshot(), before)

    def test_growing_input_cannot_bypass_read_allocation_budget(self):
        stream = BytesIO(b'x' * 65)
        with patch('iag.stellaris.execution.capability_gaps.MAX_OBSERVATION_BYTES', 64), patch.object(
                Path, 'stat', return_value=SimpleNamespace(st_size=1)), patch.object(
                Path, 'open', return_value=stream), self.assertRaises(ObservationBudgetExceeded):
            self.ledger.ingest(Path('growing-report.json'))
        with self.ledger._db() as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM source_observations').fetchone()[0], 0)

    def test_wrong_expected_sdk_remains_fatal_before_budget_deferral(self):
        with self.assertRaisesRegex(ValueError, 'expected SDK differs'):
            self.ledger.ingest(Path('not-read.json'), expected_sdk='wrong')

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
