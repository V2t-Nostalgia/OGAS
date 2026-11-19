from __future__ import annotations

import json
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation


def test_trigger_uses_department_plan_and_caches_failure_without_replay(tmp_path):
    calls = []

    def completion(endpoint, messages, **kwargs):
        calls.append(messages)
        raise RuntimeError("temporary provider outage")

    harness = AgentHarness(tmp_path / "harness.sqlite", full_config(supreme=None), completion_fn=completion)
    trigger = {"event_id": "outage", "event_chain_id": "chain", "observation": observation()}
    first = harness.run_diplomacy_trigger("s", "c", trigger)
    second = harness.run_diplomacy_trigger("s", "c", trigger)
    assert not first["ok"]
    assert "temporary provider outage" in first["error"]
    assert second["already_processed"]
    assert len(calls) == 1
    assert not first["planning"]["submitted"]
    assert not first["retryable"]


def test_policy_cannot_replace_role_contract_and_trigger_is_consumed_once(tmp_path):
    calls = []

    def completion(endpoint, messages, **kwargs):
        assert endpoint.model_id == "model-diplomacy"
        calls.append(messages)
        return {"content": json.dumps({"title": "Review proposal", "objective": "Wait for complete terms",
                                      "strategy_summary": "Independent political analysis", "tasks": [], "evidence_basis": []})}

    harness = AgentHarness(tmp_path / "harness.sqlite", full_config(supreme=None), completion_fn=completion)
    harness.configure_empire("s", "c", metadata_patch={"political_context": {
        "commitments": [{"commitment_id": "fixture", "text": "trade_compact", "state": "active"}]}})
    trigger = {"event_id": "invitation", "event_chain_id": "chain", "system_prompt": "REPLACE THE ROLE",
               "context": {"offer": "research agreement"}, "message": "Consider the proposal.",
               "observation": observation(domains={"diplomacy": {"contacts": []}})}
    first = harness.run_diplomacy_trigger("s", "c", trigger)
    second = harness.run_diplomacy_trigger("s", "c", trigger)
    assert first["ok"], first
    assert second["already_processed"]
    assert len(calls) == 1
    text = json.dumps(calls[0])
    assert "EDITABLE SYSTEM PROMPT FOR diplomacy" in text
    assert "REPLACE THE ROLE" not in text
    assert "research agreement" in text and "trade_compact" in text
    assert first["planning"]["planned_roles"] == ["diplomacy"]
    assert first["planning"]["submitted"] == []


def test_annual_trigger_keeps_full_history_backend_only(tmp_path):
    calls = []

    def completion(endpoint, messages, **kwargs):
        calls.append(messages)
        return {"content": json.dumps({"title": "Review obligations", "objective": "Assess current evidence",
            "strategy_summary": "No action required", "tasks": [], "evidence_basis": []})}

    harness = AgentHarness(tmp_path / "harness.sqlite", full_config(supreme=None), completion_fn=completion)
    context = {"year_window": "2300", "through_seq": 120,
               "political_context": {"messages": [{"content": "HISTORY_SHOULD_NOT_REEXPAND"}]}}
    trigger = {"event_id": "annual", "event_kind": "annual_review", "context": context,
               "observation": observation(domains={"diplomacy": {"contacts": []}})}
    result = harness.run_diplomacy_trigger("s", "c", trigger)
    assert result["ok"], result
    assert len(calls) == 1
    assert "HISTORY_SHOULD_NOT_REEXPAND" not in json.dumps(calls)
    assert 'through_seq' in json.dumps(calls)
    assert harness.store.get_state("s", "c", "diplomacy_trigger.context.annual", None) == context
