import json

from iag.harness.context import BaselineResult
from iag.harness.contracts import AgentRole, PlanNodeState, ToolDefinition
from iag.harness.planner import HimaPlanningService, correction_context
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tools import LazyToolRegistry, ModelToolSession


QUERY = "economy_governance__inspect_native_instances"
BUILD_QUERY = "economy_governance__search_construction_candidates"
SCOPE = {"application_id": "economy_governance", "domain": "economy"}
TECH = {"area": "physics", "technology_id": "tech_lab"}
FIRST, SECOND = "a" * 32, "b" * 32


class Offers:
    def catalog(self, **scope):
        return [
            ToolDefinition(name="start_research", read_only=False, tags=["native_session_post"], **SCOPE),
            ToolDefinition(name="build_building", read_only=False, tags=["native_session_post"], **SCOPE),
            ToolDefinition(name=QUERY, tags=["native_capability_discovery"], **SCOPE),
            ToolDefinition(name=BUILD_QUERY, tags=["native_capability_discovery"], **SCOPE),
        ]

    def invoke(self, *, name, **_):
        if name == BUILD_QUERY:
            return {"schema": "construction_search.v2", "status": "observed", "instances": [
                {"instance_id": "Baaaaaaaaaaaaaaaa.1", "action_type": "build_building",
                 "colony": 0, "zone": 1, "building": "building_lab"},
            ]}
        return {"schema": "native_action_query.v1", "status": "native_valid", "instances": [
            {"instance_id": handle, "parameters": TECH} for handle in (FIRST, SECOND)]}


def suggestion(handle, action="start_research"):
    return {"node_id": handle, "title": "Select current offer",
            "action": {"action_type": action, "arguments": {"instance_id": handle}}}


def test_identical_parameters_and_previous_turn_offer_do_not_share_a_grant():
    registry = LazyToolRegistry(Offers())
    def session():
        return ModelToolSession(registry, session_id="s", country_id="c", role=AgentRole.ECONOMY)
    first = session()
    first.handle(QUERY, {"action_type": "start_research"})
    first.handle(BUILD_QUERY, {"resource": "physics_research"})
    plan = {"tasks": [suggestion(FIRST), suggestion(SECOND),
                      suggestion("Baaaaaaaaaaaaaaaa.1", "build_building")]}
    assert set(first.current_offer_errors(plan)) == {1}
    assert set(session().current_offer_errors(plan)) == {0, 1, 2}


def test_two_different_options_of_one_current_event_cannot_both_enter_plan():
    class Events:
        def catalog(self, **_):
            return [ToolDefinition(name="select_event_option", read_only=False, tags=["native_session_post"], **SCOPE),
                    ToolDefinition(name=QUERY, tags=["native_capability_discovery"], **SCOPE)]

        def invoke(self, **_):
            return {"schema": "native_action_query.v1", "status": "native_valid", "instances": [
                {"instance_id": handle, "parameters": {"open_event_id": 41, "option_index": index}}
                for index, handle in enumerate((FIRST, SECOND))
            ]}

    session = ModelToolSession(LazyToolRegistry(Events()), session_id="s", country_id="c", role=AgentRole.ECONOMY)
    session.handle(QUERY, {"action_type": "select_event_option"})
    assert session.current_offer_errors({"tasks": [suggestion(FIRST, "select_event_option"),
                                                  suggestion(SECOND, "select_event_option")]}) == {
        1: ["select_event_option: keep only one option per open event"]
    }


def test_previous_offer_is_not_compiled_for_planbook_after_revision():
    requests = []
    plan = {"title": "Current research", "objective": "Review the physics slot", "tasks": [suggestion(FIRST)]}

    def complete(_endpoint, messages, **_):
        requests.append(messages)
        return {"content": json.dumps(plan)}

    compiled = []
    planner = HimaPlanningService(full_config(), completion_fn=complete, tool_registry=LazyToolRegistry(Offers()),
                                  plan_preparer=lambda s, c, draft: compiled.extend(draft.tasks))
    result = planner.plan_department(role=AgentRole.ECONOMY, observation=observation(),
        baseline=BaselineResult(baseline={}), directive="", compressed_history="", tools=[])
    assert len(requests) == 2
    assert "this role's current Native query" in requests[-1][-1]["content"]
    assert not result.errors
    assert result.plan.tasks[0].state == compiled[0].state == PlanNodeState.UNGROUNDED


