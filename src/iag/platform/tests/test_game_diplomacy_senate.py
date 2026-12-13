import pytest

from iag.platform.game_diplomacy import NEGOTIATE, SENATE_ACTIONS, response_status
from iag.platform.tests.test_game_diplomacy_selectors import STATE, make_workspace
from iag.stellaris.execution import player_espionage, senate_actions, subject_terms


def workspace(monkeypatch, *, auto="", owner=0):
    state = STATE.replace("country=2 contact=yes", "country=2 num_favors=2 contact=yes").replace(
        "members={ 0 2 }", "members={ 0 2 }\nvoting=14\nproposed={ 14 15 }")
    state += """
resolution=
{
14=
{
 type="resolution_floor"
 country=2
}
15=
{
 type="resolution_queue"
 country=2
}
}
agreements=
{
agreements=
{
0=
{
 owner=0
 target=1
 active_status=active
 term_data={discrete_terms={ {key=subject_diplomacy value=subject_can_do_diplomacy} }}
 }
 }
}
spy_networks=
{
267=
{
 owner=OWNER
 target=1
 leader=9
}
}
espionage_operations=
{
operations=
{
18=
{
   spy_network=267
   type=operation_gather_information
   SWITCH
   target={ type=country id=1 }
  }
 }
}
""".replace("OWNER", str(owner)).replace("SWITCH", auto)
    game, service, _ = make_workspace(monkeypatch, state)
    service.desktop_execution.return_value["actions"] = [
        {"action_type": action, "supported": True, "granted": True,
         "capability": {"qualification": "development_build"}}
        for action in (*SENATE_ACTIONS, NEGOTIATE, player_espionage.AUTO)]
    service.autonomous_domain_allowed = lambda *_: (True, None)
    return game, service, {v["id"]: v for v in game.view()["actions"]}


def test_queue_floor_and_favors_are_disjoint(monkeypatch):
    game, service, ops = workspace(monkeypatch)
    for action in senate_actions.OPERATIONS:
        assert ops[f"{action}/resolution/15"]["target"] == {"resolution_id": 15}
        assert f"{action}/resolution/14" not in ops
    borrow = ops[f"{senate_actions.BORROW}/resolution/14/country/2"]
    assert [opt["value"] for opt in borrow["inputs"][0]["options"]] == [1, 2]
    with pytest.raises(ValueError, match="outside"):
        game.quote({"session_id": service.session_id, "country_id": 0, "operation_id": borrow["id"],
                    "target": {**borrow["target"], "favors": 3}})
    service.submit.assert_not_called()


def test_current_term_is_excluded_and_proposal_is_not_enactment(monkeypatch):
    _, _, ops = workspace(monkeypatch)
    row = ops[f"{NEGOTIATE}/agreement/0"]
    assert row["candidate_context"]["current_term"] == subject_terms.VALUES[0]
    assert row["target"] == {"agreement_id": 0, "target_country_id": 1}
    assert [o["value"] for o in row["inputs"][0]["options"]] == list(subject_terms.VALUES[1:])
    assert response_status({"verified": True, "effect_stage": "subject_terms_proposed"}) == "sent"
    assert response_status({"verified": True, "effect_stage": "subject_terms_active"}) == "confirmed"


@pytest.mark.parametrize(("saved", "enabled"), [("", False), ("auto_accept=no", True)])
def test_only_inverse_setting_on_owned_operation(monkeypatch, saved, enabled):
    _, _, ops = workspace(monkeypatch, auto=saved)
    rows = [o for o in ops.values() if o["action_type"] == player_espionage.AUTO]
    assert [o["target"] for o in rows] == [{"spy_network_id": 267, "operation_id": 18, "enabled": enabled}]
    _, _, other = workspace(monkeypatch, owner=2)
    assert all(o["action_type"] != player_espionage.AUTO for o in other.values())
