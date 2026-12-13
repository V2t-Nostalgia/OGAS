"""A refused movement query must explain the observed blocker, not a canned wait."""
from types import SimpleNamespace

import pytest

from iag.harness.contracts import AgentRole
from iag.harness.player_explanation import PlayerExplanation
from iag.harness.tests.test_player_explanation import saved


def proof(status, reason, *, offers=()):
    result = PlayerExplanation(AgentRole.MILITARY, saved())
    result.record("Q1", "fleet_operations__inspect_native_instances",
                  {"action_type": "move_fleet", "target": {"fleet_id": 7, "destination_system_id": 0}},
                  {"result": {"schema": "native_action_query.v1", "action_type": "move_fleet",
                              "status": status, "reason": reason, "instances": list(offers)}})
    return result


@pytest.mark.parametrize(("reason", "expected"), [
    ("authorized_save_fleet_observation_required", "舰队观测"),
    ("fleet_observation_date_or_actor_differs_from_runtime", "不一致"),
    ("existing_fleet_movement_awaiting_save", "存档确认"),
    ("invocation_path_unavailable", "执行入口"),
])
def test_current_movement_query_blockers_are_visible_and_auditable(reason, expected):
    result = proof("capability_gap", reason)
    assert expected in result.wait_facts()
    row, = result.audit()["queries"]
    assert row["source_ref"] == "Q1" and row["reason"] == reason
    assert row["status"] == "capability_gap"


def test_neighbor_query_limit_is_not_reported_as_unreachable_destination():
    result = proof("rule_not_satisfied", "no_native_valid_visible_hyperlane_neighbor")
    text = result.wait_facts()
    assert "相邻" in text and "不可到达" not in text


def test_unknown_refusal_is_kept_as_unknown_and_preserves_exact_diagnostic():
    result = proof("capability_gap", "a_new_engine_diagnostic")
    assert "原因尚未识别" in result.wait_facts()
    assert "a_new_engine_diagnostic" in result.audit()["queries"][0]["reason"]


def test_no_query_is_distinct_from_no_legal_fleet_offer():
    result = PlayerExplanation(AgentRole.MILITARY, saved())
    assert "未查询" in result.wait_facts()
    assert not result.audit()["queries"]


def test_returned_movement_offer_is_not_labeled_a_missing_offer():
    result = proof("native_valid", None, offers=[{
        "instance_id": "f" * 32, "parameters": {"fleet_id": 7, "destination_system_id": 0},
    }])
    text = result.wait_facts()
    assert "报价" in text and "未选入" in text
    assert "没有可选" not in text


def test_read_only_and_unassigned_windows_are_explicit():
    result = PlayerExplanation(AgentRole.MILITARY, saved())
    session = SimpleNamespace(capability_directory=lambda: {"actions": []})
    assert "只读" in result.wait_facts(tool_session=session, read_only=True)
    assert "移动执行入口" in result.wait_facts(tool_session=session)


@pytest.mark.parametrize("text", ["保留主力以便应对变化。", "先保留现有部署并复查报价。"])
def test_empty_military_plan_does_not_invent_a_hold_rationale(text):
    result = PlayerExplanation(AgentRole.MILITARY, saved())
    accepted, _ = result.check({"text": text, "evidence_refs": ["S0"]})
    assert accepted is None


@pytest.mark.parametrize("quoted", [True, False])
def test_automatic_saved_targets_distinguishes_quotes_from_unvalidated_proposals(quoted):
    result = PlayerExplanation(AgentRole.MILITARY, saved())
    offer = {"instance_id": "f" * 32, "parameters": {"fleet_id": 7, "destination_system_id": 0}}
    if quoted:
        offer["current_quote"] = {"native_validation": {"native_is_valid": True}, "evidence_tier": "native_valid"}
    result.record("Q1", "fleet_operations__inspect_native_instances", {"action_type": "move_fleet"},
                  {"result": {"schema": "automatic_saved_targets.v1", "status": "saved_targets", "instances": [offer],
                              "native_quote_reports": [{"status": "native_valid"}] if quoted else []}})
    text = result.wait_facts()
    assert "未查询" not in text
    if quoted:
        assert "报价" in text and "未选入" in text
        assert result.rows["Q1.1"]["kind"] == "offer"
    else:
        assert "存档候选" in text and "当前报价" in text
        assert "Q1.1" not in result.rows
    row, = result.audit()["queries"]
    assert row["offer_count"] == int(quoted)
    assert row["proposed_target_count"] == 1
