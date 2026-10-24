import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from iag.applications.native_tools import NativeApplicationToolbox, attach_native_tools


class NativeApplicationToolTests(unittest.TestCase):
    def setUp(self):
        self.base = Mock(tool_names={'legacy'})
        self.base.schemas.return_value = [{'type': 'function', 'function': {'name': 'legacy'}}]
        self.service = Mock(authority=SimpleNamespace(execution_authorized=True))
        self.toolbox = NativeApplicationToolbox(self.base, self.service, allow_execute=True)

    def test_lazy_metadata_and_instances_use_same_service(self):
        self.service.capabilities.return_value = [{'action_type': 'native_fixture'}]
        self.assertEqual(self.toolbox.dispatch('inspect_native_capabilities', {})[0],
                         {'capabilities': [{'action_type': 'native_fixture'}]})
        self.toolbox.dispatch('inspect_native_instances', {'action_type': 'native_fixture', 'offset': 32})
        self.service.available_instances.assert_called_once_with(action_type='native_fixture', offset=32)
        self.service.execute_instance.assert_not_called()

    def test_authority_and_autonomy_both_required_for_execution_tool(self):
        for allowed, authorized in ((False, True), (True, False), (False, False)):
            self.service.authority.execution_authorized = authorized
            toolbox = NativeApplicationToolbox(self.base, self.service, allow_execute=allowed)
            names = [schema['function']['name'] for schema in toolbox.schemas()]
            self.assertNotIn('execute_native_instance', names)
            with self.assertRaisesRegex(ValueError, 'not authorized'):
                toolbox.dispatch('execute_native_instance', {'instance_id': 'a' * 32})
        self.service.execute_instance.assert_not_called()

    def test_model_cannot_supply_country_permission_or_raw_target(self):
        with self.assertRaisesRegex(ValueError, 'Unexpected instance-query'):
            self.toolbox.dispatch('inspect_native_instances', {'action_type': 'native_fixture', 'country_id': 1})
        with self.assertRaisesRegex(ValueError, 'server-issued'):
            self.toolbox.dispatch('execute_native_instance', {'instance_id': 'a' * 32, 'target': {}})
        self.service.execute_instance.assert_not_called()

    def test_legacy_tool_dispatch_is_unchanged(self):
        self.toolbox.dispatch('legacy', {'arg': 1})
        self.base.dispatch.assert_called_once_with('legacy', {'arg': 1})

    def test_unconfigured_app_has_no_new_tools_and_grant_is_store_owned(self):
        store = Mock()
        self.assertIs(attach_native_tools(self.base, {}, store, 'fleet_operations', allow_execute=True), self.base)
        store.get_state.assert_not_called()
        grant = {'country_id': 16777219, 'execution_authorized': True}
        store.get_state.return_value = {'fleet_operations': grant}
        config = {'native_capabilities_enabled': True}
        with patch('iag.applications.native_tools.build_native_play_service', return_value=self.service) as factory:
            result = attach_native_tools(self.base, config, store, 'fleet_operations', allow_execute=True)
        factory.assert_called_once_with(config, 'fleet_operations', grant)
        self.assertIsInstance(result, NativeApplicationToolbox)
