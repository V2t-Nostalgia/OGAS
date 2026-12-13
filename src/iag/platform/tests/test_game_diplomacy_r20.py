from contextlib import closing
from pathlib import Path
from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.platform.game_diplomacy import ASSOCIATION, MEMBERSHIP_ACTIONS, RELATIONSHIP
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.store import PlatformStore
from iag.platform.tests.test_game_diplomacy_selectors import STATE, make_workspace
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS


ACTIONS = (*MEMBERSHIP_ACTIONS, ASSOCIATION, RELATIONSHIP)
OUTSIDER = STATE.replace(
    "relation={ country=1 contact=yes communications=yes }",
    "relation={ country=1 contact=yes communications=yes is_rival=yes }",
).replace(
    "1=\n{\ntype=default\n}", "1=\n{\ntype=default\nrelations_manager={ relation={ country=0 contact=yes communications=yes } }\n}",
).replace(
    "2=\n{\ntype=default\n}", "2=\n{\ntype=default\nrelations_manager={ relation={ country=0 contact=yes communications=yes } }\n}",
).replace(
    "leader=2\nmembers={ 2 5 }", 'name="League Eight"\nleader=2\nmembers={ 2 5 }\nassociates={ 0 }',
).replace(
    "9=\n{\nleader=3", '11={ name="League Eleven" leader=1 members={ 1 } }\n9=\n{\nleader=3',
)
INSIDER = OUTSIDER.replace("members={ 2 5 }\nassociates={ 0 }", "members={ 0 2 }\nassociates={ 1 }")


def r20_workspace(monkeypatch, state=OUTSIDER, *, supported=True, granted=True, advertised=True):
    game, service, _ = make_workspace(monkeypatch, state)
    execution = service.desktop_execution.return_value
    execution["actions"] = [
        {"action_type": action, "supported": supported, "granted": granted,
         "capability": {"qualification": "development_build"}}
        for action in ACTIONS
    ] if advertised else []
    return game, service


def actions(game):
    return {row["id"]: row for row in game.view()["actions"] if row["action_type"] in ACTIONS}


def test_new_actions_require_advertised_support_and_actual_grants(monkeypatch):
    game, service = r20_workspace(monkeypatch, advertised=False)
    assert actions(game) == {}
    for supported, granted, expected in [(False, True, "unavailable"), (True, False, "off"), (True, True, "granted")]:
        for action in ACTIONS:
            service.desktop_execution.return_value["actions"].append(
                {"action_type": action, "supported": supported, "granted": granted,
                 "capability": {"qualification": "development_build"}})
        assert {row["authorization"] for row in actions(game).values()} == {expected}
        service.desktop_execution.return_value["actions"].clear()
    service.submit.assert_not_called()


def test_community_membership_and_rivalry_candidates_are_actor_scoped(monkeypatch):
    game, service = r20_workspace(monkeypatch)
    rows = actions(game)
    assert not rows[MEMBERSHIP_ACTIONS[0]]["candidate_available"]
    assert rows[MEMBERSHIP_ACTIONS[0]]["reason_code"] == "already_community_member"
    assert rows[MEMBERSHIP_ACTIONS[1]]["candidate_available"]
    assert rows[MEMBERSHIP_ACTIONS[1]]["target"] == {}
    assert rows[MEMBERSHIP_ACTIONS[1]]["inputs"] == ()
    assert rows[MEMBERSHIP_ACTIONS[1]]["candidate_context"] == {"community_member": True}
    declare = rows[f"{RELATIONSHIP}/declare_rivalry"]
    end = rows[f"{RELATIONSHIP}/end_rivalry"]
    insult = rows[f"{RELATIONSHIP}/insult"]
    assert [row["value"] for row in declare["inputs"][0]["options"]] == [1, 2, 5]
    assert declare["inputs"][0]["options"][0] == {
        "value": 1, "label": "Open Contact", "current_rival": True,
        "disabled": True, "reason_code": "rivalry_already_active"}
    assert not end["inputs"][0]["options"][0].get("disabled")
    assert end["inputs"][0]["options"][1]["reason_code"] == "rivalry_not_active"
    assert [row["value"] for row in insult["inputs"][0]["options"] if not row.get("disabled")] == [1, 2]
    assert all(row["candidate_source"] == {
        "session_id": service.session_id, "snapshot_id": service.observations.snapshot.identity.sha256,
    } for row in rows.values())
    for row in rows.values():
        for field in row["inputs"]:
            for option in field["options"]:
                if not option.get("disabled"):
                    builtin_action_registry().get(row["action_type"]).validate_target(
                        row["target"] | {field["name"]: option["value"]})


