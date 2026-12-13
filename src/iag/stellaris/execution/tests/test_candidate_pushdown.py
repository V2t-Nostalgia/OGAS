"""T-247.3 lower-level semantic candidate pushdown contracts.

Synthetic rule nodes plus controlled save-side fact stubs; no game instance,
no Native transport, no model calls. Proves scan-time pushdown ordering,
filter validation, coverage honesty and unchanged ownership semantics.
"""
from types import SimpleNamespace

import pytest

from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution import building_removal_actions as removal
from iag.stellaris.execution import player_construction_actions as actions
from iag.stellaris.execution.candidate_filters import (
    definition_produces,
    produced_resources,
    validate_where,
)
from iag.stellaris.execution.action_registry import builtin_action_registry

OWNER = 0
COLONY_A = 3221225472
COLONY_B = 3221225473


def leaf(key, value):
    return Node(key=key, value=value)


def source(path, line=1):
    return SimpleNamespace(relative_path=path, line=line)


def definition(key, children=()):
    return Node(key=key, children=tuple(children) or None)


def block(key, children):
    return Node(key=key, children=tuple(children))


class RulesStub:
    def __init__(self, families):
        self._families = families
        self.load_plan = SimpleNamespace(fingerprint="f" * 64, game_version="4.6.0", files=(), layers=())

    def effective_roots(self, family):
        return tuple(self._families.get(family, ()))


def make_saved(families, planets, *, owned):
    rules = SavedDepartmentRules(RulesStub(families))
    domains = {"economy": {"planets": list(planets)}, "research": {"known_technologies": []}}
    saved = rules.bind(SimpleNamespace(index=None), {
        "country_id": OWNER, "snapshot_id": "a" * 64, "game_date": "2205.01.01", "game_version": "4.6.0",
        "domains": domains,
    }, None, "4.6.0")
    saved.__dict__["expansion"] = {"starbases": []}
    saved.__dict__["_owned"] = set(owned)
    return saved


@pytest.fixture
def scan_stubs(monkeypatch):
    measured = []

    def measure(action, target, owner, index):
        measured.append(dict(target))
        return {"level": 0, "queue": 7, "queue_items": [], "pending_target_items": [],
                "type": None, "installed_types": []}

    monkeypatch.setattr(actions, "measure", measure)
    return measured


def district_families(count, produces=None):
    nodes = []
    for index in range(count):
        children = []
        if produces and index in produces:
            children.append(block("resources", [block("produces", [leaf(name, "2") for name in produces[index]])]))
        nodes.append((source("common/districts/00_test.txt", line=index + 1),
                      definition(f"district_fixture_{index:02d}", children)))
    return {"districts": nodes}


def planets_two_colonies():
    return [{"colony_id": COLONY_A, "districts": []}, {"colony_id": COLONY_B, "districts": []}]


def install_colony_facts(monkeypatch, saved):
    owned = saved.__dict__["_owned"]
    monkeypatch.setattr(actions, "owned_colony_construction_queue",
                        lambda index, owner, colony: 7 if owner == OWNER and colony in owned else None)
    monkeypatch.setattr(actions, "owned_colony_planet",
                        lambda index, owner, colony: (colony, "raw") if owner == OWNER and colony in owned else None)
def test_unfiltered_default_scan_clusters_and_truncates(scan_stubs, monkeypatch):
    saved = make_saved(district_families(20), planets_two_colonies(), owned={COLONY_A, COLONY_B})
    install_colony_facts(monkeypatch, saved)
    rows = actions.candidates("build_district", saved)
    assert len(rows["candidates"]) == 16
    assert rows["truncated"] is True
    # The internal scan cap is 64 rows, so all 40 filtered combinations are
    # scanned honestly; truncation reports the output slice, not scan loss.
    assert rows["scan_truncated"] is False
    assert rows["scan_rows"] == 40
    # The same bounded output is now shared by both colonies.
    assert [row["parameters"]["colony_id"] for row in rows["candidates"]] == [COLONY_A, COLONY_B] * 8
    assert {probe["colony_id"] for probe in scan_stubs} == {COLONY_A, COLONY_B}


