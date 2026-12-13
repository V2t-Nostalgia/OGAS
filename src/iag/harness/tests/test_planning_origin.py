"""System planning keeps ready publication; player replies keep chat evidence."""

import json
from types import SimpleNamespace

import pytest

from iag.harness.calendar import GameDate
from iag.harness.context import BaselineResult
from iag.harness.contracts import AgentRole, SubmissionReceipt, TickResult
from iag.harness.planner import PlanningOutcome
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_window_offer_grounding import (
    FIRST,
    QUERY,
    TECH,
    Offers,
    suggestion,
)

SYSTEM = "Inspect current offers and publish each independent task with prepare_plan_task."
PLAYER = "Review the available research."


def call(name, arguments):
    return {"tool_calls": [{"id": name, "function": {
        "name": name, "arguments": json.dumps(arguments),
    }}]}


def layer(messages, name):
    return next(row["content"].split("\n", 1)[1] for row in messages
                if row.get("content", "").startswith("[LAYER ")
                and row["content"].split("\n", 1)[0].endswith(f": {name}]"))


def review(harness, **kwargs):
    config = harness.base_config
    obs = observation()
    current = GameDate.parse(obs.game_date)
    harness.register_empire("s", "c")
    result = TickResult(session_id="s", country_id="c", game_date=obs.game_date)
    assert harness._run_department(
        role=AgentRole.ECONOMY, session_id="s", country_id="c", observation=obs,
        baseline=BaselineResult(baseline={}), config=config, current=current,
        cadence=harness._cadence("s", "c", current, config), result=result, **kwargs,
    )
    assert not result.errors
    return result


@pytest.mark.parametrize("instruction", [None, "", SYSTEM])
def test_system_review_can_publish_a_ready_task_without_chat_evidence(tmp_path, instruction):
    ready = []
    steps = iter((QUERY, "prepare_plan_task", "finalize_plan"))

    def completion(_endpoint, messages, *, tools, **_):
        names = {tool["function"]["name"] for tool in tools}
        assert "prepare_plan_task" in names
        schema = next(tool["function"]["parameters"] for tool in tools
                      if tool["function"]["name"] == "finalize_plan")
        assert "reply_kind" not in schema["properties"]
        assert not any("Department answer evidence" in row.get("content", "") for row in messages)
        assert SYSTEM not in layer(messages, "main_model_directive")
        if instruction is not None:
            assert "System planning instruction:\n" + instruction in json.loads(
                layer(messages, "current_context"))["extra_instruction"]
        name = next(steps)
        if name == QUERY:
            arguments = {"action_type": "start_research"}
        elif name == "prepare_plan_task":
            arguments = suggestion(FIRST)
        else:
            assert len(ready) == 1 and ready[0].state == "ready_for_revalidation"
            arguments = {"title": "Research", "objective": "Start current research", "tasks": []}
        return call(name, arguments)

    harness = AgentHarness(tmp_path / "system.sqlite", full_config(),
                           completion_fn=completion, tool_provider=Offers())
    result = review(harness, planning_instruction=instruction, on_task_ready=ready.append)
    assert result.planned_roles == [AgentRole.ECONOMY]
    assert ready[0].offer_parameters == TECH
    plan, = harness.inspect_empire("s", "c")["plans"]
    assert plan["plan_id"] == ready[0].plan_id


