"""Military conversation queries/status do not turn into executable plans."""
import json

import pytest

from iag.harness.contracts import AgentRole, SubmissionReceipt, ToolDefinition
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_military_player_names import domain
from iag.harness.player_explanation import PlayerExplanation
from iag.harness.tests.test_player_explanation import saved

QUERY = "fleet_operations__inspect_native_instances"
HANDLE = "f" * 32


class Movement:
    def __init__(self):
        self.queries = []

    def catalog(self, **_):
        scope = dict(domain="military", application_id="fleet_operations")
        return [ToolDefinition(name="move_fleet", read_only=False, tags=["native_session_post"], **scope),
                ToolDefinition(name=QUERY, tags=["native_capability_discovery"], **scope)]

    def invoke(self, *, name, arguments, **_):
        assert name == QUERY
        self.queries.append(arguments)
        return {"schema": "native_action_query.v1", "status": "native_valid", "instances": [{
            "instance_id": HANDLE, "parameters": {"fleet_id": 3, "destination_system_id": 551}}]}


@pytest.mark.parametrize(("kind", "message", "query"), [
    ("query", "查询native命令候选", True),
    ("status", "你执行操作了么", False),
    ("decision", "现有舰队前进到盖尔多", True),
])
def test_conversation_uses_explicit_read_or_decision_result(tmp_path, kind, message, query):
    provider = Movement()
    submissions, requests = [], []

    def completion(_endpoint, messages, *, tools, **_):
        requests.append(messages)
        # No early task dispatch before the final conversation intent is known.
        assert "prepare_plan_task" not in {row['function']['name'] for row in tools or []}
        if query and not provider.queries:
            name, arguments = QUERY, {"action_type": "move_fleet", "target": {"fleet_id": 3, "destination_system_id": 551}}
        else:
            name = "finalize_plan"
            arguments = {"reply_kind": kind, "tasks": []}
            if kind == "decision":
                arguments["tasks"] = [{"node_id": "advance", "action": {
                    "action_type": "move_fleet", "arguments": {"instance_id": HANDLE}}}]
        return {"tool_calls": [{"id": f"call-{len(requests)}", "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    harness = AgentHarness(tmp_path / 'harness.sqlite', full_config(), completion_fn=completion, tool_provider=provider,
        submit_callback=lambda request: submissions.append(request) or SubmissionReceipt(accepted=True, verified=False,
                                                                                       evidence={"outcome_tier": "dispatched"}))
    observed = observation(country_id='0', game_date='2201.01.01', domains={"military": domain()})
    observed.state.update(source='save', game_version='4.6.1', player_language='zh-CN')
    result = harness.tick('s', '0', observed, event={"event_id": "one", "event_chain_id": "one", "kind": "player_message",
        "payload": {"role": "military", "message": message}}, run_models=True)
    assert not result.errors
    reply, = result.role_responses
    assert reply['reply_kind'] == kind
    if kind == 'decision':
        assert AgentRole.MILITARY in result.planned_roles
        assert len(submissions) == 1
        assert harness.inspect_empire('s', '0')['plans'][0]['plan_id']
    else:
        assert not result.planned_roles and not submissions
        assert not harness.inspect_empire('s', '0')['plans']
        assert "只读查询" in reply['message'] if kind == 'query' else "近期执行记录中没有舰队移动提交" in reply['message']


@pytest.mark.parametrize(("state", "arrival", "expected"), [
    ("accepted", {}, "仍待存档确认"),
    ("unknown", {}, "不会自动重发"),
    ("verified", {"requested_destination_reached": True}, "存档确认"),
    ("failed", {}, "没有抵达的确认"),
])
def test_status_answer_keeps_acceptance_arrival_and_unknown_distinct(state, arrival, expected):
    proof = PlayerExplanation(AgentRole.MILITARY, saved())
    text = proof.conversation_facts('status', movement_feedback={"actions": [{"state": state, "arrival": arrival}]})
    assert expected in text
    assert "没有提交新的游戏命令" in text
