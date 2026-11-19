import json
from copy import deepcopy

import pytest

from iag.harness.contracts import HarnessConfig, HarnessEvent
from iag.harness.planner import PlanningError, RoleModelInvoker
from iag.harness.profiles import qwopus_platform_profile
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation


def test_qwopus_roles_and_expert_lenses_are_distinct_not_distinct_weights():
    profile = qwopus_platform_profile()
    prompts = [role['system_prompt'] for role in profile['roles'].values()]
    assert len(set(prompts)) == 4
    assert 'construction queues' in profile['roles']['economy']['system_prompt']
    assert 'operational control' in profile['roles']['military']['system_prompt']
    assert "another country's acceptance" in profile['roles']['diplomacy']['system_prompt']
    assert len({e['system_prompt'] for e in profile['experts']}) == 3
    assert len({e['checkpoint_id'] for e in profile['experts']}) == 1


def test_direct_qwopus_endpoints_preserve_roles_context_and_no_authority():
    original = qwopus_platform_profile()
    urls = {role['model']['model']: f'http://127.0.0.1:{12401+i}/v1'
            for i, role in enumerate([original['roles']['supreme_leader'], *original['experts']])}
    profile = qwopus_platform_profile(instance_urls=urls)
    for role in [*profile['roles'].values(), *profile['experts']]:
        assert role['model']['base_url'] == urls[role['model']['model']]
        assert role['model']['model_context_window_tokens'] == 120000
        assert role['model']['timeout_seconds'] == 3600
        assert role['model']['sdk_max_retries'] == 0
        assert role['model']['max_output_tokens'] == 16384
        assert role['model']['timeout_seconds'] > role['model']['max_output_tokens'] / 7
    assert not profile['execution_authorized'] and not profile['allowed_actions']
    assert set(profile['roles']) == {'supreme_leader', 'economy', 'military', 'diplomacy'}
    assert original['roles']['economy']['model']['base_url'] == 'http://127.0.0.1:1234/v1'
    assert original['roles']['economy']['model']['timeout_seconds'] == 180
    assert original['roles']['economy']['model']['max_output_tokens'] == 4096
    assert original['query_max_output_chars'] == HarnessConfig().query_max_output_chars == 16_000
    assert profile['query_max_output_chars'] == 65_536
    assert all(profile['roles'][name]['system_prompt'] == role['system_prompt']
               for name, role in original['roles'].items())
    assert [e['system_prompt'] for e in profile['experts']] == [
        e['system_prompt'] for e in original['experts']]


@pytest.mark.parametrize('urls', [{}, {'qwopus3.5-9b-v3': 'http://localhost:12401/v1'},
                                  dict.fromkeys(['qwopus3.5-9b-v3' + (f':{i}' if i > 1 else '')
                                                 for i in range(1, 5)], 'file:///tmp/api')])
def test_direct_qwopus_rejects_partial_or_invalid_routing(urls):
    with pytest.raises(ValueError):
        qwopus_platform_profile(instance_urls=urls)


def test_model_owned_research_does_not_fall_back_to_autopicker(tmp_path):
    config = full_config()
    calls = []
    harness = AgentHarness(tmp_path/'harness.sqlite', config,
                           submit_callback=lambda request: calls.append(request))
    view = observation()
    view.state['research'] = {'available': [{'technology_id': 'tech_a', 'area': 'physics'}]}
    result = harness.tick('s', 'c', view, run_models=False)
    assert not result.submitted and not calls
    assert 'research' not in result.planned_roles


def test_invalid_plan_is_returned_to_model_without_rewriting_or_submitting():
    messages_seen = []
    invalid = {'tasks': [{'action': 'invented'}]}
    corrected = {'tasks': [], 'objective': 'No grounded action available'}

    def completion(endpoint, messages, **kwargs):
        messages_seen.append(deepcopy(messages))
        return {'content': json.dumps(invalid if len(messages_seen) == 1 else corrected)}

    def validate(result):
        if result['tasks']:
            raise ValueError('Unknown action invented')

    result = RoleModelInvoker(completion).invoke(
        full_config().economy, [{'role': 'user', 'content': 'Plan'}],
        role_name='economy_planner', validate_result=validate,
    )
    assert result == corrected
    assert json.loads(messages_seen[1][-2]['content']) == invalid
    assert 'before any submission' in messages_seen[1][-1]['content']