@pytest.mark.parametrize("reply_kind", ["decision", "query", "status", "clarification"])
@pytest.mark.parametrize("with_system", [False, True])
def test_player_kinds_keep_evidence_and_do_not_publish_before_final_reply(
    tmp_path, reply_kind, with_system,
):
    ready, submissions, requests = [], [], []

    def completion(_endpoint, messages, *, tools, request_options):
        count = request_options["stable_prefix_messages"]
        assert messages[0]["content"].startswith("[LAYER 4:")
        assert all(row["role"] == "system" for row in messages[:3])
        assert all(row["role"] == "user" for row in messages[3:count])
        assert "finalize_plan" in str(messages[:count])
        assert "Department answer evidence" in messages[count]["content"]
        assert PLAYER not in str(messages[:count])
        if requests:
            assert requests[0][:count] == messages[:count]
        requests.append(messages)
        names = {tool["function"]["name"] for tool in tools}
        assert "prepare_plan_task" not in names
        if len(requests) <= 2:
            assert {"search_tools", "finalize_plan"} <= names
        else:
            assert names == {"finalize_plan"}
        schema = next(tool["function"]["parameters"] for tool in tools
                      if tool["function"]["name"] == "finalize_plan")
        assert set(schema["properties"]["reply_kind"]["enum"]) == {
            "decision", "query", "status", "clarification",
        }
        directive = layer(messages, "main_model_directive")
        assert PLAYER in directive and SYSTEM not in directive
        context = json.loads(layer(messages, "current_context"))
        evidence = next(row["content"] for row in messages
                        if "Department answer evidence" in row.get("content", ""))
        packet = json.loads(evidence.split("evidence_basis still uses E-references):\n", 1)[1])
        assert PLAYER in json.dumps(packet) and SYSTEM not in json.dumps(packet)
        if with_system:
            assert SYSTEM in context["extra_instruction"]
        if len(requests) == 1:
            return call(QUERY, {"action_type": "start_research"})
        # All kinds first attempt a task. Non-decisions must reject it before persistence.
        tasks = [suggestion(FIRST)] if len(requests) == 2 else []
        if len(requests) == 3:
            assert "cannot contain executable tasks" in str(messages)
        return call("finalize_plan", {
            "title": "Research review", "objective": "Review available research",
            "reply_kind": reply_kind, "tasks": tasks, "answer_sentences": [],
        })

    def submit(request):
        submissions.append(request)
        return SubmissionReceipt(accepted=True)

    harness = AgentHarness(tmp_path / "player.sqlite", full_config(),
                           completion_fn=completion, tool_provider=Offers(), submit_callback=submit)
    if with_system:
        result = review(harness, user_message=PLAYER, planning_instruction=SYSTEM,
                        on_task_ready=ready.append)
    else:
        result = harness.handle_event("s", "c", {
            "event_id": "chat", "event_chain_id": "chat", "kind": "player_message",
            "payload": {"role": "economy", "message": PLAYER},
        }, observation())
    assert not result.errors and not ready
    reply, = result.role_responses
    assert reply["reply_kind"] == reply_kind
    if reply_kind == "decision":
        assert result.planned_roles == [AgentRole.ECONOMY]
        assert len(harness.inspect_empire("s", "c")["plans"]) == 1
        assert len(submissions) == (0 if with_system else 1)
    else:
        assert len(requests) == 3
        assert not result.planned_roles and not result.submitted and not submissions
        assert not harness.inspect_empire("s", "c")["plans"]


def test_explicit_empty_player_input_still_selects_chat_lane(tmp_path):
    def completion(_endpoint, messages, *, tools, **_):
        assert "prepare_plan_task" not in {tool["function"]["name"] for tool in tools}
        assert any("Department answer evidence" in row.get("content", "") for row in messages)
        return call("finalize_plan", {"reply_kind": "clarification", "tasks": [], "answer_sentences": []})

    harness = AgentHarness(tmp_path / "empty.sqlite", full_config(), completion_fn=completion,
                           tool_provider=Offers())
    result = review(harness, user_message="", planning_instruction=SYSTEM, on_task_ready=lambda _: pytest.fail())
    assert result.role_responses[0]["reply_kind"] == "clarification"


@pytest.mark.parametrize("event_kind", [None, "research_completed", "external_agent_review"])
def test_periodic_and_event_reviews_are_not_player_chat(tmp_path, event_kind):
    requests, submissions = [], []

    def completion(_endpoint, messages, *, tools, request_options):
        count = request_options["stable_prefix_messages"]
        assert messages[count]["content"].startswith("[LAYER 2:")
        if requests:
            assert requests[0][:count] == messages[:count]
        requests.append(messages)
        assert not any("Department answer evidence" in row.get("content", "") for row in messages)
        schema = next(tool["function"]["parameters"] for tool in tools
                      if tool["function"]["name"] == "finalize_plan")
        assert "reply_kind" not in schema["properties"]
        if len(requests) == 1:
            return call(QUERY, {"action_type": "start_research"})
        return call("finalize_plan", {"title": "Research", "objective": "Start research",
                                      "tasks": [suggestion(FIRST)]})

    def submit(request):
        submissions.append(request)
        return SubmissionReceipt(accepted=True)

    harness = AgentHarness(tmp_path / "trigger.sqlite", full_config(), completion_fn=completion,
                           tool_provider=Offers(), submit_callback=submit)
    event = {"event_id": "review", "event_chain_id": "review", "kind": event_kind,
             "payload": {"role": "economy"}} if event_kind is not None else None
    result = harness.tick("s", "c", observation(), event=event,
                          scheduled_roles=frozenset({AgentRole.ECONOMY}))
    assert not result.errors
    assert result.planned_roles == [AgentRole.ECONOMY]
    assert len(submissions) == 1
    assert "reply_kind" not in result.role_responses[0]


@pytest.mark.parametrize("message", [None, PLAYER])
def test_external_delegate_receives_only_actual_player_text(tmp_path, message):
    seen = []

    def delegate(*, role, observation, config, directive, guidance, user_message, event_payload, harness):
        seen.append(user_message)
        return SimpleNamespace(outcome=PlanningOutcome(no_action_reason="External review complete"))

    def no_model(*_, **__):
        pytest.fail("A delegated review must not invoke the internal planner")

    harness = AgentHarness(tmp_path / "delegate.sqlite", full_config(), completion_fn=no_model,
                           department_delegate=delegate)
    review(harness, planning_instruction=SYSTEM, user_message=message)
    assert seen == [message if message is not None else ""]