@pytest.mark.parametrize(("state", "join", "leave"), [
    (OUTSIDER.replace("members={ 0 2 }", "members={ 2 }"), True, False),
    (OUTSIDER, False, True),
    (OUTSIDER.replace("galactic_community=\n{\nmembers={ 0 2 }\n}", ""), False, False),
], ids=["nonmember", "member", "no-community"])
def test_membership_directions_follow_saved_membership(monkeypatch, state, join, leave):
    game, _ = r20_workspace(monkeypatch, state)
    rows = actions(game)
    assert rows[MEMBERSHIP_ACTIONS[0]]["candidate_available"] is join
    assert rows[MEMBERSHIP_ACTIONS[1]]["candidate_available"] is leave


def test_association_pairs_follow_federation_members_and_associates(monkeypatch):
    game, _ = r20_workspace(monkeypatch)
    rows = actions(game)
    request = rows[f"{ASSOCIATION}/request_association/8"]
    end = rows[f"{ASSOCIATION}/end_association/8"]
    assert request["target"] == {"operation": "request_association", "federation_id": 8}
    assert not request["candidate_available"]
    assert end["candidate_available"]
    assert [row["value"] for row in end["inputs"][0]["options"]] == [2, 5]
    assert end["candidate_context"] == {"federation_id": 8, "federation_name": "League Eight"}
    assert rows[f"{ASSOCIATION}/request_association/11"]["candidate_available"]
    assert f"{ASSOCIATION}/request_association/9" not in rows
    assert f"{ASSOCIATION}/request_association/10" not in rows
    assert not any("/offer_association/8" in key for key in rows)
    game, _ = r20_workspace(monkeypatch, INSIDER)
    rows = actions(game)
    offer = rows[f"{ASSOCIATION}/offer_association/8"]
    revoke = rows[f"{ASSOCIATION}/revoke_association/8"]
    assert [row["value"] for row in offer["inputs"][0]["options"] if not row.get("disabled")] == [5]
    assert [row["value"] for row in revoke["inputs"][0]["options"] if not row.get("disabled")] == [1]
    assert not any("/end_association/8" in key for key in rows)


CASES = [
    (MEMBERSHIP_ACTIONS[0], OUTSIDER.replace("members={ 0 2 }", "members={ 2 }"), {}),
    (MEMBERSHIP_ACTIONS[1], OUTSIDER, {}),
    (f"{RELATIONSHIP}/insult", OUTSIDER, {"operation": "insult", "target_country_id": 1}),
    (f"{RELATIONSHIP}/declare_rivalry", OUTSIDER, {"operation": "declare_rivalry", "target_country_id": 2}),
    (f"{RELATIONSHIP}/end_rivalry", OUTSIDER, {"operation": "end_rivalry", "target_country_id": 1}),
    (f"{ASSOCIATION}/request_association/11", OUTSIDER,
     {"operation": "request_association", "target_country_id": 1, "federation_id": 11}),
    (f"{ASSOCIATION}/end_association/8", OUTSIDER,
     {"operation": "end_association", "target_country_id": 2, "federation_id": 8}),
    (f"{ASSOCIATION}/offer_association/8", INSIDER,
     {"operation": "offer_association", "target_country_id": 5, "federation_id": 8}),
    (f"{ASSOCIATION}/revoke_association/8", INSIDER,
     {"operation": "revoke_association", "target_country_id": 1, "federation_id": 8}),
]