def test_invalid_plan_repair_is_bounded():
    calls = []

    def completion(endpoint, messages, **kwargs):
        calls.append(1)
        return {'content': '{}'}

    def reject(value):
        raise ValueError('Still invalid')

    with pytest.raises(ValueError, match='Still invalid'):
        RoleModelInvoker(completion).invoke(full_config().economy, [],
            role_name='economy_planner', validate_result=reject)
    assert len(calls) == 3


def test_expert_invalid_json_gets_bounded_syntax_feedback_without_strategy_rewrite():
    seen = []
    invalid = '{"assessment":"Wait", "actions":[{"action_type":"invented", {]}'
    corrected = {'assessment': 'No grounded action', 'actions': []}

    def completion(endpoint, messages, **kwargs):
        seen.append(deepcopy(messages))
        return {'content': invalid if len(seen) == 1 else json.dumps(corrected), 'finish_reason': 'stop'}

    result = RoleModelInvoker(completion).invoke(full_config().economy, [], role_name='expert')
    assert result == corrected
    assert seen[1][-2]['content'] == invalid
    assert 'Response validation failed before any submission' in seen[1][-1]['content']
    assert 'originally requested schema' in seen[1][-1]['content']
    assert 'tasks=[]' not in seen[1][-1]['content']


def test_expert_syntax_corrections_share_the_truncation_budget():
    calls = []

    def completion(endpoint, messages, **kwargs):
        calls.append(1)
        return {'content': '{', 'finish_reason': 'length' if len(calls) == 1 else 'stop'}

    with pytest.raises(PlanningError, match='JSON object'):
        RoleModelInvoker(completion).invoke(full_config().economy, [], role_name='expert')
    assert len(calls) == 3


@pytest.mark.parametrize('include_tools', [False, True])
def test_truncated_intent_never_reaches_plan_or_tools(include_tools):
    seen = []
    validated = []

    def completion(endpoint, messages, **kwargs):
        seen.append(deepcopy(messages))
        if len(seen) == 1:
            result = {'content': '{"untrusted":true}', 'finish_reason': 'length'}
            if include_tools:
                result['tool_calls'] = [{'function': {'name': 'must_not_execute', 'arguments': '{}'}}]
            return result
        return {'content': '{"complete":true}', 'finish_reason': 'stop'}

    result = RoleModelInvoker(completion).invoke(full_config().economy, [],
        role_name='expert', validate_result=validated.append)
    assert result == {'complete': True}
    assert validated == [result]
    assert len(seen) == 2
    assert 'No tool calls or actions' in seen[-1][-1]['content']


def test_repeated_truncation_is_bounded_without_replaying_any_intent():
    seen = []

    def completion(endpoint, messages, **kwargs):
        seen.append(1)
        return {'content': '{}', 'finish_reason': 'length'}

    with pytest.raises(PlanningError, match='output token limit'):
        RoleModelInvoker(completion).invoke(full_config().economy, [], role_name='expert')
    assert len(seen) == 3


def test_plan_feedback_reports_shape_and_unknown_actions_together(tmp_path):
    from iag.harness.tests.test_planner_runtime import PlanningCompletion
    from iag.harness.tests.test_tools import Provider

    fallback = PlanningCompletion()
    feedback = []
    submitted = []

    def completion(endpoint, messages, **kwargs):
        text = "\n".join(str(m.get('content', '')) for m in messages)
        if 'You are the responsible department.' not in text:
            return fallback(endpoint, messages, **kwargs)
        if not feedback:
            feedback.append(None)
            return {'content': json.dumps({'tasks': [{'action': {
                'action_type': 'research', 'title': 'misnested title'}}]})}
        feedback.append(messages[-1]['content'])
        return {'content': json.dumps({'tasks': [], 'objective': 'Model chooses to wait'})}

    harness = AgentHarness(tmp_path / 'harness.sqlite', full_config(),
                           tool_provider=Provider(), completion_fn=completion,
                           submit_callback=lambda request: submitted.append(request))
    result = harness.handle_event('s', 'c', HarnessEvent(
        event_id='test', event_chain_id='test', kind='player_message',
        payload={'role': 'economy', 'message': 'Assess current opportunities'}), observation())
    assert not result.errors and not submitted
    assert len(feedback) == 2
    assert "Action 'research' is not a discovered write tool" in feedback[1]
    assert 'Field required' in feedback[1]
    assert 'Exact writable action_type values in this scope: ["build_on_planet"]' in feedback[1]
