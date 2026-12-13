"""A current header must not make historical power/stock look current."""

import json
from types import SimpleNamespace
from unittest.mock import Mock, patch

from iag.harness.contracts import AgentRole, HarnessConfig, ModelRoleConfig
from iag.harness.context import BaselineResult, ContextAssembler
from iag.harness.department_chat import DepartmentChatEvidence
from iag.harness.military_state import MilitaryBinding
from iag.harness.planner import DepartmentBudgetExhausted, DepartmentModelBudget, HimaPlanningService
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.player_explanation import PlayerExplanation, model_task
from iag.harness.tests._fixtures import endpoint, observation
from iag.harness.tests.test_military_player_names import domain
from iag.harness.tests.test_player_explanation import saved
from iag.harness.tests.test_window_offer_grounding import FIRST, QUERY, suggestion


def test_strategic_military_and_chat_keep_per_field_dates_visible():
    military = domain()
    military["runtime_observation"] = {
        "status": "native_observation",
        "reason": None,
        "frame": {"game_date": "2201.02.01", "sdk_fingerprint": "private"},
        "saved_source": {"game_date": "2201.01.01", "snapshot_id": "private"},
    }
    military["fact_sources"] = {
        "3": {
            "movement": {"source": "native_runtime", "game_date": "2201.02.01"},
            "military_power": {"source": "save", "game_date": "2201.01.01"},
        }
    }
    obs = observation(
        country_id="0", game_date="2201.02.01", domains={"military": military}
    )
    obs.state.update(
        source="runtime_military_observation",
        player_language="zh-CN",
        fact_sources={"game_date": {"source": "native_runtime"}},
    )
    binding = MilitaryBinding(obs)
    sources = binding.view["observation_sources"]
    assert sources["fleet_fields"]["3"]["movement"]["game_date"] == "2201.02.01"
    assert sources["fleet_fields"]["3"]["military_power"]["game_date"] == "2201.01.01"
    assert binding.manifest()["observation_sources"] == sources
    assert "private" not in json.dumps(sources)
    context = ContextAssembler().build(
        role=AgentRole.MILITARY,
        system_prompt="",
        observation=obs,
        baseline=BaselineResult(baseline={}),
        directive="",
        compressed_history="",
        tools=[],
        military_binding=binding,
        military_observation_mode="strategic",
    )
    text = json.dumps(context.messages)
    assert "native_runtime" in text and "2201.01.01" in text and "2201.02.01" in text
    proof = DepartmentChatEvidence(
        obs, None, "现在是什么日期？", {"name": "地球联合国"}
    )
    assert (
        proof.identity["date"] == "2201.02.01"
        and proof.identity["date_source"] == "native_runtime"
    )
    assert proof.identity["saved_game_date"] == "2201.01.01"


def test_identical_sources_are_shared_without_losing_fleet_zero_or_mixed_dates():
    military = domain()
    military["runtime_observation"] = {"status": "native_observation"}
    fields = {
        "movement": {"source": "native_runtime", "game_date": "2215.02.02"},
        "military_power": {"source": "save", "game_date": "2215.02.01"},
    }
    military["fact_sources"] = {str(i): dict(fields) for i in range(68)}
    military["fact_sources"]["1"] = dict(reversed(list(fields.items())))
    military["fact_sources"]["3"]["movement"] = {"source": "save", "game_date": "2215.02.01"}
    military["fact_sources"]["4"] = {"movement": fields["movement"]}
    binding = MilitaryBinding(observation(domains={"military": military}))
    sources = binding.manifest()["observation_sources"]
    assert sources == binding.view["observation_sources"]
    assert len(sources["fleet_field_groups"]) == 1
    assert set(sources["fleet_fields"]) == {"3", "4"}
    restored = dict(sources["fleet_fields"])
    for group in sources["fleet_field_groups"]:
        restored.update(dict.fromkeys(group["fleet_ids"], group["fields"]))
    assert restored == military["fact_sources"]


def test_department_budget_limit_reaches_the_player_and_scheduler_before_any_model_call():
    for kind, word in (("token", "词元"), ("request", "次数")):
        reason = f"department_model_{kind}_budget_exhausted"
        obs = observation(snapshot_id="snapshot-1", domains={"military": domain()})
        obs.state.update(source="save", player_language="zh-CN")
        complete = Mock()
        planner = HimaPlanningService(
            HarnessConfig(military=ModelRoleConfig(endpoint=endpoint("budget"))), completion_fn=complete
        )
        with patch.object(DepartmentModelBudget, "admit", side_effect=DepartmentBudgetExhausted(reason)):
            result = planner.plan_department(
                role=AgentRole.MILITARY, observation=obs, baseline=BaselineResult(baseline={}),
                directive="", compressed_history="", tools=[], user_message="安装星基模块",
            )
        assert result.no_action_reason == reason
        assert word in result.player_message
        assert result.plan is None
        complete.assert_not_called()


def test_per_field_schema_provenance_is_data_not_an_evidence_envelope():
    presentation = SemanticPresentation(
        scope={"session_id": "s", "country_id": "0", "role": "economy"}, actions=set()
    )
    sources = {
        "schema": {"source": "save", "game_date": "2201.01.01"},
        "stockpile": {"source": "save", "game_date": "2201.01.01"},
    }
    assert presentation.project({"fact_sources": sources}) == {"fact_sources": sources}


def test_movement_reply_dates_old_position_and_separates_current_target_validation():
    obs = saved().model_copy(update={"game_date": "2201.04.02"}, deep=True)
    obs.state.update(
        source="runtime_military_observation",
        fact_sources={"game_date": {"source": "native_runtime"}},
    )
    obs.state["domains"]["military"].update(
        runtime_observation={
            "status": "unavailable",
            "saved_source": {"game_date": "2201.01.01"},
        },
        fact_sources={"7": {"movement": {"source": "save", "game_date": "2201.01.01"}}},
    )
    proof = PlayerExplanation(AgentRole.MILITARY, obs)
    target = {"fleet_id": 7, "destination_system_id": 0}
    proof.record(
        "Q1",
        QUERY,
        {"action_type": "move_fleet"},
        {
            "result": {
                "schema": "native_action_query.v1",
                "instances": [
                    {
                        "instance_id": FIRST,
                        "parameters": target,
                        "native_validation": {"native_is_valid": True},
                    }
                ],
            }
        },
    )
    session = SimpleNamespace(
        native_offers={("move_fleet", FIRST): SimpleNamespace(parameters=target)}
    )
    facts = proof.facts(model_task(suggestion(FIRST, "move_fleet")), session)
    assert "位置来自2201.01.01的存档" in facts[1] and "游戏现在是2201.04.02" in facts[1]
    assert "已向游戏确认这条移动当前合法" in facts[1]
    assert "从边境星系" not in facts[1]
    assert facts[3]["proof"]["origin_source"] == {
        "source": "save",
        "game_date": "2201.01.01",
    }
