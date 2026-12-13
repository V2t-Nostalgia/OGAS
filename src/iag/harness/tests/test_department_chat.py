"""Every department answers factual chat without an executable empty plan."""

import json

import pytest

from iag.harness.contracts import AgentRole
from iag.harness.department_chat import DepartmentChatEvidence
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation


def sample():
    obs = observation(country_id="0", game_date="2201.01.01")
    obs.state.update(source="save", player_language="zh-CN")
    return obs


@pytest.mark.parametrize("role", ["economy", "military", "diplomacy"])
@pytest.mark.parametrize("source", ["save", "runtime_decision_observation"])
def test_factual_question_reaches_same_department_and_answers_date_and_empire(
    tmp_path, role, source
):
    obs = sample()
    obs.state["source"] = source
    meta = {"name": "地球联合国"}
    proof = DepartmentChatEvidence(obs, None, "现在的观测日期和帝国名是什么？", meta)
    ref = next(
        ref for ref, row in proof.packet().items() if row["data"].get("empire_name")
    )
    sentence = {
        "text": "存档观测日期为2201.01.01，帝国为地球联合国。",
        "kind": "fact",
        "evidence_refs": [ref],
    }
    requests, submissions = [], []

    def completion(_endpoint, messages, *, tools, **_):
        requests.append(messages)
        assert "prepare_plan_task" not in {
            row["function"]["name"] for row in tools or []
        }
        return {
            "tool_calls": [
                {
                    "id": "answer",
                    "function": {
                        "name": "finalize_plan",
                        "arguments": json.dumps(
                            {
                                "reply_kind": "query",
                                "tasks": [],
                                "answer_sentences": [sentence],
                                **(
                                    {"evidence_basis": []}
                                    if role == "diplomacy"
                                    else {}
                                ),
                            }
                        ),
                    },
                }
            ]
        }

    harness = AgentHarness(
        tmp_path / "chat.sqlite",
        full_config(),
        completion_fn=completion,
        submit_callback=lambda request: submissions.append(request),
    )
    harness.register_empire("s", "0", metadata=meta)
    result = harness.tick(
        "s",
        "0",
        obs,
        run_models=True,
        event={
            "event_id": "fact",
            "event_chain_id": "fact",
            "kind": "player_message",
            "payload": {"role": role, "message": "现在的观测日期和帝国名是什么？"},
        },
    )
    assert not result.errors
    (reply,) = result.role_responses
    assert reply["reply_kind"] == "query" and reply["message"].startswith(
        sentence["text"]
    )
    assert "未创建计划或提交游戏命令" in reply["message"]
    assert (
        reply["player_text_audit"]["facts"][ref]["data"]["empire_name"] == meta["name"]
    )
    assert not result.planned_roles and not submissions
    assert not harness.inspect_empire("s", "0")["plans"]
    assert any("Department answer evidence" in str(request) for request in requests)


def test_factual_answer_cannot_borrow_date_or_empire_from_player_question():
    proof = DepartmentChatEvidence(
        sample(), None, "是9999年陌生帝国吗？", {"name": "地球联合国"}
    )
    ref = next(
        ref for ref, row in proof.packet().items() if row["data"].get("empire_name")
    )
    with pytest.raises(ValueError, match="quantity_outside_citations"):
        proof.render_answer(
            [{"text": "观测日期9999.01.01。", "kind": "fact", "evidence_refs": [ref]}]
        )
    assert "2201.01.01" in proof.identity_answer()
    assert "地球联合国" in proof.identity_answer()


def test_empty_decision_does_not_invent_reserve_strategy():
    from iag.harness.player_explanation import PlayerExplanation

    for role in (AgentRole.ECONOMY, AgentRole.MILITARY):
        assert PlayerExplanation(role, sample()).intent_choices(None) == []


def test_an_unsupported_aside_does_not_erase_the_supported_factual_answer():
    proof = DepartmentChatEvidence(sample(), None, "日期？", {"name": "地球联合国"})
    ref = next(
        ref for ref, row in proof.packet().items() if row["data"].get("empire_name")
    )
    answer, audit = proof.checked_answer(
        [
            {"text": "观测日期2201.01.01。", "kind": "fact", "evidence_refs": [ref]},
            {"text": "已经建造99艘舰船。", "kind": "fact", "evidence_refs": [ref]},
        ]
    )
    assert answer == "观测日期2201.01.01。"
    assert [row["status"] for row in audit] == ["shown", "suppressed"]
    assert audit[1]["check"]["code"] == "quantity_outside_citations"
