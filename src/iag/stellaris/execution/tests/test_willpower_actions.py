"""Synthetic candidate and effect boundary cases missing from the real archive."""
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentCandidates
from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS
from iag.stellaris.state.state_index import WorldStateIndex


def cost(key):
    return Node("resources", children=(Node("cost", children=(Node(key, value="1"),)),))


@pytest.fixture
def candidate():
    def rule(key, *nodes):
        return SimpleNamespace(relative_path="rules.txt"), Node(key, children=nodes)
    structure, module = "galactic_halls_0_xenophile", "galactic_hall_module_integration"
    families = {
        "ideologies": {key: rule(key, cost("unity")) for key in ("action_adopt_ideology", "action_abandon_ideology", "tenet_integration")},
        "megastructures": {structure: rule(structure, cost("alloys"), Node("initial_module_capacity", value="1"),
                                         Node("max_module_capacity", value="3"),
                                         Node("modules", children=(Node(None, value=module),)))},
        "megastructure_modules": {module: rule(module, cost("alloys"))},
        "starbase_modules": {"arkship_galactic_hall": rule("arkship_galactic_hall", cost("alloys"))},
    }
    active = {"ideology_id": 0, "type": "xenophile", "local_custodian": True, "last_month_followers_raw": 2}
    politics = {"galaxy_enabled": True, "active_ideology_status": "observed", "active_ideology": active,
                "local_ideologies": [active], "willpower_finances": {"crisis_path": None},
                "selectable_tenets": [{"tenet_id": 31, "type": "tenet_integration", "tier": 2}],
                "galactic_halls": [], "arkship_halls": [],
                "cultural_envoys": {"ships": [{"ship_id": 21, "fleet_id": 11}]}}
    visible = {"country_id": 0, "game_version": "4.6.0", "snapshot_id": "b"*64, "game_date": "2230.01.01",
               "domains": {
                   "economy": {"ideology": {"willpower": politics}, "country": {"stockpile": {"unity": 10, "alloys": 10}},
                               "planets": [{"planet_id": 96, "colony_id": 2147483711}]},
                   "research": {"known_technologies": ["tech_galactic_halls", "tech_cultural_envoys"]},
                   "military": {"systems": [{"system_id": 1, "fully_surveyed_by_owner": True, "owned_by_owner": True,
                                             "starbase_indices": [4], "planet_ids": [96]}],
                                "fleets": [{"fleet_id": i, "ship_class": kind, "player_controllable": True,
                                            "movement": {"state": "move_idle", "current_system_id": 1}}
                                           for i, kind in ((10, "shipclass_constructor"), (11, "shipclass_cultural_envoy"))]},
               }}
    index = WorldStateIndex("country={ 0={ ethos={ ethics={ ethic_xenophile } } } }")
    rules = SimpleNamespace(families=families, index=None)
    return SavedDepartmentCandidates(rules, SimpleNamespace(index=index), visible, Path("."), "4.6.0")


@pytest.mark.parametrize(("action", "expected"), [
    ("adopt_ideology", {"ideology_id": 0}),
    ("abandon_ideology", {"ideology_id": 0}),
    ("select_ideology_tenet", {"ideology_id": 0, "tenet_id": 31}),
    ("reroll_ideology_tenets", {"ideology_id": 0, "tier": 2}),
    ("build_galactic_hall", {"fleet_id": 10, "planet_id": 96, "structure_key": "galactic_halls_0_xenophile"}),
    ("build_galactic_hall_module", {"megastructure_id": 10, "module_key": "galactic_hall_module_integration"}),
    ("build_arkship_galactic_hall", {"starbase_id": 4, "slot_index": 0, "module_key": "arkship_galactic_hall"}),
    ("order_cultural_envoy_conversion", {"fleet_id": 11, "ship_id": 21, "planet_id": 96}),
])
def test_candidate_requires_exact_owned_or_detected_evidence(candidate, action, expected, monkeypatch):
    if action == "adopt_ideology":
        candidate.willpower.update(active_ideology_status="none", active_ideology=None)
    if action == "build_galactic_hall_module":
        candidate.willpower["galactic_halls"] = [{"megastructure_id": 10, "type": "galactic_halls_0_xenophile", "modules": []}]
    if action == "build_arkship_galactic_hall":
        monkeypatch.setattr("iag.rules.saved_department_actions.owned_arkship_halls",
                            lambda *_a, **_k: [{"starbase_id": 4, "module_slots": [{"slot_index": 0, "type": "none"}]}])
    query = candidate.query(action)
    assert query["authority"] == "saved_candidate_requires_current_native_validation"
    assert [row["parameters"] for row in query["candidates"]] == [expected]
    invalid = {**expected, "country_id": 9}
    assert candidate.query(action, target=invalid)["candidates"] == []
    if action == "build_galactic_hall_module":
        candidate.willpower["active_ideology"]["type"] = "xenophobe"
        scope = Node("owner", operator="?=", children=(Node(
            "ideology", operator="?=", children=(Node("is_xenophobe", value="no"),)),))
        module = expected["module_key"]
        source, definition = candidate.rules.families["megastructure_modules"][module]
        candidate.rules.families["megastructure_modules"][module] = (source, Node(
            definition.key, children=definition.children + (Node("potential", children=(scope,)),)))
        assert candidate.query(action)["candidates"] == []
        candidate.willpower["galactic_halls"][0]["modules"] = None
        assert candidate.query(action)["candidates"] == []
    if action in {"select_ideology_tenet", "reroll_ideology_tenets"}:
        candidate.willpower["selectable_tenets"] = None
        assert candidate.query(action)["candidates"] == []


def save(date, text):
    return {"name": "synthetic.sav", "sha256": "0"*64, "date": date, "gamestate": text}


def settled(action, target, before, after, owner=0):
    posted = {"game_date": "2230.01.01",
              "department_effect_basis": capture_department_effect_basis(action, target, owner, WorldStateIndex(before))}
    reader = EFFECT_READERS[action]
    assert reader(target, owner, save("2230.01.01", before), posted)["verified"] is None
    return reader(target, owner, save("2230.01.02", after), posted)["verified"]


def country(module):
    return "country={0={modules={standard_ideology_module={" + module + "}}}}"


def test_abandon_and_reroll_require_different_scoped_state():
    assert settled("abandon_ideology", {"ideology_id": 0}, country("adopted_ideology=0"), country("")) is True
    target = {"ideology_id": 0, "tier": 2}
    defs = "\ntenets={\n10={type=tenet_integration tier=2}\n11={type=tenet_stability tier=2}\n}"
    first = country("adopted_ideology=0") + defs + """
ideologies={ideologies={0={custodian=0 last_reroll_date="2210.01.01" pending_tenets={{tenets={10}}}}}}
"""
    second = first.replace("2210.01.01", "2230.01.02").replace("tenets={10}", "tenets={11}")
    assert settled("reroll_ideology_tenets", target, first, second) is True
    assert settled("reroll_ideology_tenets", target, first, second.replace("custodian=0", "custodian=1")) is None


def test_hall_module_delta_requires_original_hall_and_new_construction_date():
    target = {"megastructure_id": 10, "module_key": "galactic_hall_module_integration"}
    before = country("adopted_ideology=0") + '\nmegastructures={10={owner=0 type="galactic_halls_0_xenophile" modules={ }}}'
    after = before.replace("modules={ }", 'modules={{type=galactic_hall_module_integration construction_date="2230.01.02" is_active=yes}}')
    assert settled("build_galactic_hall_module", target, before, after) is True
    assert settled("build_galactic_hall_module", target, before, after.replace("2230.01.02", "2229.01.01")) is None