def test_model_feedback_distinguishes_refutation_from_pre_post_rejection():
    rows = correction_context([
        {"observed": "broker_explicitly_rejected", "expected": "start_research", "evidence": {
            "outcome_tier": "rejected_before_post", "error": "Target rejected", "offered_parameters": TECH}},
        {"observed": "accepted_but_postcondition_failed", "expected": "start_research", "evidence": {
            "native_result": {"evidence": {"backend_evidence": {
                "execution_outcome": "effect_refuted_by_save",
                "save_evidence": {"expected": TECH, "observed": {"current_technology_id": None}},
            }}}}},
    ])
    assert [r["outcome"] for r in rows] == ["rejected_before_post", "effect_refuted_by_save"]
    assert rows[0]["parameters"] == rows[1]["parameters"] == TECH
    assert rows[1]["save_evidence"]["observed"] == {"current_technology_id": None}


def test_decided_node_is_published_before_later_query_and_keeps_its_final_plan_identity():
    ready = []
    steps = iter((QUERY, "prepare_plan_task", "prepare_plan_task", BUILD_QUERY, "finalize_plan"))

    def complete(_endpoint, messages, *, tools, **_):
        name = next(steps)
        assert name in {tool["function"]["name"] for tool in tools}
        if name == QUERY:
            arguments = {"action_type": "start_research"}
        elif name == "prepare_plan_task":
            arguments = suggestion(FIRST)
        elif name == BUILD_QUERY:
            assert len(ready) == 1
            arguments = {"resource": "minerals"}
        else:
            arguments = {"title": "Economic decisions", "objective": "Start the decided research", "tasks": []}
        return {"tool_calls": [{"id": f"call-{len(messages)}",
                                "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    planner = HimaPlanningService(full_config(), completion_fn=complete, tool_registry=LazyToolRegistry(Offers()))
    result = planner.plan_department(role=AgentRole.ECONOMY, observation=observation(),
        baseline=BaselineResult(baseline={}), directive="", compressed_history="", tools=[], on_task_ready=ready.append)
    assert not result.errors
    assert len(ready) == 1 and ready[0].offer_parameters == TECH
    assert ready[0].state == "ready_for_revalidation"
    assert ready[0].plan_id == result.plan.plan_id
    assert [task.node_id for task in result.plan.tasks] == [ready[0].task.node_id]
    assert [entry["tool"] for entry in result.tool_timings if entry["completed"]] == [QUERY, BUILD_QUERY]


def test_tool_budget_is_based_on_elapsed_time_without_dropping_completed_offers(monkeypatch):
    from iag.harness import tools

    clock = iter((10.0, 12.25, 14.0, 14.25))
    monkeypatch.setattr(tools, "perf_counter", lambda: next(clock))
    session = ModelToolSession(LazyToolRegistry(Offers()), session_id="s", country_id="c", role=AgentRole.ECONOMY)
    assert session.handle(QUERY, {"action_type": "start_research"})["success"]
    assert session.handle(QUERY, {"action_type": "start_research"})["success"]
    assert [entry["within_budget"] for entry in session.timings] == [False, True]
    assert session.timings[0]["seconds"] == 2.25
    assert not session.current_offer_errors({"tasks": [suggestion(FIRST)]})


def test_budget_reuses_identical_query_and_retains_ready_task_after_rejected_final():
    ready, requests = [], []

    def call(name, arguments):
        return {"id": f"{name}-{len(requests)}", "function": {"name": name, "arguments": json.dumps(arguments)}}

    def complete(_endpoint, messages, *, tools, **_):
        requests.append([json.loads(row["content"]) for row in messages if row["role"] == "tool"])
        step = len(requests)
        if step in (1, 3):
            items = [call(QUERY, {"action_type": "start_research"})]
        elif step == 2:
            items = [call("prepare_plan_task", suggestion(FIRST))]
        else:
            assert [tool["function"]["name"] for tool in tools] == ["finalize_plan"]
            # The model ignores the final-only instruction. No new query may run.
            items = [call(BUILD_QUERY, {"resource": "minerals"})]
        return {"tool_calls": items, "usage": {"total_tokens": 500}}

    config = full_config().model_copy(update={"department_max_model_requests": 4})
    planner = HimaPlanningService(config, completion_fn=complete, tool_registry=LazyToolRegistry(Offers()))
    result = planner.plan_department(role=AgentRole.ECONOMY, observation=observation(),
        baseline=BaselineResult(baseline={}), directive="", compressed_history="", tools=[], on_task_ready=ready.append)
    original, _, repeated = requests[-1]
    assert original["result_ref"] == repeated["previous_result_ref"] == "Q1"
    assert set(repeated) == {"success", "previous_result_ref"}
    assert len(requests) == result.model_calls == 4
    assert len(result.tool_timings) == len(ready) == 1
    assert result.no_action_reason == "department_discovery_closed_before_valid_final_plan"
    assert result.plan.tasks[0].node_id == ready[0].task.node_id
