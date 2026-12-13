from types import SimpleNamespace as NS

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import war_diplomacy as war, managed_pending_product as pending
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
from iag.stellaris.state.state_index import WorldStateIndex


def state(*, active=True, goal="wg_humiliation", defender="", offer="", ended="", end_flag=False):
    record = f"""
7=
{{
attackers={{ {{ country=0 }} }}
defenders={{ {{ country=1 }} }}
attacker_war_goal={{ type={goal} }}
defender_war_goal={{ {f"type={defender}" if defender else ""} }}
{f'end_date="{ended}"' if ended else ''}
{"end=yes" if end_flag else ""}
}}
""" if active else ""
    return WorldStateIndex(f"""
country={{
0=
{{
relations_manager={{
relation={{
country=1
}}
}}
}}
1=
{{
relations_manager={{
relation={{
country=0
}}
}}
incoming_actions={{
{offer}
}}
}}
2={{type=default}}
}}
war={{ {record} }}
""")


def receipt(action, target, owner, before, after):
    basis = war.effect_basis(action, target, owner, NS(snapshot=NS(index=before)))
    save = {"gamestate": after.text, "name": "test", "sha256": "synthetic", "date": "2200.01.01"}
    return war.read_effect(action, target, owner, save,
                           {"game_date": "2200.01.01", "department_effect_basis": basis})


@pytest.mark.parametrize(("action", "target", "actor", "selector"), [
    ("declare_war", {"target_country_id": 1, "war_goal_type_key": "wg_humiliation"}, 0, "war_declare.1.wg_humiliation"),
    ("set_defender_war_goal", {"war_id": 7, "war_goal_type_key": "wg_humiliation"}, 1, "defender_goal.7.wg_humiliation"),
    ("offer_status_quo_peace", {"war_id": 7, "target_country_id": 1}, 0, "peace_status_quo.1.7"),
    ("offer_surrender", {"war_id": 7, "target_country_id": 1}, 0, "peace_surrender.1.7"),
    ("offer_force_demands", {"war_id": 7, "target_country_id": 1}, 0, "peace_force_demands.1.7"),
])
def test_binding_and_pending_authority(action, target, actor, selector):
    entry = PRODUCT_ACTIONS[action]
    exact = entry.spec.validate_target(target).model_dump(mode="json")
    assert war.bindings(action, exact, actor, state())[0].text_value == selector
    assert not entry.default_enabled and not entry.presets
    assert entry.builds == (WINDOWS_462,)
    assert entry.desktop_qualification_for(WINDOWS_462) == "qualification_pending"
    with pytest.raises(ValueError):
        war.bindings(action, exact, 9, state())
    with pytest.raises(ValidationError):
        entry.spec.validate_target({**target, "actor_country_id": 1})


def test_defender_goal_does_not_accept_attacker_or_unrelated_war():
    target = {"war_id": 7, "war_goal_type_key": "wg_humiliation"}
    for actor in (0, 2):
        with pytest.raises(ValueError):
            war.bindings(war.DEFENDER, target, actor, state())
    assert receipt(war.DEFENDER, target, 1, state(), state(defender="wg_humiliation"))["verified"]
    assert receipt(war.DEFENDER, target, 1, state(), state(defender="wg_conquest"))["verified"] is None


def test_declaration_requires_new_war_with_selected_parties_and_goal():
    target = {"target_country_id": 1, "war_goal_type_key": "wg_humiliation"}
    assert receipt(war.DECLARE, target, 0, state(active=False), state())["verified"]
    assert receipt(war.DECLARE, target, 0, state(), state())["verified"] is None
    assert receipt(war.DECLARE, target, 0, state(active=False), state(goal="wg_conquest"))["verified"] is None
    assert receipt(war.DECLARE, target, 1, state(active=False), state())["verified"] is None


def offer_text(status="status_quo", war_id=7, identity=81):
    return f"""{{ action_offer_peace={{
id={identity} actor=0 recipient=1
peace_offer={{actor=0 recipient=1 war={war_id} status={status}}}
}} }}"""


@pytest.mark.parametrize("action", list(war.PEACE))
def test_peace_proposal_checks_exact_kind_war_and_parties(action):
    target = {"war_id": 7, "target_country_id": 1}
    matched = receipt(action, target, 0, state(), state(offer=offer_text(war.PEACE[action])))
    assert matched["verified"] and matched["effect_stage"] == "peace_proposal_observed"
    assert receipt(action, target, 0, state(), state(offer=offer_text(war.PEACE[action], war_id=8)))["verified"] is None
    with pytest.raises(ValueError):
        war.bindings(action, {**target, "target_country_id": 2}, 0, state())
    with pytest.raises(ValueError):
        war.bindings(action, target, 0, state(ended="2200.01.01"))
    assert receipt(action, target, 0, state(), state(ended="2200.01.01"))["effect_stage"] == "peace_concluded"


def test_accepting_peace_uses_existing_response_route_and_saved_war_end():
    target = {"pending_action_id": 81, "accept": True}
    before = state(offer=offer_text())
    basis = pending.effect_basis("respond_to_diplomatic_action", target, 1, NS(snapshot=NS(index=before)))
    posted = {"game_date": "2200.01.01", "department_effect_basis": basis}
    for after, verified in ((state(), None), (state(ended="2200.01.01"), True),
                            (state(end_flag=True), True), (state(active=False), True)):
        save = {"gamestate": after.text, "name": "test", "sha256": "synthetic", "date": "2200.01.01"}
        result = pending.read_effect("respond_to_diplomatic_action", target, 1, save, posted)
        assert result["verified"] is verified
