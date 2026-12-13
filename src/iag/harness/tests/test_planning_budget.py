import json

from iag.harness.contracts import HarnessEvent
from iag.harness.planning_budget import fit_planning_request
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation, endpoint
from iag.harness.tests.test_planner_runtime import PlanningCompletion
from iag.infrastructure.llm.model_client import chat_completion_body, request_input_tokens


def test_oversized_department_turn_reaches_transport_and_records_omissions(tmp_path):
    config = full_config()
    config.economy.endpoint.model_context_window_tokens = 32768
    config.economy.endpoint.max_output_tokens = 4096
    sent = []
    def complete(ep, messages, **kwargs):
        sent.append(chat_completion_body(ep, messages, **kwargs))
        return PlanningCompletion()(ep, messages, **kwargs)
    harness = AgentHarness(tmp_path / "h.sqlite", config, completion_fn=complete)
    obs = observation(country_id="16777218", domains={"economy": {
        "country": {"minerals": 125}, "planets": [{"colony_id": 17, "details": "甲" * 36500}]}})
    result = harness.handle_event("s", "16777218", HarnessEvent(
        event_id="test", event_chain_id="test", kind="player_message",
        payload={"role": "economy", "message": "Keep this request."}), obs)
    assert sent, result.errors
    record = result.model_dump(mode="json")["context_pruning"][0]
    assert record["input_limit"] == 28672 < record["estimated_before"]
    assert record["estimated_after"] == request_input_tokens(sent[0]) <= 28672
    assert "current_state.domains.economy.planets" in record["omitted"]
    text = json.dumps(sent[0])
    assert all(item in text for item in ["16777218", "2200.01.01", "Keep this request.", "minerals"])
    assert obs.state["domains"]["economy"]["planets"][0]["details"] == "甲" * 36500


def test_prioritize_current_facts_and_obey_explicit_input_cap():
    ep = endpoint("custom")
    current = {"recent_changes": ["a" * 14000], "current_state": {"domains": {"economy": {"country": 5}}}}
    messages = [{"role": "user", "content": "[LAYER 7: current_context]\n" + json.dumps(current)}]
    assert fit_planning_request(ep, messages, None, {}, "economy", 1) == (messages, None)
    ep.max_input_tokens = 1000
    fitted, log = fit_planning_request(ep, messages, None, {}, "economy", 1)
    assert log["omitted"] == ["recent_changes"]
    assert log["estimated_after"] <= 1000
    assert "country" in fitted[0]["content"]
    assert "a" * 14000 in messages[0]["content"]

def test_department_answer_packet_keeps_dated_coverage_and_removes_whole_rows():
    ep = endpoint("custom").model_copy(update={"max_input_tokens": 800})
    packet = {"S4": {"domain": "economy", "data": "x" * 8000},
              "S5": {"domain": "coverage", "data": "2201.02.02"}}
    messages = [
        {"role": "user", "content": "Answer.\nDepartment answer evidence (S-references):\n" + json.dumps(packet)},
        {"role": "user", "content": "[LAYER 7: current_context]\n{}"},
    ]
    fitted, log = fit_planning_request(ep, messages, None, {}, "economy", 1, answer_packet=messages[0])
    assert log["estimated_after"] <= 800
    assert log["omitted"] == ["department_answer_evidence.S4"]
    assert json.loads(fitted[0]["content"].splitlines()[-1]) == {"S5": packet["S5"]}
