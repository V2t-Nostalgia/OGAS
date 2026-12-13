import json
from types import SimpleNamespace

import pytest

from iag.harness.context import BaselineResult
from iag.harness.contracts import AgentRole
from iag.harness.planner import HimaPlanningService
from iag.harness.player_explanation import PlayerExplanation, model_task
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_window_offer_grounding import FIRST, Offers, QUERY, TECH, suggestion
from iag.harness.tools import LazyToolRegistry
from iag.rules.parser import Node


def research_rules(technology="tech_power_plant_2"):
    labels = {"tech_power_plant_2": "力场调制", "tech_lab": "实验室技术", "PHYSICS": "物理学"}
    root = Node(technology, children=(
        Node("modifier", children=(Node("planet_technician_energy_produces_mult", value="0.05"),)),
    ))
    return SimpleNamespace(
        definition_nodes=lambda key, family: (root,) if key == technology and family == "technology" else (),
        event_choices=SimpleNamespace(label=lambda key, locale: {"text": labels[key]} if key in labels else None),
        package=SimpleNamespace(game_version="4.6.0", status="ready"),
    )


def saved():
    obs = observation()
    obs.state.update({"source": "save", "game_version": "4.6.0", "player_language": "zh-CN", "domains": {
        "military": {"fleets": [{"fleet_id": 7, "saved_name": {"key": "第一舰队", "literal": True},
                                "movement": {"current_system_id": 365}}],
                     "systems": [{"system_id": key, "saved_name": {"key": name, "literal": True}}
                                 for key, name in ((365, "边境星系"), (0, "太阳"), (371, "远端星系"))]},
        "economy": {"planets": [{"colony_id": 33, "planet_id": 159}]},
    }})
    return obs.model_copy(update={"snapshot_id": "fixture-save"})


def test_player_facts_use_matching_route_and_current_offer_only():
    proof = PlayerExplanation(AgentRole.MILITARY, saved())
    params = {"fleet_id": 7, "destination_system_id": 0}
    proof.record("Q1", QUERY, {"action_type": "move_fleet"}, {"result": {
        "schema": "native_action_query.v1", "instances": [{"instance_id": FIRST, "parameters": params}],
    }})
    proof.record("Q2", "path", {}, {"result": {"schema": "military_known_hyperlane_paths.v1", "paths": [
        {"source_system_id": 365, "target_system_id": 371, "direct_neighbors": [0],
         "status": "observed_path", "path": [365, 0, 130, 371]},
        {"source_system_id": 365, "target_system_id": 0, "direct_neighbors": [0],
         "status": "observed_path", "path": [365, 0]},
    ]}})
    session = SimpleNamespace(native_offers={("move_fleet", FIRST): SimpleNamespace(parameters=params)})
    task = model_task(suggestion(FIRST, "move_fleet"))
    facts = proof.facts(task, session)
    assert facts[2] == "Q1.1"
    assert facts[1] == "计划将第一舰队从边境星系调往太阳。 存档显示两地之间有一条直连航道。"
    assert facts[3]["proof"]["path"] == {"source_ref": "Q2.2", "system_ids": [365, 0], "hops": 1}
    assert facts[3]["proof"]["navigation"]["estimated_travel_days"] is None
    assert proof.facts(task, SimpleNamespace(native_offers={}))[2] is None
    assert "已查存档航道" not in proof.facts(task, SimpleNamespace(native_offers={}))[1]

    def check(text, refs):
        return proof.check({"text": text, "evidence_refs": refs}, *facts[2:])[1]

    assert check("为后续侦察做准备 — [system:0]。", ["Q1.1"]) == "shown"
    assert check("为后续侦察做准备 — [system:371]。", ["Q1.1", "Q2.1"]) == "subject_outside_selected_task"
    assert check("为后续侦察做准备，其他目的地不可达。", ["Q1.1", "Q2.2"]) == "quantifier_without_matching_exhaustive_scope"
    whole_scope = "为后续侦察做准备；在授权存档图中，星系 365 仅有 1 个直连邻居（0）。"
    assert check(whole_scope, ["Q1.1"]) == "quantifier_without_matching_exhaustive_scope"
    assert check(whole_scope, ["Q1.1", "Q2.2"]) == "shown"
    text, _ = proof.check({"text": whole_scope, "evidence_refs": ["Q1.1", "Q2.2"]}, *facts[2:])
    assert text.endswith("存档中，边境星系的直连星系为太阳。")
    assert check(whole_scope.replace("1 个", "2 个"), ["Q1.1", "Q2.2"]) == "quantifier_without_matching_exhaustive_scope"


