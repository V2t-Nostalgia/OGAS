"""Windows command identities follow ProductAction routes and exact builds."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from iag.stellaris.execution.native_windows import windows_constraint_actions, windows_sdk
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_460, WINDOWS_461, WINDOWS_462


class LegacyCommandIdentityTests(unittest.TestCase):
    def test_all_five_table_identities_are_available_for_462(self):
        entries = {a: e for a, e in PRODUCT_ACTIONS.items() if e.route == 'native_domain'}
        self.assertEqual(len(entries), 5)
        commands = {c['name']: c for c in windows_sdk(WINDOWS_462)['commands']}
        for action, entry in entries.items():
            with self.subTest(action=action):
                self.assertEqual(commands[entry.command], {'name': entry.command,
                    'class': entry.native_class, 'token_name': entry.command})
                self.assertIs(windows_constraint_actions()[action], entry)
        self.assertEqual(len(commands), len(windows_sdk(WINDOWS_462)['commands']))

    def test_build_scoping_preserves_original_research_identity(self):
        new_commands = {e.command for e in PRODUCT_ACTIONS.values()
                        if e.route == 'native_domain' and e.action_type != 'stop_research'}
        for build in (WINDOWS_460, WINDOWS_461, 'sha256:unknown'):
            commands = {c['name'] for c in windows_sdk(build)['commands']}
            self.assertFalse(commands & new_commands)
            self.assertIn('cancel_research_technology_command', commands)

    def test_future_table_entry_needs_no_adapter_allowlist(self):
        entry = replace(PRODUCT_ACTIONS['create_fleet_template'], action_type='table_probe',
                        command='table_probe_command', native_class='CTableProbeCommand')
        with patch.dict(PRODUCT_ACTIONS, table_probe=entry):
            self.assertIs(windows_constraint_actions()['table_probe'], entry)
            self.assertIn({'name': entry.command, 'class': entry.native_class, 'token_name': entry.command},
                          windows_sdk(WINDOWS_462)['commands'])

    def test_adapter_does_not_mutate_descriptions_or_default_grants(self):
        baseline = dict(PRODUCT_ACTIONS)
        result = windows_constraint_actions()
        self.assertTrue(all(e.route in {'native_domain', 'windows_department'} for e in result.values()))
        result.clear()
        windows_sdk(WINDOWS_462)
        self.assertEqual(PRODUCT_ACTIONS, baseline)
        for e in PRODUCT_ACTIONS.values():
            if e.route == 'native_domain':
                self.assertEqual(e.presets, ())
                self.assertTrue(e.desktop_hide_until_supported)


if __name__ == '__main__':
    unittest.main()
