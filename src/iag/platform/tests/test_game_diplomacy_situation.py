from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest
from iag.platform import game_diplomacy as gd
from iag.stellaris.execution.product_actions import WINDOWS_462

from iag.platform.game_diplomacy import CLAIM_ACTIONS, LOG_ACTIONS, WAR_ACTIONS, SPY_ACTIONS, SUBJECT_ACTIONS, response_status
from iag.platform.tests.test_game_diplomacy_selectors import STATE, make_workspace


def workspace(monkeypatch):
    state = STATE.replace("type=default", "type=default\nevents={ event_chain={ event_chain=trail track=yes } }", 1)
    state = state.replace("type=default", "type=default\nterra_incognita={ systems={ 3 } }", 1)
    game, service, _ = make_workspace(monkeypatch, state + """
first_contacts={
 contacts={
  0={ owner=0 status=in_progress pinned=yes }
  1={ owner=1 status=in_progress }
  2={ owner=0 status=finished }
 }
}
galactic_object={
 0={ claims={ { owner=0 claims=3 } } }
 1={ claims={ { owner=1 claims=6 } } }
 2={ claims={ { owner=0 claims=5 } } }
 3={ name="Unobserved" }
}
""")
    service.desktop_execution.return_value["actions"] = [
        dict(action_type=a, supported=True, granted=True, capability={"qualification": "development_build"})
        for a in (*LOG_ACTIONS, *CLAIM_ACTIONS)]
    service.observations.visible.return_value["domains"] = {"military": {"systems": [
        {"system_id": 0, "display_name": "Sol"}, {"system_id": 1, "display_name": "Sirius"}]}}
    return game, service


def test_log_directions_are_scoped_to_live_player_entries(monkeypatch):
    game, service = workspace(monkeypatch)
    rows = {op["id"]: op for op in game.view()["actions"] if op["action_type"] in LOG_ACTIONS}
    assert set(rows) == {"track_first_contact/on", "pin_first_contact/off", "track_event_chain/off", "pin_event_chain/on"}
    for key, row in rows.items():
        assert row["target"]["enabled"] is key.endswith("/on")
        assert [o["value"] for o in row["inputs"][0]["options"]] == ([0] if "contact" in key else ["trail"])
        assert row["candidate_source"]["snapshot_id"] == service.observations.snapshot.identity.sha256


def test_claim_choices_exclude_hidden_systems_and_foreign_claims(monkeypatch):
    game, service = workspace(monkeypatch)
    service.autonomous_domain_allowed = lambda country, action: (True, None)
    rows = {op["id"]: op for op in game.view()["actions"] if op["action_type"] in CLAIM_ACTIONS}
    choices = rows["add_system_claim"]["inputs"][0]["options"]
    assert [(o["value"], o["level"]) for o in choices] == [(0, 3), (1, 0), (3, 0)]
    assert choices[-1]["label"] is None
    assert rows["remove_system_claim"]["inputs"][0]["options"] == [{"value": 0, "label": "Sol", "level": 3}]
    for system, count in [(0, 0), (2, 1), (0, True), (0, -1)]:
        with pytest.raises(ValueError, match="quantity|candidates"):
            game.quote({"session_id": service.session_id, "country_id": 0, "operation_id": "add_system_claim",
                        "target": {"system_id": system, "claim_count": count}})
    service.submit.assert_not_called()


def test_current_stances_are_not_presented_as_other_choices(monkeypatch):
    game, service = workspace(monkeypatch)
    service._windows_native_session = dict(country_id=0, build_id=WINDOWS_462)
    service._require_own_runtime = Mock()
    service.executor = Mock()
    vote = S(resolution_id=0, resolution_type_key="law", proposer_country_id=1, country_stance="oppose")
    fed = S(is_federation_vote=True, pending_action_id=0, proposer_country_id=1, action_tag="invite", vote_state="yes")
    route = Mock()
    route.enumerate.side_effect = [S(actions=[], truncated=False), S(votes=[fed], truncated=False),
                                   S(voting_resolution=vote, proposed_resolutions=[vote], truncated=False)]
    monkeypatch.setattr(gd, "PendingRoute", lambda *args, **kwargs: route)
    ops, _ = gd.GameDiplomacy._pending(game, 0, None, {})
    assert {op.id for op in ops if not op.available} == {
        "community-vote/0/oppose", "community-queue/0/oppose", "federation-vote/0/support"}
    assert all((op.reason_code == "current_stance") == (not op.available) for op in ops)
    service.submit.assert_not_called()


def test_roster_names_are_projected_labels_not_save_trees():
    assert gd._roster_names({"domains": {"military": {"leader_roster": {"leaders": [
        {"leader_id": 0, "name": "Ana"}, {"leader_id": 8, "name": None}]}}}}) == {0: "Ana"}


def test_paired_desktop_targets_keep_zero_ids_and_opponent_scope(monkeypatch):
    game, service, _ = make_workspace(monkeypatch, STATE + """
war={
 0={ attackers={ { country=1 } } defenders={ { country=0 } } }
 4={ attackers={ { country=1 } } defenders={ { country=2 } } }
}
spy_networks={
 0={ owner=0 target=1 leader=9 }
 1={ owner=1 target=2 leader=7 }
}
""")
    service.desktop_execution.return_value["actions"] = [
        dict(action_type=a, supported=True, granted=False, capability={"qualification": "development_build"})
        for a in (*WAR_ACTIONS, *SPY_ACTIONS, *SUBJECT_ACTIONS)]
    service.diplomacy_war_goals = lambda: ("wg_humiliation",)
    service.observations.visible.return_value["domains"] = {"diplomacy": {"active_war_ids": [0, 4]}}
    rows = {op["id"]: op for op in game.view()["actions"] if op["action_type"] in (*WAR_ACTIONS, *SPY_ACTIONS, *SUBJECT_ACTIONS)}
    assert rows["declare_war"]["inputs"][1]["options"][0]["value"] == "wg_humiliation"
    assert rows["set_defender_war_goal/war/0"]["target"] == {"war_id": 0}
    assert rows["offer_status_quo_peace/war/0/country/1"]["target"] == {"war_id": 0, "target_country_id": 1}
    assert rows["gather_spy_network_information/network/0"]["target"]["spy_network_id"] == 0
    assert rows["propose_subject_agreement/demand_subjugation/country/1"]["target"]["target_country_id"] == 1
    assert all("/war/4" not in key and "/network/1" not in key for key in rows)
    assert all(row["authorization"] == "off" for row in rows.values())
    service.submit.assert_not_called()


@pytest.mark.parametrize("stage", ["subject_proposal_observed", "peace_proposal_observed", "release_request_observed"])
def test_pending_proposals_are_not_active_relationships(stage):
    assert response_status({"verified": True, "effect_stage": stage}) == "sent"
