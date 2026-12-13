"""Stage-one capability visibility and preloading; no native operations."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from iag.harness.context import ContextAssembler
from iag.harness.contracts import AgentRole, ModelRoleConfig
from iag.harness.native import NativeHarnessAdapter
from iag.harness.planner import RoleModelInvoker
from iag.harness.tests._fixtures import endpoint
from iag.harness.tools import (
    LazyToolRegistry,
    ModelToolSession,
    MontyReadOnlySandbox,
    ToolRegistryError,
)
from iag.platform.native_ports import NativePorts


class ResponsibilityCatalogTests(unittest.TestCase):
    def setUp(self):
        self.services, adapters = {}, []
        for app, domain, action in [('economy_app', 'economy', 'buy_resource'),
                                    ('military_app', 'military', 'move_secret_fleet'),
                                    ('diplomacy_app', 'diplomacy', 'send_envoy'),
                                    ('unclassified_app', 'general', 'secret_general_operation')]:
            service = Mock(campaign_id='s', authority=SimpleNamespace(actor_country_id=0, application_id=app))
            service.capabilities.return_value = [{'action_type': action, 'description': action}]
            service.available_instances.return_value = {'instances': [], 'domain_complete': False}
            self.services[app] = service
            adapters.append(NativeHarnessAdapter({('s', '0', app): service}, application_id=app, domain=domain))
        self.registry = LazyToolRegistry(NativePorts(adapters))

    def session(self, role):
        return ModelToolSession(self.registry, session_id='s', country_id='0', role=role)

    def test_large_plan_only_lists_actions_after_current_target_discovery(self):
        from copy import deepcopy
        from iag.harness.planner import _PlanningPrompt

        names = sorted(f"new_action_{i}" for i in range(147))
        self.services["economy_app"].capabilities.return_value = [
            dict(action_type=name, description="Select colony", parameters=[
                dict(name="colony_id", parameter_type="uint32")]) for name in names]
        session = self.session(AgentRole.ECONOMY)
        original = deepcopy(session.schemas())
        seen = []
        query = "economy_app__inspect_native_instances"
        response = {"schema": "native_action_query.v1", "status": "native_valid",
                    "instances": [{"instance_id": "fresh", "action_type": "new_action_146",
                                   "parameters": {"colony_id": 3}}]}

        def complete(_endpoint, messages, **options):
            seen.append(deepcopy((messages, options["tools"])))
            if len(seen) == 1:
                return {"tool_calls": [{"id": "query", "type": "function", "function": {
                    "name": query, "arguments": '{"action_type":"new_action_146"}'}}]}
            return {"content": '{"tasks":[]}', "finish_reason": "stop"}

        prompt = _PlanningPrompt({"role": "system", "content":
            '[LAYER 4: scoped_tools]\n[{"name":"search_tools","domain":"general",'
            '"read_only":true,"description":"duplicate text"}]'},
            [{"role": "system", "content": "Plan"}], [{"role": "user", "content": "observed"}])
        final = {"properties": {"tasks": {"items": {"properties": {
            "action": {"properties": {"action_type": {"type": "string"}}}}}}}}
        with patch("iag.applications.native_discovery.query_native_actions", return_value=response):
            RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint("economy")), prompt,
                role_name="economy", tool_session=session, final_schema=final, max_rounds=3)
        messages, tools = seen[0]
        wire = json.dumps(seen)
        for text in ("move_secret_fleet", "duplicate text", "Current semantic fields:"):
            self.assertNotIn(text, wire)
        self.assertIn("observed", json.dumps(messages))
        self.assertIn("search_tools", json.dumps(messages))
        self.assertNotIn("new_action_", json.dumps(seen[0]))
        before = next(t["function"] for t in tools if t["function"]["name"] == "finalize_plan")
        self.assertEqual(before["parameters"]["properties"]["tasks"]["maxItems"], 0)
        self.assertIn("native_index", json.dumps(messages))
        self.assertEqual(len(seen), 2)
        _, tools = seen[1]
        plan = next(t["function"] for t in tools if t["function"]["name"] == "finalize_plan")
        props = plan["parameters"]["properties"]["tasks"]["items"]["properties"]
        self.assertEqual(["new_action_146"], props["action"]["properties"]["action_type"]["enum"])
        self.assertEqual(session.schemas(), original)
        self.assertIn("Current semantic fields:", json.dumps(original))
        search = session.handle("search_tools", {"query": "new_action_146"})["tools"]
        loaded = session.handle("load_tools", {"names": ["new_action_146"]})["plan_actions"]
        for row in (search[0], loaded[0]):
            self.assertEqual(row["action_type"], "new_action_146")
            self.assertEqual(row["target_fields"], {"colony_id": "uint32"})
            self.assertEqual(row["instance_queries"], ["economy_app__inspect_native_instances"])
            self.assertEqual(row["use"], "structured_plan_only")
        with self.assertRaises(ToolRegistryError):
            session.handle("economy_app__inspect_native_instances", {"action_type": "move_secret_fleet"})
        for service in self.services.values():
            service.execute_instance.assert_not_called()

    def test_prompt_directory_round_trips_shared_schemas_and_grant_changes(self):
        from copy import deepcopy
        from iag.harness.planner import _directory_text

        directory = self.session(AgentRole.ECONOMY).capability_directory()
        first = directory["actions"][0]
        directory["actions"].extend([
            {**first, "action_type": "another"},
            {**first, "action_type": "special", "arguments_schema": {"type": "integer"}},
        ])
        original = deepcopy(directory)
        text = _directory_text(directory)
        self.assertEqual(original, directory)
        directory["actions"].reverse()
        self.assertEqual(_directory_text(directory), text)
        doc = json.loads(text)
        definitions = doc.pop("$defs")
        for item in doc["actions"]:
            if ref := item["arguments_schema"].get("$ref"):
                item["arguments_schema"] = definitions[ref.removeprefix("#/$defs/")]
        self.assertCountEqual(doc["actions"], original["actions"])
        directory["actions"].pop()
        self.assertNotIn('"action_type":"buy_resource"', _directory_text(directory))
        self.assertNotIn("$defs", _directory_text(directory))

    def test_directory_and_preload_are_role_scoped_without_queries(self):
        for role, app, action in [(AgentRole.ECONOMY, 'economy_app', 'buy_resource'),
                                  (AgentRole.MILITARY, 'military_app', 'move_secret_fleet'),
                                  (AgentRole.DIPLOMACY, 'diplomacy_app', 'send_envoy')]:
            with self.subTest(role=role):
                session = self.session(role)
                directory = session.capability_directory()
                self.assertEqual([a['action_type'] for a in directory['actions']], [action])
                self.assertIn(app+'__inspect_native_instances', directory['preloaded_queries'])
                wire = json.dumps([directory, session.schemas(), session.handle('search_tools', {'query': ''})])
                for other in self.services:
                    if other != app:
                        self.assertNotIn(other, wire)
                for service in self.services.values():
                    service.available_instances.assert_not_called()
                    service.execute_instance.assert_not_called()
                with patch('iag.applications.native_discovery.query_native_actions', return_value={
                        'schema':'native_action_query.v1', 'instances': [], 'coverage': {'domain_complete': False}}) as query:
                    session.handle(app+'__inspect_native_instances', {'action_type': action})
                query.assert_called_once_with(self.services[app], action_type=action)
                self.services[app].available_instances.assert_not_called()

    def test_guessed_names_general_paths_and_action_enums_fail_before_provider(self):
        session = self.session(AgentRole.ECONOMY)
        for name in ['military_app__inspect_native_capabilities', 'military_app__inspect_native_instances',
                     'unclassified_app__inspect_native_instances', 'nonexistent']:
            with self.subTest(name=name):
                with self.assertRaisesRegex(ToolRegistryError, '^Tool is unavailable in this responsibility scope$'):
                    session.handle('load_tools', {'names': [name]})
                with self.assertRaises(ToolRegistryError):
                    session.handle(name, {})
                with self.assertRaises(ToolRegistryError):
                    MontyReadOnlySandbox(self.registry).execute(session_id='s', country_id='0',
                        role=AgentRole.ECONOMY, tool_names=[name], code='result = {}')
        with self.assertRaisesRegex(ToolRegistryError, 'Action is unavailable'):
            session.handle('economy_app__inspect_native_instances', {'action_type': 'move_secret_fleet'})
        for service in self.services.values():
            service.available_instances.assert_not_called()

    def test_supreme_gets_no_operational_tools(self):
        for role in (AgentRole.SUPREME,):
            session = self.session(role)
            self.assertEqual(session.schemas(), [])
            self.assertEqual(session.capability_directory()['actions'], [])
            with self.assertRaises(ToolRegistryError):
                session.handle('search_tools', {'query': ''})

    def test_invalidation_updates_next_turn_without_mutating_old_directory(self):
        old = self.session(AgentRole.ECONOMY)
        self.services['economy_app'].capabilities.return_value = []
        self.registry.invalidate_catalog('s', '0')
        new = self.session(AgentRole.ECONOMY)
        self.assertEqual(new.capability_directory()['actions'], [])
        self.assertNotIn('economy_app__inspect_native_instances', json.dumps(new.schemas()))
        self.assertEqual(len(old.capability_directory()['actions']), 1)
        with self.assertRaises(ToolRegistryError):
            old.handle('economy_app__inspect_native_instances', {'action_type': 'buy_resource'})

    def test_final_wire_contains_directory_and_preloaded_query_without_discovery(self):
        requests = []
        def complete(_endpoint, messages, **options):
            requests.append((messages, options))
            return {'content': '{"objectives":[]}', 'finish_reason': 'stop'}
        RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('economy')), [],
            role_name='economy', tool_session=self.session(AgentRole.ECONOMY))
        wire = json.dumps(requests)
        self.assertIn('buy_resource', wire)
        self.assertIn('economy_app__inspect_native_instances', wire)
        self.assertNotIn('move_secret_fleet', wire)
        self.assertNotIn('secret_general_operation', wire)
        self.assertEqual(len(requests), 1)

    def test_observation_and_delta_do_not_reintroduce_other_department_queries(self):
        state = {'domains': {'economy': {'minerals': 100}, 'military': {
            'native_availability': {'query': 'military_app__inspect_native_instances'}, 'fleets': []}}}
        scoped = ContextAssembler.responsibility_state(state, AgentRole.ECONOMY)
        self.assertEqual(scoped, {'domains': {'economy': {'minerals': 100}}})
        leader = ContextAssembler.responsibility_state(state, AgentRole.SUPREME)
        self.assertNotIn('inspect_native_instances', json.dumps(leader))
        self.assertFalse(ContextAssembler._visible_change('domains.military.fleets', AgentRole.ECONOMY))
        self.assertFalse(ContextAssembler._visible_change('domains.military.native_availability.query', AgentRole.SUPREME))
