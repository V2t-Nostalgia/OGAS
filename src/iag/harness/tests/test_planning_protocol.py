"""Regressions for source13's recorded protocol and evidence-loss failures."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from iag.harness.contracts import (
    AgentRole,
    HarnessAction,
    HarnessEvent,
    ModelRoleConfig,
    PlanTask,
    SubmissionReceipt,
    ToolDefinition,
)
from iag.harness.native import NativeHarnessAdapter
from iag.harness.planner import (
    DepartmentBudgetExhausted, DepartmentModelBudget, PlanningError, RoleModelInvoker, plan_output_schema,
)
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import endpoint, full_config, observation
from iag.harness.tests.test_planner_runtime import PlanningCompletion
from iag.harness.tools import LazyToolRegistry, ModelToolSession
from iag.platform.service import PlatformTools


class PlanningProtocolTests(unittest.TestCase):
    def test_only_current_station_quotes_reach_the_desktop_with_charge_timing(self):
        from iag.harness.planner import _desktop_queries

        action = "build_mining_station"
        price = {"price": {"minerals": 200}, "price_schedule": {
            "due_now": {"minerals": 100}, "due_on_start": {"minerals": 100}}}
        target = {"system_id": 217, "fleet_id": 2}
        manual = {"parameters": target, "parameter_sources": price}
        automatic = {"parameters": target, "current_quote": {
            "parameter_sources": price, "native_validation": {"native_is_valid": True}}}
        bare = {"parameters": {"system_id": 0, "fleet_id": 2}}
        evidence = [{"arguments": {"action_type": action}, "result": {"schema": schema, "instances": offers}}
                    for schema, offers in [("native_action_query.v1", [manual]),
                                           ("automatic_saved_targets.v1", [bare]),
                                           ("automatic_saved_targets.v1", [bare, automatic])]]
        rows = _desktop_queries(evidence, {action})
        self.assertEqual([row["instances"] for row in rows], [[manual], [manual]])
        self.assertNotIn("parameter_sources", automatic)

    def test_budgeted_sdk_error_counts_one_attempt_and_surfaces_rate_limit(self):
        import httpx
        from unittest.mock import patch
        from iag.infrastructure.llm import providers

        config = ModelRoleConfig(endpoint=endpoint("budget").model_copy(update={"sdk_max_retries": 2}))
        attempts = []

        def handle(request):
            attempts.append(request.headers.get("x-stainless-retry-count"))
            return httpx.Response(429, headers={"retry-after-ms": "5"}, json={"error": {"message": "fixture"}})

        def http_client(**kwargs):
            return httpx.AsyncClient(transport=httpx.MockTransport(handle))

        invoker = RoleModelInvoker()
        budget = DepartmentModelBudget(1, 150_000)
        with (patch.object(providers, "_default_tls_context", return_value=object()),
              patch.object(providers, "CompletionsHTTPClient", http_client)):
            with self.assertRaisesRegex(PlanningError, "rate_limited"):
                invoker.invoke(config, [], role_name="economy", budget=budget)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(invoker.calls, 1)
        self.assertEqual(budget.requests_left, 0)
        self.assertEqual(config.endpoint.sdk_max_retries, 2)

    def test_department_model_budget_caps_corrections_and_checks_tokens_before_sending(self):
        config = ModelRoleConfig(endpoint=endpoint("budget"))
        completion = Mock(return_value={"content": "not JSON", "usage": {"total_tokens": 10}})
        with self.assertRaisesRegex(DepartmentBudgetExhausted, "request_budget"):
            RoleModelInvoker(completion).invoke(config, [], role_name="military",
                budget=DepartmentModelBudget(1, 150_000))
        self.assertEqual(completion.call_count, 1)
        completion.reset_mock()
        with self.assertRaisesRegex(DepartmentBudgetExhausted, "token_budget"):
            RoleModelInvoker(completion).invoke(config, [], role_name="military",
                budget=DepartmentModelBudget(4, 10))
        completion.assert_not_called()

    def test_semantic_revision_replays_plan_object_without_tool_envelope(self):
        drafts = [{"title": "Wait", "objective": "No matching offer", "tasks": [],
                   "evidence_basis": [{"ref": "E1.1", "use": "definition"}]},
                  {"title": "Wait", "objective": "No matching offer", "tasks": [], "evidence_basis": []}]
        seen = []

        def complete(_endpoint, messages, **_):
            seen.append(tuple(messages))
            return {"tool_calls": [self.call(arguments=drafts[len(seen) - 1])]}

        presentation = Mock(final_schema=lambda schema: schema,
                            request=lambda messages, schemas, **_: (messages, schemas))
        presentation.validate_result.side_effect = [ValueError("Unsupported citation"), drafts[1]]
        result = RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint("m")), [],
            role_name="economy", final_schema=plan_output_schema(), presentation=presentation,
            budget=DepartmentModelBudget(2, 150_000), validate_result=lambda _: None)
        assert result == drafts[1]
        assert json.loads(seen[1][-2]["content"]) == drafts[0]
        assert "Keep an evidence_basis array" in seen[1][-1]["content"]

    def test_reasoning_is_retained_for_tool_continuation(self):
        calls = []
        session = Mock(capability_directory=Mock(return_value={}), schemas=Mock(return_value=[]),
                       handle=Mock(return_value={'success': True}))
        def complete(endpoint, messages, **options):
            calls.append(messages)
            if len(calls) == 1:
                return {'content': '', 'reasoning_content': 'Provider reasoning',
                        'tool_calls': [self.call('read')]}
            previous = next(m for m in messages if m['role'] == 'assistant')
            self.assertEqual(previous['reasoning_content'], 'Provider reasoning')
            self.assertEqual(previous['tool_calls'][0]['id'], 'test-call')
            return {'content': '{}'}
        RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
                                          role_name='economy', tool_session=session)
        self.assertEqual(len(calls), 2)

    def test_wire_order_preserves_selection_and_snapshot_constraints(self):
        from iag.harness.planner import _ordered_schemas

        def tool(name, properties):
            return {"function": {"name": name, "parameters": {"properties": properties}}}

        bound = tool("detail", {"snapshot_id": {"enum": ["current"]}})
        search, load, query = (tool(name, {}) for name in ("search_tools", "load_tools", "read"))
        selected = [bound, query, load, search]
        ordered = _ordered_schemas(selected)
        self.assertEqual(ordered, [search, load, query, bound])
        self.assertEqual(_ordered_schemas(list(reversed(selected))), ordered)
        self.assertIs(selected[0], bound)
        self.assertEqual(bound["function"]["parameters"]["properties"]["snapshot_id"]["enum"], ["current"])

    def test_directory_remains_in_leading_system_message(self):
        for messages in ([{'role': 'system', 'content': 'Existing role constraints'},
                          {'role': 'user', 'content': 'Observation'}],
                         [{'role': 'user', 'content': 'Observation'}]):
            original = [dict(message) for message in messages]
            completion = Mock(return_value={'content': '{}', 'finish_reason': 'stop'})
            session = Mock(schemas=Mock(return_value=[]),
                           capability_directory=Mock(return_value={'actions': []}))
            RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')),
                messages, role_name='economy', tool_session=session)
            sent = completion.call_args.args[1]
            self.assertEqual(sent[0]['role'], 'system')
            self.assertIn('Authorized responsibility capability directory', sent[0]['content'])
            self.assertFalse(any(item['role'] == 'system' for item in sent[1:]))
            if original[0]['role'] == 'system':
                self.assertIn('Existing role constraints', sent[0]['content'])
            self.assertEqual(messages, original)

    def call(self, name='finalize_plan', arguments=None):
        return {'id': 'test-call', 'type': 'function', 'function': {
            'name': name, 'arguments': json.dumps(arguments or {'title': 'Wait', 'objective': 'No observed target', 'tasks': []})}}

    def test_finalizer_returns_proposal_without_tool_dispatch(self):
        completion = Mock(return_value={'tool_calls': [self.call()], 'finish_reason': 'tool_calls'})
        session = Mock(schemas=Mock(return_value=[]), capability_directory=Mock(return_value={}))
        validate = Mock()
        result = RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')),
            [], role_name='economy_planner', tool_session=session,
            final_schema=plan_output_schema(), validate_result=validate)
        self.assertEqual(result['tasks'], [])
        validate.assert_called_once_with(result)
        session.handle.assert_not_called()
        schema = completion.call_args.kwargs['tools'][-1]['function']['parameters']
        task = schema['properties']['tasks']['items']
        self.assertFalse(task['additionalProperties'])
        self.assertNotIn('state', task['properties'])
        self.assertNotIn('application_id', task['properties']['action']['properties'])
        self.assertNotIn('title', task['properties']['action']['properties'])
        self.assertIn('action', task['required'])
        self.assertNotIn('"maxLength"', json.dumps(schema))
        self.assertIn('at most 4000 characters', schema['properties']['objective']['description'])
        with self.assertRaises(ValueError):
            PlanTask.model_validate({'node_id': 'n', 'title': 'x', 'objective': 'x' * 2001,
                                     'action': {'action_type': 'fixture'}})

    def test_mixed_or_truncated_finalizer_never_dispatches(self):
        for raw in ({'tool_calls': [self.call(), self.call('a_read')], 'finish_reason': 'tool_calls'},
                    {'tool_calls': [self.call()], 'finish_reason': 'length'}):
            completion, session = Mock(return_value=raw), Mock(schemas=Mock(return_value=[]), capability_directory=Mock(return_value={}))
            with self.assertRaises(PlanningError):
                RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')),
                    [], role_name='economy_planner', tool_session=session, final_schema=plan_output_schema())
            self.assertEqual(completion.call_count, 3)
            session.handle.assert_not_called()

    def test_invalid_task_is_corrected_not_silently_rewritten(self):
        flattened = {'node_id': 'n', 'title': 'x', 'action_type': 'fixture'}
        nested = {'node_id': 'n', 'title': 'x', 'action': {'action_type': 'fixture'}}
        good = {'title': 'x', 'objective': 'x', 'tasks': [nested]}
        completion = Mock(side_effect=[{'tool_calls': [self.call(arguments={**good, 'tasks': [flattened]})]},
                                       {'tool_calls': [self.call(arguments=good)]}])
        result = RoleModelInvoker(completion).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
            role_name='economy_planner', final_schema=plan_output_schema(),
            validate_result=lambda v: [PlanTask.model_validate(t) for t in v['tasks']])
        self.assertEqual(result, good)
        self.assertIn('before any submission', completion.call_args.args[1][-1]['content'])

    def test_discovery_loop_reserves_final_response_with_all_evidence(self):
        seen = []
        evidence = {'success': True, 'instances': [{'instance_id': 'current-offer'}],
                    'domain_complete': False, 'next_offset': 7}
        session = Mock(capability_directory=Mock(return_value={}), schemas=Mock(return_value=[{'type': 'function', 'function': {'name': 'read'}}]),
                       handle=Mock(return_value=evidence))
        def complete(_endpoint, messages, **options):
            seen.append(options['tools'])
            if options['tools']:
                return {'tool_calls': [self.call('read', {'offset': 0})]}
            self.assertIn('budget is now exhausted', messages[-1]['content'])
            returned = [json.loads(m['content']) for m in messages if m['role'] == 'tool']
            self.assertEqual(returned, [evidence] * 7)
            return {'content': '{"strategy_summary":"Model-authored assessment"}', 'finish_reason': 'stop'}
        invoker = RoleModelInvoker(complete)
        result = invoker.invoke(ModelRoleConfig(endpoint=endpoint('m')), [], role_name='supreme',
                                tool_session=session, max_rounds=8)
        self.assertEqual(result['strategy_summary'], 'Model-authored assessment')
        self.assertEqual(invoker.calls, 8)
        self.assertEqual(session.handle.call_count, 7)
        self.assertIsNone(seen[-1])

    def test_final_response_round_cannot_execute_another_query(self):
        session = Mock(schemas=Mock(return_value=[]), capability_directory=Mock(return_value={}))
        complete = Mock(return_value={'tool_calls': [self.call('read', {'offset': 0})]})
        with self.assertRaisesRegex(PlanningError, 'discovery budget exhausted; no further tool calls executed'):
            RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
                role_name='supreme', tool_session=session, max_rounds=1)
        self.assertEqual(complete.call_count, 1)
        session.handle.assert_not_called()

    def test_final_round_only_exposes_plan_finalizer_and_preserves_validation(self):
        session = Mock(capability_directory=Mock(return_value={}), schemas=Mock(return_value=[{'type': 'function', 'function': {'name': 'read'}}]))
        complete = Mock(return_value={'tool_calls': [self.call()]})
        validate = Mock()
        result = RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
            role_name='economy_planner', tool_session=session, max_rounds=1,
            final_schema=plan_output_schema(), validate_result=validate)
        self.assertEqual([t['function']['name'] for t in complete.call_args.kwargs['tools']], ['finalize_plan'])
        self.assertEqual(result['tasks'], [])
        validate.assert_called_once_with(result)
        session.handle.assert_not_called()

    def test_final_round_truncation_never_returns_or_dispatches_partial_plan(self):
        complete = Mock(return_value={'tool_calls': [self.call()], 'finish_reason': 'length'})
        session, validate = Mock(capability_directory=Mock(return_value={})), Mock()
        with self.assertRaises(PlanningError):
            RoleModelInvoker(complete).invoke(ModelRoleConfig(endpoint=endpoint('m')), [],
                role_name='economy_planner', tool_session=session, max_rounds=1,
                final_schema=plan_output_schema(), validate_result=validate)
        self.assertEqual(complete.call_count, 3)
        session.handle.assert_not_called()
        validate.assert_not_called()

    def test_page_evidence_preserves_handles_and_partial_scope(self):
        provider = Mock(catalog=Mock(return_value=[ToolDefinition(name='instances', domain='economy')]))
        raw = {'status': 'resolver_gap', 'instances': [], 'domain_sizes': {'native_domain': 498},
               'evaluated': 16, 'domain_complete': False, 'next_offset': 16, 'continuation': None,
               'rejected': [{'candidate_index': 0, 'reason': 'This Colony already has a capital building.'}]}
        provider.invoke.return_value = raw
        session = ModelToolSession(LazyToolRegistry(provider), session_id='s', country_id='0', role=AgentRole.ECONOMY)
        session.handle('load_tools', {'names': ['instances']})
        response = session.handle('instances', {'offset': 0})
        self.assertIsNone(raw.get('scope'))
        self.assertIn('incomplete/empty page', response['page_scope'])
        evidence = session.evidence()
        self.assertEqual(evidence[0]['result']['next_offset'], 16)
        self.assertFalse(evidence[0]['result']['domain_complete'])
        self.assertEqual(len(evidence[0]['result_sha256']), 64)
        raw2 = {**raw, 'instances': [{'instance_id': 'a'*32, 'action_type': 'fixture', 'parameters': {'target': 1}}]}
        session._record_observation('instances', {'offset': 16}, raw2)
        self.assertEqual(session.evidence()[-1]['result']['instances'][0]['instance_id'], 'a'*32)
        evidence[0]['result']['next_offset'] = 0
        self.assertEqual(session.evidence()[0]['result']['next_offset'], 16)

    def test_preparation_checks_offer_without_post(self):
        service = Mock(campaign_id='s', authority=SimpleNamespace(actor_country_id=0, application_id='app'))
        adapter = NativeHarnessAdapter({('s', '0', 'app'): service}, application_id='app', domain='economy')
        action = HarnessAction(action_type='fixture', arguments={'instance_id': 'tech_administrative_ai'})
        service._offer_action.side_effect = ValueError('Invalid server-issued instance handle')
        with self.assertRaisesRegex(ValueError, 'Invalid server-issued'):
            adapter.prepare_action('s', '0', action)
        service._offer_action.side_effect = None
        service._offer_action.return_value = SimpleNamespace(action_type='different')
        with self.assertRaisesRegex(ValueError, 'another action'):
            adapter.prepare_action('s', '0', action)
        service.execute_instance.assert_not_called()
        service.available_instances.assert_not_called()

    def test_optional_diplomacy_writer_requires_initialized_healthy_adapter(self):
        service = Mock(_diplomacy=None, errors={}, read_only_planning=False,
                       native_ports=SimpleNamespace(adapters={'x': 1}, catalog=lambda *a: []))
        service.autonomous_domain_allowed.return_value = (True, 'authorized')
        service._in_diplomacy_dialogue.return_value = False
        service._political_planning_allowed.side_effect = lambda country: service.autonomous_domain_allowed(
            country, 'diplomacy_action')
        service._political_action_contracts.side_effect = lambda _country: service._diplomacy.action_contracts()
        tools = PlatformTools(service)
        names = lambda: {t['name'] for t in tools.catalog(session_id='s', country_id='0')}
        self.assertNotIn('diplomacy_action', names())
        self.assertIn('political_context', names())
        service._diplomacy = SimpleNamespace(action_contracts=lambda: {'actions': {'mail_send': 'Send a note'}})
        self.assertIn('diplomacy_action', names())
        service.errors['diplomacy'] = 'unavailable'
        self.assertNotIn('diplomacy_action', names())
        service.errors.clear()
        service.autonomous_domain_allowed.return_value = (False, 'not authorized')
        self.assertNotIn('diplomacy_action', names())
        self.assertNotIn('military_create_operation', names())

    def test_handle_preparation_feedback_precedes_any_intent(self):
        fallback, prepared, submitted, wire = PlanningCompletion(), [], [], []
        rounds = []
        def complete(endpoint, messages, **kwargs):
            text = '\n'.join(str(m.get('content', '')) for m in messages)
            if 'You are the responsible department.' not in text:
                return fallback(endpoint, messages, **kwargs)
            wire.append(text)
            handle = 'unissued' if not rounds else 'actual-offer'
            rounds.append(handle)
            task = {'node_id': 'one', 'title': 'Fixture', 'action': {'action_type': 'fixture',
                    'arguments': {'instance_id': handle}}}
            if len(rounds) == 2:
                task['state'] = 'verified'
            return {'tool_calls': [self.call(arguments={'title': 'Fixture', 'objective': 'Fixture', 'tasks': [
                task]})]}
        def prepare(s, c, action):
            prepared.append(action.arguments['instance_id'])
            if action.arguments['instance_id'] != 'actual-offer':
                self.assertEqual(submitted, [])
                raise ValueError('Offer does not exist in current world')
            return action
        with tempfile.TemporaryDirectory() as directory:
            harness = AgentHarness(Path(directory) / 'h.sqlite', full_config(), completion_fn=complete,
                action_preparer=prepare, submit_callback=lambda r: submitted.append(r) or SubmissionReceipt(accepted=True))
            result = harness.handle_event('s', 'c', HarnessEvent(event_id='e', event_chain_id='e',
                kind='player_message', payload={'role': 'economy', 'message': 'Fixture'}), observation())
        self.assertEqual(result.errors, [])
        self.assertEqual(rounds, ['unissued', 'actual-offer', 'actual-offer'])
        self.assertIn('Offer does not exist in current world', wire[-1])
        self.assertIn('execution state belongs to the executor', wire[-1])
        self.assertEqual(len(submitted), 1)
        self.assertEqual(submitted[0].arguments['instance_id'], 'actual-offer')

    def test_actual_department_evidence_reaches_experts_and_responsible_department(self):
        fallback = PlanningCompletion()
        provider = Mock(catalog=Mock(return_value=[ToolDefinition(name='instances', domain='economy')]),
            invoke=Mock(return_value={'status': 'resolver_gap', 'instances': [],
                'domain_complete': False, 'next_offset': 16, 'evaluated': 16,
                'domain_sizes': {'native_domain': 498}}))
        queries, seen = [], []
        def complete(endpoint, messages, **kwargs):
            text = '\n'.join(str(m.get('content', '')) for m in messages)
            if endpoint.model_id == 'model-supreme':
                value = json.loads(fallback(endpoint, messages, **kwargs)['content'])
                value['expert_consultation'] = dict(event_id='e', event_chain_id='e', department='economy', count=2, reason='Discuss event')
                return {'content': json.dumps(value)}
            if 'Form a concise department brief' in text:
                if not queries:
                    queries.append(1)
                    return {'tool_calls': [self.call('load_tools', {'names': ['instances']})]}
                if len(queries) == 1:
                    queries.append(1)
                    return {'tool_calls': [self.call('instances', {'offset': 0})]}
                return fallback(endpoint, messages, **kwargs)
            if 'independent HIMA proposer' in text or 'You are the responsible department.' in text:
                seen.append(text)
                self.assertIn('actual_read_only_tool_result', text)
                layer = next(m['content'] for m in messages if m.get('content', '').startswith('[LAYER 7:'))
                instruction = json.loads(layer.split('\n', 1)[1])['extra_instruction']
                self.assertIn('"next_offset": 16', instruction)
                self.assertIn('"domain_complete": false', instruction)
                self.assertIn('model opinion', text)
            if 'You are the responsible department.' in text:
                return {'tool_calls': [self.call()]}
            return fallback(endpoint, messages, **kwargs)
        with tempfile.TemporaryDirectory() as directory:
            harness = AgentHarness(Path(directory) / 'h.sqlite', full_config(), completion_fn=complete, tool_provider=provider)
            result = harness.handle_event('s', 'c', HarnessEvent(event_id='e', event_chain_id='e',
                kind='emergency', requires_leader=True, payload={'role': 'economy', 'message': 'Fixture'}), observation())
        self.assertEqual(result.errors, [])
        self.assertEqual(len(seen), 3)


if __name__ == '__main__':
    unittest.main()