@pytest.mark.parametrize(("operation_id", "state", "target"), CASES, ids=[case[0] for case in CASES])
def test_nine_directions_reuse_exact_quotes_broker_admission_and_idempotent_receipts(
        monkeypatch, operation_id, state, target):
    game, service = r20_workspace(monkeypatch, state)
    row = actions(game)[operation_id]
    builtin_action_registry().get(row["action_type"]).validate_target(target)
    service.require_scope = Mock()
    service.autonomous_domain_allowed = Mock(return_value=(True, None))
    adapter = Mock()
    service.native_ports = S(adapters={"etc": adapter})
    service.desktop_receipt_evidence = Mock(return_value={})
    service.submit.return_value = {"accepted": True, "run_id": "r20-run"}
    service.observations.game_date = "2260.01.02"
    query = Mock(return_value={"instances": [{"instance_id": "r20-offer", "parameters": target}], "rejected": []})
    monkeypatch.setattr("iag.platform.game_diplomacy.query_native_actions", query)
    store = PlatformStore(Path(":memory:"))
    with closing(store.db):
        service.store = store
        scope = {"session_id": service.session_id, "country_id": 0, "operation_id": operation_id}
        game.quote({**scope, "target": target})
        assert query.call_args.kwargs == {
            "action_type": row["action_type"], "target": target, "limit": 1, "allow_pause": False}
        adapter.service.assert_called_once_with(service.session_id, 0)
        submit = {**scope, "instance_id": "r20-offer", "request_id": "r20"}
        service.autonomous_domain_allowed.return_value = (False, "grant revoked")
        with pytest.raises(SessionWriteDenied, match="grant revoked"):
            game.submit(submit)
        service.submit.assert_not_called()
        service.autonomous_domain_allowed.return_value = (True, None)
        assert game.submit(submit)["receipt"]["status"] == "pending"
        assert game.submit(submit)["receipt"]["status"] == "pending"
        service.submit.assert_called_once()
        request = service.submit.call_args.args[0]
        assert (request.action_type, request.application_id, request.role) == (row["action_type"], "etc", "diplomacy")
        assert PRODUCT_ACTIONS[row["action_type"]].application == request.application_id
        assert request.arguments == {"instance_id": "r20-offer"}
        assert store.execution("desktop-diplo-r20")["payload"]["target"] == target
        stage = ("association_proposal_observed" if row["action_type"] == ASSOCIATION else
                 "community_membership_changed" if row["action_type"] in MEMBERSHIP_ACTIONS else
                 "insult_observed" if target["operation"] == "insult" else "rivalry_changed")
        service.desktop_receipt_evidence.return_value = {
            "r20-run": {"evidence": {"save_evidence": {
                "verified": True, "effect_stage": stage, "save_date": "2260.01.02"}}}}
        receipt = game.view()["receipts"][0]
        assert receipt["status"] == ("sent" if stage == "association_proposal_observed" else "confirmed")
        assert receipt["target"] == target
        if "target_country_id" in target:
            assert receipt["target_name"]
        if row["action_type"] == ASSOCIATION:
            assert receipt["candidate_context"]["federation_id"] == target["federation_id"]
            service.desktop_receipt_evidence.return_value["r20-run"]["evidence"]["save_evidence"]["effect_stage"] = "association_changed"
            assert game.view()["receipts"][0]["status"] == "confirmed"


@pytest.mark.parametrize("target", [
    {"operation": "end_rivalry", "target_country_id": 2},
    {"operation": "end_rivalry", "target_country_id": 3},
    {"operation": "end_rivalry", "target_country_id": 0},
])
def test_quote_rejects_disabled_unseen_or_own_targets_before_native_query(monkeypatch, target):
    game, service = r20_workspace(monkeypatch)
    service.autonomous_domain_allowed = Mock(return_value=(True, None))
    query = Mock()
    monkeypatch.setattr("iag.platform.game_diplomacy.query_native_actions", query)
    with pytest.raises(ValueError, match="current diplomatic candidates"):
        game.quote({"session_id": service.session_id, "country_id": 0,
                    "operation_id": f"{RELATIONSHIP}/end_rivalry", "target": target})
    query.assert_not_called()
