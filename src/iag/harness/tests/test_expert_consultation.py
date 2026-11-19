import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from pydantic import ValidationError

from iag.harness.contracts import ExpertConsultationRequest, HarnessEvent
from iag.harness.runtime import AgentHarness
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation


@pytest.mark.parametrize("count", [1, 2])
def test_original_department_persists_its_final_plan_after_advice(tmp_path, count):
    calls = []

    def complete(endpoint, messages, **kwargs):
        text = json.dumps(messages)
        calls.append(endpoint.model_id)
        if endpoint.model_id == "model-supreme":
            value = {
                "strategy_summary": "Develop within current evidence",
                "objectives": [],
                "department_requests": {},
                "event_chain_direction": "Review",
                "expert_consultation": {
                    "event_id": "event",
                    "event_chain_id": "chain",
                    "department": "economy",
                    "count": count,
                    "reason": "Review event",
                },
            }
        elif "independent HIMA proposer" in text:
            value = {
                "expert_id": endpoint.model_id,
                "assessment": "Advisory only",
                "objectives": [],
                "actions": [],
                "reasoning_summary": "Independent",
            }
        elif "Form a concise department brief" in text:
            value = {
                "domain": "economy",
                "brief": "Inspect evidence",
                "priorities": [],
                "constraints": [],
            }
        else:
            assert endpoint.model_id == "model-economy"
            assert text.count("Advisory only") == count
            value = {
                "title": "Department decision",
                "objective": "Fixture construction",
                "strategy_summary": "Original department decides",
                "tasks": [
                    {
                        "node_id": "future",
                        "title": "Fixture task",
                        "due": "2200.02.01",
                        "depends_on": [],
                        "action": {
                            "action_type": "build_building",
                            "target_id": "planet-1",
                            "arguments": {"building": "building_lab_1"},
                        },
                    }
                ],
            }
        return {"content": json.dumps(value)}

    def no_dispatch(*args, **kwargs):
        pytest.fail("A future task must not be submitted during the planning test")

    harness = AgentHarness(
        tmp_path / "h.sqlite",
        full_config(),
        completion_fn=complete,
        submit_callback=no_dispatch,
    )
    result = harness.handle_event(
        "s",
        "c",
        HarnessEvent(
            event_id="event",
            event_chain_id="chain",
            kind="war_declared",
            requires_leader=True,
            payload={"role": "economy"},
        ),
        observation(),
    )
    assert not result.errors and result.model_calls == count + 3
    assert calls[-1] == "model-economy"
    plans = harness.store.current_plans("s", "c")
    assert len(plans) == 1 and plans[0]["role"] == "economy"
    assert plans[0]["plan"]["tasks"][0]["node_id"] == "future"
    assert harness.scheduler.tasks("s", "c")[0]["role"] == "economy"


@pytest.mark.parametrize("count", [None, 0, 1, 2])
@pytest.mark.parametrize("department", ["economy", "military", "diplomacy"])
def test_only_leader_authorizes_once_for_event_department(tmp_path, count, department):
    calls = []
    replayed = False

    def complete(endpoint, messages, **kwargs):
        text = json.dumps(messages)
        calls.append((endpoint.model_id, text))
        if endpoint.model_id == "model-supreme":
            value = {
                "strategy_summary": "Strategic review",
                "objectives": [],
                "department_requests": {},
                "event_chain_direction": "Discuss",
            }
            if count is not None:
                value["expert_consultation"] = {
                    "event_id": "war1",
                    "event_chain_id": "war",
                    "department": department,
                    "count": count,
                    "reason": "Major event discussion",
                }
        elif "independent HIMA proposer" in text:
            assert "private expert opinion" not in text
            value = {
                "expert_id": endpoint.model_id,
                "assessment": "private expert opinion",
                "objectives": [],
                "actions": [],
                "reasoning_summary": "Independent",
            }
        elif "Form a concise department brief" in text:
            value = {
                "domain": department,
                "brief": "Evidence only",
                "priorities": [],
                "constraints": [],
            }
        else:
            assert endpoint.model_id == "model-" + department
            assert text.count("private expert opinion") == (
                0 if replayed else (count or 0)
            )
            value = {
                "title": "Wait",
                "objective": "No justified action",
                "strategy_summary": "Keep unknown",
                "tasks": [],
            }
        if endpoint.model_id == "model-diplomacy":
            value["evidence_basis"] = []
        return {"content": json.dumps(value)}

    h = AgentHarness(
        tmp_path / "h.sqlite",
        full_config(),
        completion_fn=complete,
    )

    def event(eid):
        return HarnessEvent(
            event_id=eid,
            event_chain_id="war",
            kind="war_declared",
            requires_leader=True,
            severity="critical",
            payload={"role": department},
        )

    first = h.handle_event("s", "c", event("war1"), observation())
    assert not first.errors
    assert sum(mid.startswith("model-expert") for mid, _ in calls) == (count or 0)
    assert all(mid != "model-coordinator" for mid, _ in calls)
    assert len(calls) == (2 if not count else count + 3)
    assert [mid for mid, _ in calls].count("model-" + department) == (
        1 if not count else 2
    )
    assert first.model_calls == len(calls)
    state = h.store.get_state("s", "c", "expert_consultation.v1")
    assert state["status"] == ("consumed" if count is not None else "empty")
    assert "expert_consultation" not in h.store.get_state(
        "s", "c", h.LEADER_CONTEXT_KEY
    )
    before = len(calls)
    replayed = True
    second = h.handle_event(
        "s", "c", event("war2"), observation(game_date="2200.01.02")
    )
    assert not second.errors
    assert [mid for mid, _ in calls[before:]] == ["model-" + department]


@pytest.mark.parametrize("count", [-1, 3, True, 1.0, "2"])
def test_strict_count(count):
    with pytest.raises(ValidationError):
        ExpertConsultationRequest(
            event_id="e",
            event_chain_id="c",
            department="military",
            count=count,
            reason="Review",
        )


def test_atomic_consumption_and_scope_rejection(tmp_path):
    store = HarnessStore(tmp_path / "h.sqlite")
    scope = {
        "cycle": "cycle",
        "scope": {"snapshot": "s1"},
        "event_id": "e",
        "event_chain_id": "chain",
        "department": "military",
    }
    grant = {**scope, "author": "supreme", "status": "authorized", "count": 2}
    store.set_state("s", "c", "expert_consultation.v1", grant)
    for key, value in [
        ("cycle", "later"),
        ("scope", {"snapshot": "s2"}),
        ("event_id", "e2"),
        ("department", "economy"),
    ]:
        assert store.consume_expert_consultation("s", "c", {**scope, key: value}) == 0
    assert store.consume_expert_consultation("s", "other", scope) == 0
    with ThreadPoolExecutor(max_workers=2) as pool:
        counts = list(
            pool.map(
                lambda _: store.consume_expert_consultation("s", "c", scope), range(2)
            )
        )
    assert sorted(counts) == [0, 2]
    assert store.consume_expert_consultation("s", "c", scope) == 0
    for status, author in [("expired", "supreme"), ("authorized", "military")]:
        store.set_state(
            "s",
            "c",
            "expert_consultation.v1",
            {**grant, "status": status, "author": author},
        )
        assert store.consume_expert_consultation("s", "c", scope) == 0
