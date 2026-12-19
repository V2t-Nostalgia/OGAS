from types import SimpleNamespace

import pytest

from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.rules.saved_expansion import SavedExpansionCandidates, expansion_idle_transitions, orbital_deposit_production
from iag.stellaris.execution.department_actions import windows_expansion_bindings
from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS
from iag.stellaris.execution.department_save_effects import _expansion_stage
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, _reconcile
from iag.stellaris.state.expansion_order_facts import system_orders
from iag.stellaris.state.fleet_profiles import CONSTRUCTION_SHIP_CLASS, SCIENCE_SHIP_CLASS


def saved_fleet(fleet_id, kind, *, science_leader=None):
    return {"fleet_id": fleet_id, "ship_class": kind, "ship_ids": [fleet_id + 100],
            "leader_ids": [science_leader] if science_leader else [],
            "movement": {"state": "move_idle", "current_system_id": 10}}


class SaveRows:
    def __init__(self, *, busy=()):
        self.tables = {
            "country": {0: "fleets_manager={ owned_fleets={ fleet=1 fleet=2 fleet=3 } }\n"
                           "surveyed_deposit_holders={ { type=0 id=100 } { type=1 id=121 } }",
                        1: "fleets_manager={ owned_fleets={ fleet=9 } }"},
            "fleet": {key: "owner=0\ncontroller=0\n" + ("current_order={ move_order={} }" if key in busy else "")
                      for key in (1, 2, 3)},
            "leaders": {7: 'class="scientist"\ncountry=0', 8: 'class="scientist"\ncountry=1'},
            "galactic_object": {10: 'starbases={ 0 }\nhyperlane={ { to=11 } { to=12 } { to=13 } { to=15 } }\nplanet=100\nplanet=101\nplanet=102\nplanet=103',
                                11: 'starbases={ 4294967295 }\nplanet=111',
                                12: 'starbases={ 4294967295 }\nplanet=121',
                                13: 'starbases={ 4294967295 }\nplanet=131',
                                14: 'starbases={ 4294967295 }\nplanet=141',
                                15: 'starbases={ 20 }\nplanet=151'},
            "deposit": {1: 'type="d_energy_4"', 2: 'type="d_minerals_2"', 3: 'type="d_physics_5"'},
        }

    def numeric_map(self, name):
        return self.tables.get(name, {})

    optional_numeric_map = numeric_map

    def planets(self):
        return {100: 'deposits={ 1 }', 101: 'surveyed_by=0\ndeposits={ 2 }',
                102: 'surveyed_by=0\ndeposits={ 1 }\nshipclass_orbital_station=642',
                103: 'surveyed_by=0\ndeposits={ 3 }', 111: 'surveyed_by=0',
                121: 'surveyed_by=1', 131: 'surveyed_by=1', 141: 'surveyed_by=1', 151: 'surveyed_by=1'}


def saved_system(key, planets, neighbors, *, home=False, visible=True):
    return {"system_id": key, "planet_ids": planets, "hyperlane_neighbors": neighbors,
            "discovered_by_owner": visible, "owned_by_owner": True if home else None,
            "ownership_status": "owned" if home else "unknown"}


def deposit_rules():
    def node(name, station, category, asset, amount):
        conditional = Node("produces", children=(Node("trigger", children=()), Node(asset, value="99")))
        return Node(name, children=(Node("station", value=station), Node("resources", children=(
            Node("category", value=category), Node("produces", children=(Node(asset, value=amount),)), conditional,
        ))), line=12)

    nodes = (
        node("d_energy_4", "shipclass_mining_station", "orbital_mining_deposits", "energy", "4"),
        node("d_minerals_2", "shipclass_mining_station", "orbital_mining_deposits", "minerals", "2"),
        node("d_physics_5", "shipclass_research_station", "orbital_research_deposits", "physics_research", "5"),
    )
    source = SimpleNamespace(relative_path="common/deposits/fixture.txt")
    return SimpleNamespace(effective_roots=lambda family: [(source, row) for row in nodes] if family == "deposits" else [])


@pytest.fixture
def scopes():
    domain = {"military": {
        "fleets": [saved_fleet(1, SCIENCE_SHIP_CLASS, science_leader=7),
                   saved_fleet(2, CONSTRUCTION_SHIP_CLASS), saved_fleet(3, SCIENCE_SHIP_CLASS, science_leader=8),
                   saved_fleet(4, CONSTRUCTION_SHIP_CLASS)],
        "systems": [saved_system(10, [100, 101, 102, 103], [11, 12, 13, 15], home=True),
                    saved_system(11, [111], [10]), saved_system(12, [121], [10]),
                    saved_system(13, [131], [10], visible=False), saved_system(14, [141], []),
                    saved_system(15, [151], [10])],
    }}
    deposits = lambda: orbital_deposit_production(deposit_rules())
    return tuple(SavedExpansionCandidates(SaveRows(busy=busy), owner, domain, deposits)
                 for busy, owner in (((1, 2), 0), ((), 0), ((), 1)))


