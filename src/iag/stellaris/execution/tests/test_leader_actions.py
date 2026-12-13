"""Leader identity joins, current-target bindings and saved receipt attribution."""
from types import SimpleNamespace as S

import pytest

from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state import leader_actions as facts
from iag.stellaris.execution.leader_actions import LEADER_ACTIONS
from iag.stellaris.execution.windows_department import bindings_for, scope_for
from iag.stellaris.execution.department_save_effects import department_transition


def index(*, hired=False, occupant=None, assigned=False):
    owned = "10 11 12" + (" 20" if hired else "")
    leader = f'country=0 class="scientist" recruitment_date={"2200.01.01" if hired else "0.01.01"}'
    if assigned:
        leader += '\n location={ type="ship" assignment="none" id=99 position=0 }'
    return WorldStateIndex(f"""
country={{
 0=\n {{
  ruler=12
  owned_leaders={{ {owned} }}
  fleets_manager={{\n   owned_fleets={{ {{ fleet=7 }} }}\n  }}
 }}
}}
leaders={{
 10={{ country=0 class="official" recruitment_date=2200.01.01 }}
 11={{ country=0 class="commander" recruitment_date=2200.01.01 }}
 12={{ country=0 class="official" recruitment_date=2200.01.01 }}
 20=\n {{\n {leader}\n }}
 21={{ country=3 class="scientist" recruitment_date=0.01.01 }}
}}
fleet={{
 7={{ ships={{ 99 100 }} ship_class=shipclass_science_ship }}
}}
ships={{
 99={{ fleet=7 {"leader="+str(occupant) if occupant is not None else ""} }}
 100={{ fleet=7 }}
}}
planets={{
 3={{ owner=0 colony=55 }}
}}
colony={{
 55={{ carrier={{ type=planet reference=3 }} }}
}}
council_positions={{
 council_positions={{
 8={{ country=0 type="councilor_state" }}
 9={{ country=3 type="councilor_research" }}
 }}
}}
""")


def test_pool_and_posts_are_country_scoped_and_ruler_is_not_dismissible():
    ix = index()
    assert [t for t,_ in facts.candidates(ix, 0, "hire_scientist")] == [{"leader_id": 20}]
    assert [t for t,_ in facts.candidates(ix, 0, "dismiss_civilian_leader")] == [{"leader_id": 10}]
    assert facts.council_positions(ix, 0).keys() == {8}
    assert [t for t,_ in facts.candidates(ix, 0, "assign_governor")] == [
        {"leader_id": 10, "planet_id": 3}, {"leader_id": 11, "planet_id": 3}]
    replacement = list(facts.candidates(index(hired=True, occupant=10), 0, "assign_scientist"))
    assert [target for target, _ in replacement] == [{"leader_id": 20, "fleet_id": 7}]
    assert replacement[0][1]["replaces_leader_id"] == 10
    assert replacement[0][1]["post_empty"] is False


def test_vacancy_observation_does_not_require_a_hired_scientist():
    observed = facts.posts(index(), 0, "economy")
    assert observed["science_ships"] == [{"fleet_id": 7, "leader_id": None, "vacant": True}]
    assert observed["colonies"] == [{"planet_id": 3, "leader_id": None, "vacant": True}]
    assert len(observed["council_positions"]) == 1
    assert facts.posts(index(), 0, "military")["military_fleets"] == []


def test_semantic_fleet_and_planet_ids_are_resolved_not_written_as_target():
    catalog = S(leader_location={"planet": 1, "ship": 2, "council_position": 9,
        "location_assignment": 10, "location_position": 0, "reset_cooldown": 1})
    ix = index(hired=True)
    for action,target,kind,native in [
        ("assign_scientist", {"leader_id":20,"fleet_id":7},2,99),
        ("assign_governor", {"leader_id":10,"planet_id":3},1,55),
        ("assign_council_leader", {"leader_id":10,"council_position_id":8},9,8),
    ]:
        b = {b.field:b for b in bindings_for(action,target,0,ix,catalog)}
        assert b["location_type"].value == kind
        assert b["location_target"].value == native
        assert b["location_target"].storage_kind == "u32"
        assert b["location_assignment"].value == 10
        assert b["leader"].reference_type == "CLeader"
        assert b["reset_cooldown"].value == 1
    replacement = bindings_for("assign_scientist", {"leader_id":20,"fleet_id":7},0,index(hired=True,occupant=10),catalog)
    assert {item.field: item.value for item in replacement}["location_target"] == 99
    assert all(item.field != "fire_leader" for item in replacement)
    assert len({scope_for(a) for a in LEADER_ACTIONS}) == len(LEADER_ACTIONS)


def test_saved_assignment_requires_both_post_and_leader_location():
    target={"leader_id":20,"fleet_id":7}
    old=facts.measure("assign_scientist",target,0,index(hired=True))
    new=facts.measure("assign_scientist",target,0,index(hired=True,occupant=20,assigned=True))
    assert facts.transition("assign_scientist",target,old,old) is None
    partial={**new,"location":None}
    assert facts.transition("assign_scientist",target,old,partial) is None
    assert facts.transition("assign_scientist",target,old,new) is True
    occupied = facts.measure("assign_scientist",target,0,index(hired=True,occupant=10))
    assert facts.transition("assign_scientist",target,occupied,new) is True
    assert facts.transition("assign_scientist",target,new,new) is None
    wrong={**new,"destination":{**new["destination"],"occupant":10}}
    assert facts.transition("assign_scientist",target,old,wrong) is None


def test_hire_dismiss_require_membership_delta_not_only_existence():
    target={"leader_id":20}
    before=facts.measure("hire_scientist",target,0,index())
    after=facts.measure("hire_scientist",target,0,index(hired=True))
    assert facts.transition("hire_scientist",target,before,after) is True
    assert facts.transition("hire_scientist",target,after,after) is None
    assert facts.transition("dismiss_civilian_leader",target,after,before) is True
    assert facts.measure("hire_scientist",{"leader_id":21},0,index()) is None
