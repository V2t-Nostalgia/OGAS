from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.stellaris.execution.event_save_effects import declared_faction_modifiers,event_choice_transition


def state(human, selected):
    return {"saved_instances":[] if selected else [{"event_key":"advisor.1","country_id":0}],
        "selection_counts":[{"human":human,"option_index":0,"count":1}] if selected else [],
        "declared_followups":[],"declared_country_flags":{},"declared_country_modifiers":[],
        "declared_resource_stockpiles_raw":{},"declared_faction_modifiers":[]}


@pytest.mark.parametrize("managed,human",[(False,1),(True,-1)])
def test_hidden_effect_selection_only_proves_consumption_for_local_and_managed(managed,human):
    before,after=state(human,False),state(human,True)
    proof={"event_key":"advisor.1","human_id":human,"managed_empire":managed}
    target={"open_event_id":1,"option_index":0}
    assert event_choice_transition(target,before,after,proof) is None
    assert event_choice_transition(target,before,after,proof,require_visible_effect=False) is True


def test_empty_known_effects_confirm_the_declared_event_choice():
    before, after = state(1, False), state(1, True)
    proof = {"event_key": "advisor.1", "human_id": 1,
             "effect_disclosure": {"known_effects": [], "hidden_or_unparsed": [{"kind": "flag"}]}}
    target = {"open_event_id": 1, "option_index": 0}
    assert event_choice_transition(target, before, after, proof) is True

    proof["effect_disclosure"]["known_effects"] = [{"kind": "resource"}]
    assert event_choice_transition(target, before, after, proof) is None

    proof["effect_disclosure"]["known_effects"] = []
    after["saved_instances"] = before["saved_instances"]
    assert event_choice_transition(target, before, after, proof) is None


def test_actor_faction_modifier_presence_is_visible_but_duration_decay_is_not_a_new_effect():
    def index(days,owner=18):
        raw=f'country={owner} timed_modifier={{items={{{{modifier="faction_loan_taken" days={days}}}}}}}'
        return SimpleNamespace(optional_numeric_map=lambda name:{9:raw})
    assert declared_faction_modifiers(index(3600,19),18,["faction_loan_taken"])==[]
    rows=declared_faction_modifiers(index(3600),18,["faction_loan_taken"])
    assert rows==[{"faction_id":9,"modifier":"faction_loan_taken","days_raw":"3600"}]
    before,after=state(-1,False),state(-1,True);after["declared_faction_modifiers"]=rows
    proof={"event_key":"advisor.1","human_id":-1,"managed_empire":True,"faction_modifiers":["faction_loan_taken"]}
    target={"open_event_id":1,"option_index":0}
    assert event_choice_transition(target,before,after,proof) is True
    before["declared_faction_modifiers"]=deepcopy(rows)
    after["declared_faction_modifiers"][0]["days_raw"]="3599"
    assert event_choice_transition(target,before,after,proof) is None