def test_scan_cap_honestly_reports_lost_domain(scan_stubs, monkeypatch):
    saved = make_saved(district_families(20), planets_two_colonies(), owned={COLONY_A, COLONY_B})
    install_colony_facts(monkeypatch, saved)
    rows = actions.candidates("build_district", saved, scan_cap=16)
    assert rows["scan_rows"] == 16
    assert rows["scan_truncated"] is True
    assert rows["truncated"] is True
    assert {row["parameters"]["colony_id"] for row in rows["candidates"]} == {COLONY_A, COLONY_B}


def test_where_colony_b_reaches_deep_cluster_in_one_call(scan_stubs, monkeypatch):
    saved = make_saved(district_families(20), planets_two_colonies(), owned={COLONY_A, COLONY_B})
    install_colony_facts(monkeypatch, saved)
    rows = actions.candidates("build_district", saved, where={"colony_id": COLONY_B})
    assert rows["candidates"]
    assert all(row["parameters"]["colony_id"] == COLONY_B for row in rows["candidates"])
    # 20 colony-B rows exceed the default output slice, but the scan domain is
    # complete: every filtered combination was probed honestly.
    assert rows["truncated"] is True
    assert rows["scan_truncated"] is False
    assert rows["scan_rows"] == 20
    # Colony A combinations never consumed scan budget.
    assert scan_stubs and all(probe["colony_id"] == COLONY_B for probe in scan_stubs)


def test_internal_limit_through_64_reaches_beyond_first16(scan_stubs, monkeypatch):
    saved = make_saved(district_families(20), planets_two_colonies(), owned={COLONY_A, COLONY_B})
    install_colony_facts(monkeypatch, saved)
    rows = actions.candidates("build_district", saved, limit=64)
    assert len(rows["candidates"]) == 40
    assert rows["truncated"] is False
    assert rows["scan_truncated"] is False
    assert {row["parameters"]["colony_id"] for row in rows["candidates"]} == {COLONY_A, COLONY_B}
    with pytest.raises(ValueError):
        actions.candidates("build_district", saved, limit=65)
    with pytest.raises(ValueError):
        actions.candidates("build_district", saved, limit=-1)


def test_full_target_and_definition_key_still_constrain(scan_stubs, monkeypatch):
    saved = make_saved(district_families(4), planets_two_colonies(), owned={COLONY_A, COLONY_B})
    install_colony_facts(monkeypatch, saved)
    exact = {"colony_id": COLONY_B, "district_type": "district_fixture_01"}
    rows = actions.candidates("build_district", saved, target=exact)
    assert [row["parameters"] for row in rows["candidates"]] == [exact]
    keyed = actions.candidates("build_district", saved, definition_key="district_fixture_02")
    assert keyed["candidates"]
    assert all(row["parameters"]["district_type"] == "district_fixture_02" for row in keyed["candidates"])
    # A full target contradicted by `where` narrows to nothing instead of erroring.
    assert not actions.candidates("build_district", saved, target=exact,
                                  where={"colony_id": COLONY_A})["candidates"]


@pytest.mark.parametrize("bad_where", [
    {"population": 5},
    {"colony_id": -1},
    {"colony_id": "not-an-int"},
    {"district_type": ""},
    {"district_type": None},
])
def test_invalid_or_unknown_where_values_reject(bad_where):
    spec = builtin_action_registry().get("build_district")
    with pytest.raises(ValueError):
        validate_where(spec, bad_where)
    saved = make_saved(district_families(1), planets_two_colonies(), owned={COLONY_A})
    with pytest.raises(ValueError):
        actions.candidates("build_district", saved, where=bad_where)


def test_ownership_not_weakened_by_pushdown(scan_stubs, monkeypatch):
    saved = make_saved(district_families(2), planets_two_colonies(), owned={COLONY_A})
    install_colony_facts(monkeypatch, saved)
    rows = actions.candidates("build_district", saved, where={"colony_id": COLONY_B})
    assert rows["candidates"] == []
    assert scan_stubs == []