@pytest.mark.parametrize("rewrite_is_valid", (True, False))
def test_one_intent_revision_cannot_change_or_drop_a_quoted_action(rewrite_is_valid):
    steps = []
    task = {**suggestion(FIRST), "title": "Unverified facts", "objective": "The capital has a factory",
            "player_intent": {"text": "首都已经有一座在建工厂。", "evidence_refs": ["Q1.1"]}}

    def complete(_endpoint, messages, *, tools, **_):
        steps.append(messages)
        if len(steps) == 1:
            value = {"action_type": "start_research"}
            name = QUERY
        elif len(steps) == 2:
            value = {"tasks": [task], "strategy_summary": "All fleets can reach every system"}
            name = "finalize_plan"
        else:
            assert tools is None
            value = {"intents": {"0": {"text": "优先支撑能源供给。" if rewrite_is_valid else "科技只需 7 天。",
                                      "evidence_refs": ["Q1.1"]}}, "tasks": []}
            return {"content": json.dumps(value)}
        return {"tool_calls": [{"id": "call", "function": {"name": name, "arguments": json.dumps(value)}}]}

    planner = HimaPlanningService(full_config(), completion_fn=complete, tool_registry=LazyToolRegistry(Offers()),
                                  rules_provider=lambda _: research_rules(TECH["technology_id"]))
    outcome = planner.plan_department(role=AgentRole.ECONOMY, observation=saved(),
        baseline=BaselineResult(baseline={}), directive="", compressed_history="", tools=[])
    assert outcome.errors == [] and outcome.model_calls == len(steps) == 3
    assert outcome.plan.tasks[0].action.arguments == {"instance_id": FIRST}
    assert outcome.plan.objective == outcome.player_message
    assert "在物理学领域研究「实验室技术」" in outcome.player_message
    assert TECH["technology_id"] not in outcome.player_message
    assert "在建工厂" not in outcome.player_message and "7 天" not in outcome.player_message
    assert "reach" not in outcome.player_message
    [audit] = outcome.intent_audit
    assert audit["revision_requested"] is True
    assert audit["status"] == ("revised" if rewrite_is_valid else "suppressed")


def test_2200_window_two_rejects_mineral_intent_for_field_modulation():
    proof = PlayerExplanation(AgentRole.ECONOMY, saved(), research_rules())
    params = {"area": "physics", "technology_id": "tech_power_plant_2"}
    offer = {"instance_id": FIRST, "parameters": params}
    proof.record("Q1", QUERY, {"action_type": "start_research"}, {"result": {
        "schema": "native_action_query.v1", "instances": [offer],
    }})
    session = SimpleNamespace(native_offers={("start_research", FIRST): SimpleNamespace(parameters=params)})
    facts = proof.facts(model_task(suggestion(FIRST)), session)
    wrong = {"text": "优先补充矿物产能。", "evidence_refs": ["Q1.1"]}
    correct = {**wrong, "text": "优先支撑能源供给。"}
    assert proof.check(wrong, *facts[2:]) == (None, "research_intent_unproven")
    assert proof.check(correct, *facts[2:]) == ("优先支撑能源供给。", "shown")
    assert offer["supported_research_intents"] == ["优先支撑能源供给"]
    assert facts[1] == "计划在物理学领域研究「力场调制」。"
    assert facts[3]["proof"]["research_topics"]["energy"]["modifier"] == "planet_technician_energy_produces_mult"