def test_dormant_idle_triggers_require_a_visible_transition_and_a_scientist(scopes):
    busy, idle, other = scopes
    empty = {"science_fleet_idle": [], "construction_fleet_idle": []}
    assert expansion_idle_transitions(busy, idle) == {"science_fleet_idle": [1], "construction_fleet_idle": [2]}
    assert expansion_idle_transitions(idle, idle) == empty
    assert expansion_idle_transitions(idle, busy) == empty
    assert expansion_idle_transitions(other, idle) == empty
    assert expansion_idle_transitions(None, idle) == empty


def test_candidate_query_has_typed_targets_and_separate_unstaffed_exclusion(scopes):
    _, idle, _ = scopes
    provider = SavedDepartmentRules(deposit_rules()).bind(
        SimpleNamespace(index=idle.index), {"country_id": 0, "domains": {
            "military": {"fleets": idle.fleets, "systems": list(idle.systems.values())}},
            "snapshot_id": "fixture", "game_date": "2205.01.01", "game_version": "4.6.0"}, None, "4.6.0",
    )
    survey = provider.query("survey_system")
    assert survey["needs_scientist"] == {"fleet_ids": [3], "total": 1}
    assert [row["parameters"] for row in survey["candidates"]] == [{"fleet_id": 1, "system_id": 12}]
    assert not provider.query("survey_system", target={"fleet_id": 1, "system_id": 13})["candidates"]
    outpost, = provider.query("build_outpost")["candidates"]
    assert outpost["parameters"] == {"fleet_id": 2, "system_id": 11}
    assert outpost["evidence"]["cost"] == {"influence": None, "alloys": None}
    assert outpost["evidence"]["estimated_days"] is None
    mine, = provider.query("build_mining_station")["candidates"]
    assert [row["planet_id"] for row in mine["evidence"]["eligible_planets"]] == [100, 101]
    assert mine["evidence"]["base_yield_total"] == 6
    assert mine["evidence"]["target_deposit_count"] == 2
    assert mine["evidence"]["total_cost"] is None
    assert mine["evidence"]["total_cost_status"] == "unknown"
    assert mine["evidence"]["total_cost_basis"] == "native_current_station_cost_unavailable"
    research, = provider.query("build_research_station")["candidates"]
    assert research["evidence"]["eligible_planets"][0]["base_yield"] == {"physics_research": 5}
    assert research["evidence"]["target_deposit_count"] == 1
    assert research["evidence"]["total_cost"] is None


@pytest.mark.parametrize("action", EXPANSION_ACTIONS)
def test_expansion_binding_comes_from_sdk_and_action_is_disabled(action):
    description = EXPANSION_ACTIONS[action]
    assert description.default_enabled is False and description.authorization_group == "economy"
    selected_sdk = {description.station_class: 42} if description.station_class else {}
    target = {"fleet_id": 16777402, "system_id": 130}
    if action == "build_observation_station":
        target["planet_id"] = 121
    bindings = {binding.field: binding.value for binding in windows_expansion_bindings(action, target, selected_sdk)}
    assert bindings == {"fleet": 16777402, "galactic_object": 130, "queue": 0, "queue_to_front": 0,
                        **({"class": 42} if selected_sdk else {})}
    with pytest.raises(ValueError):
        windows_expansion_bindings(action, {**target, "deposit_holder": 2}, selected_sdk)
    if selected_sdk:
        with pytest.raises(ValueError, match="does not resolve"):
            windows_expansion_bindings(action, target, {})


def test_order_reader_keeps_duplicate_tokens_in_queue_but_rejects_other_planets():
    order = 'survey_planet_order={ deposit_holder={ type=0 id=%d } order_id=%d }'
    save = 'current_order={ %s }\norder={ %s %s %s }' % (
        order % (100, 0), order % (102, 1), order % (104, 2), order % (111, 3),
    )
    assert system_orders(save, "survey_planet_order", None, {100, 102, 104}) == [
        {"planet_id": 100, "order_id": 0}, {"planet_id": 102, "order_id": 1}, {"planet_id": 104, "order_id": 2},
    ]