def test_produced_resources_use_rule_facts_not_names():
    # A generator-named definition producing nothing must not match energy.
    hollow = definition("district_generator", [leaf("base_buildtime", "240")])
    assert "energy" not in produced_resources(hollow)
    # Cost/upkeep consumption never counts as production.
    consumer = definition("district_fixture", [block("resources", [
        block("cost", [leaf("minerals", "300")]),
        block("upkeep", [leaf("energy", "2")]),
    ])])
    assert produced_resources(consumer) == set()
    # Direct literal produces plus modifier evidence do count.
    producer = definition("zone_fixture", [block("resources", [block("produces", [leaf("energy", "4")])])])
    assert produced_resources(producer) == {"energy"}
    modified = definition("district_fixture", [block("triggered_district_planet_modifier", [
        leaf("energy_produces_add", "1")])])
    assert produced_resources(modified) == {"energy"}


def test_resource_key_resolves_through_job_chain(scan_stubs, monkeypatch):
    job = definition("fixture_technician", [block("resources", [block("produces", [leaf("energy", "6")])])])
    district = definition("district_fixture_00", [block("triggered_district_planet_modifier", [
        leaf("job_fixture_technician_add", "2")])])
    families = {"districts": [(source("common/districts/00_test.txt"), district)],
                "pop_jobs": [(source("common/pop_jobs/00_test.txt"), job)]}
    saved = make_saved(families, planets_two_colonies(), owned={COLONY_A})
    install_colony_facts(monkeypatch, saved)
    index = saved.rules.index
    assert "energy" in definition_produces(index, "districts", "district_fixture_00", district)
    rows = actions.candidates("build_district", saved, resource_key="energy")
    assert len(rows["candidates"]) == 1
    assert not actions.candidates("build_district", saved, resource_key="minerals")["candidates"]
    with pytest.raises(ValueError):
        actions.candidates("build_district", saved, resource_key="bad key!")


def test_removal_where_pushdown_before_truncation(monkeypatch):
    colonies = [(colony, {"object_id": 31 + colony, "type": "building_research_lab_1"})
                for colony in range(20)]

    monkeypatch.setattr(removal, "owned_buildings", lambda index, owner: colonies)
    saved = SimpleNamespace(same_version=True, snapshot=SimpleNamespace(index=None),
                            visible={"country_id": OWNER, "snapshot_id": "s", "game_date": "2255.01.01"})
    rows = removal.candidates("demolish_building", saved)
    assert len(rows["candidates"]) == 16 and rows["truncated"] is True
    deep = removal.candidates("demolish_building", saved, where={"colony_id": 19})
    assert deep["truncated"] is False
    assert deep["scan_truncated"] is False
    assert deep["candidates"] == [{"parameters": {"colony_id": 19, "building_object_id": 50},
                                   "evidence": {"building_type": "building_research_lab_1",
                                                "ownership_source": "scoped_colony_zone_building_link"}}]
    keyed = removal.candidates("demolish_building", saved, definition_key="building_research_lab_1")
    assert keyed["candidates"]
    assert not removal.candidates("demolish_building", saved, definition_key="building_other")["candidates"]
    with pytest.raises(ValueError):
        removal.candidates("demolish_building", saved, where={"building_type": "x"})
    with pytest.raises(ValueError):
        removal.candidates("demolish_building", saved, where={"colony_id": -1})


def test_no_cursor_or_offset_parameters(scan_stubs, monkeypatch):
    saved = make_saved(district_families(1), planets_two_colonies(), owned={COLONY_A})
    install_colony_facts(monkeypatch, saved)
    with pytest.raises(TypeError):
        actions.candidates("build_district", saved, offset=16)

def test_resource_filter_distinguishes_literal_keys_from_scoped_modifiers(scan_stubs, monkeypatch):
    families = district_families(2, {0: ["synthetic_food"]})
    families["districts"][1] = (
        source("common/districts/00_test.txt"),
        definition("district_fixture_01", [block("planet_modifier", [
            leaf("planet_farmers_food_produces_add", "1")])]),
    )
    saved = make_saved(families, planets_two_colonies(), owned={COLONY_A})
    install_colony_facts(monkeypatch, saved)
    def keys(resource):
        return [row["parameters"]["district_type"] for row in
                actions.candidates("build_district", saved, resource_key=resource)["candidates"]]
    assert keys("synthetic_food") == ["district_fixture_00"]
    assert keys("food") == ["district_fixture_01"]