def test_partial_construction_remains_pending_and_completion_requires_later_save():
    before = {"orders": [], "completed": []}
    expected = {"fleet_id": 2, "system_id": 10}
    ordered = [{"planet_id": 100, "order_id": 0}, {"planet_id": 101, "order_id": 1}]
    receipt = {"verified": True, "save_date": "2205.01.01", "expected": expected,
               "effect_stage": "order_recorded", "observed": {"before": before, "ordered": ordered}}
    stations = [{"planet_id": 100, "object_id": 400}, {"planet_id": 101, "object_id": 401}]
    posted, later = (2205, 1, 1), (2205, 2, 1)

    def stage(completed, prior, date):
        return _expansion_stage("build_mining_station", before, {"orders": [], "completed": completed},
                                expected, prior, posted, date)

    assert stage(stations[:1], receipt, later) == (None, [])
    assert stage(stations, receipt, posted) == (None, [])
    assert stage(stations, {}, later) == (None, [])
    assert stage(stations, receipt, later) == ("stations_built", ordered)


def test_reconciliation_passes_the_recorded_order_to_the_save_reader(monkeypatch):
    action, target = "build_outpost", {"fleet_id": 2, "system_id": 11}
    candidate = SimpleNamespace(tool=SimpleNamespace(action_type=action), target=target, actor_country_id=0)
    order = {"effect_stage": "order_recorded", "verified": True, "save_date": "2205.01.01"}
    pending = {"request_id": "request", "candidate_id": "candidate",
               "result": {"evidence": {"save_evidence": order}}}
    save = {"mtime": 2, "date": "2205.02.01"}
    store = SimpleNamespace(pending=lambda: [pending], get=lambda _: candidate,
                            finish_from_save=lambda _request_id, _candidate, effect: effect)
    final = {"effect_stage": "outpost_built", "verified": True}

    def reader(bound_target, owner, current, posted):
        assert (bound_target, owner, current) == (target, 0, save)
        assert posted["previous_save_effect"] == order
        return final

    monkeypatch.setitem(EFFECT_READERS, action, reader)
    assert _reconcile(store, save, {"request": {"unix": 1, "game_date": "2205.01.01"}}) == [final]

@pytest.mark.parametrize("owner,kind,base,surveyed,allowed", [
    (None, None, False, True, True),
    (8, "primitive", False, True, True),
    (8, "primitive", True, True, False),
    (8, "primitive", False, False, False),
    (8, "default", False, True, False),
    (8, None, False, True, False),
])
def test_planet_owner_and_system_control_are_distinct(scopes, owner, kind, base, surveyed, allowed):
    _, provider, _ = scopes
    rows = provider.index
    if kind:
        rows.tables["country"][owner] = f'government={{ type="default" }} type="{kind}"'
    if base:
        rows.tables["galactic_object"][11] = "starbases={ 4 }\nplanet=111"
    planets = rows.planets()
    planets[111] = ("surveyed_by=0" if surveyed else "surveyed_by=1") + (f"\nowner={owner}" if owner else "")
    rows.planets = lambda: planets
    assert bool(provider.targets("build_outpost", None, provider.systems[11])) is allowed

@pytest.mark.parametrize("block", ['anomaly="GEN_PLAYGROUND_CAT"', "megastructures={ 1 }"])
def test_occupied_or_unresolved_orbit_does_not_inflate_station_cost(scopes, block):
    _, scope, _ = scopes
    bodies = scope.index.planets()
    bodies[100] += "\n" + block
    scope.index.planets = lambda: bodies
    targets = scope.targets("build_mining_station", "shipclass_mining_station", scope.systems[10])
    assert [row["planet_id"] for row in targets["eligible_planets"]] == [101]


def test_orbital_resources_obey_playset_technology_alternatives():
    from iag.rules.saved_expansion import resource_prerequisites
    from iag.rules.saved_department_actions import SavedDepartmentCandidates
    alternatives = Node("OR", children=(Node(None, value="mine"), Node(None, value="alternate")))
    resource = Node("gases", children=(Node("prerequisites", children=(alternatives,)),))
    index = SimpleNamespace(effective_roots=lambda family: [(None, resource)])
    rules = SimpleNamespace(mining_technologies=resource_prerequisites(index),
                            orbital_deposits={"gas": ("station", {"gases": 1}, "source"),
                                              "mix": ("station", {"gases": 1, "energy": 2}, "source")})
    def deposits(tech):
        view = {"country_id": 0, "game_version":"4.6.2",
                "domains":{"research":{"known_technologies":tech}}}
        return SavedDepartmentCandidates(rules, None, view, None, "4.6.2").extractable_deposits
    assert "gas" not in deposits([])
    assert deposits([])["mix"][1] == {"energy": 2}
    assert deposits(["alternate"]) == deposits(["mine"]) == rules.orbital_deposits
