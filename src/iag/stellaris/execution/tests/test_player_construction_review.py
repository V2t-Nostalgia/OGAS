"""T-223.2 independent review tests for the player construction candidate enumeration.

These tests use the real archived player-click saves (read-only shared fixtures,
skipped when not installed) plus synthetic-but-realistic rule nodes.  They do
not mirror the implementation internals: expectations are derived from the
ADDING_PRODUCT_ACTION candidate contract, the real save joins observed in the
click corpus, and the saved_department_candidates.v1 envelope used by every
other department action family.

Some tests intentionally assert contract-conformant behavior that the current
implementation does not provide.  They are review evidence, not weakened
mirrors: a failure here is a reproducible defect report input.
"""
from types import SimpleNamespace
from pathlib import Path

import pytest
from pydantic import ValidationError

from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution import player_construction_actions as actions
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.state_index import WorldStateIndex

OWNER = 0
REFERENCE_ROOT = Path(__file__).resolve().parents
COLONY_ID = 3221225472  # home colony in every 2205.01.01 player-click save


def reference_save(name, phase="before"):
    for parent in REFERENCE_ROOT:
        path = parent / ".ogas-team/shared/player-click-reference" / name / f"{phase}.sav"
        if path.exists():
            return read_save(path)
    pytest.skip("External player-click-reference fixture is not installed")


@pytest.fixture(scope="module")
def zone_save():
    return reference_save("build-zone")


@pytest.fixture(scope="module")
def zone_index(zone_save):
    return WorldStateIndex(zone_save["gamestate"])


@pytest.fixture(scope="module")
def starbase_save():
    return reference_save("starbase-module")


@pytest.fixture(scope="module")
def starbase_index(starbase_save):
    return WorldStateIndex(starbase_save["gamestate"])


def leaf(key, value):
    return Node(key=key, value=value)


def source(path, line=1):
    return SimpleNamespace(relative_path=path, line=line)


def definition(key, *, prerequisites=(), always_no=False):
    children = []
    if prerequisites:
        children.append(Node(key="prerequisites", children=tuple(Node(key=None, value=v) for v in prerequisites)))
    if always_no:
        children.append(Node(key="potential", children=(leaf("always", "no"),)))
    return Node(key=key, children=tuple(children) or None)


class RulesStub:
    def __init__(self, families):
        self._families = families
        self.load_plan = SimpleNamespace(fingerprint="f" * 64, game_version="4.6.0", files=(), layers=())

    def effective_roots(self, family):
        return tuple(self._families.get(family, ()))


def make_rules(families):
    return SavedDepartmentRules(RulesStub(families))


def make_saved(rules, index, planets=(), starbases=(), *, version="4.6.0", game_version="4.6.0", known=()):
    domains = {"economy": {"planets": list(planets)}, "research": {"known_technologies": list(known)}}
    saved = rules.bind(SimpleNamespace(index=index), {
        "country_id": OWNER, "snapshot_id": "a" * 64, "game_date": "2205.01.01", "game_version": game_version,
        "domains": domains,
    }, None, version)
    saved.__dict__["expansion"] = {"starbases": list(starbases)}
    return saved


def zone_planets():
    return [{"colony_id": COLONY_ID, "districts": [{"district_id": 229}, {"district_id": 228},
                                                   {"district_id": 230}, {"district_id": 231}]}]


def zone_rules(*keys, **kwargs):
    return make_rules({"zones": [(source("common/zones/00_test.txt", line=index + 1), definition(key, **kwargs))
                                 for index, key in enumerate(keys)]})


def zone_target(**changes):
    return {"colony_id": COLONY_ID, "district_id": 229, "slot_index": 0, "zone_type": "zone_energy", **changes}


def test_empty_slot_produces_candidates_for_every_non_disabled_zone_type(zone_index):
    saved = make_saved(zone_rules("zone_energy", "zone_foundry", "zone_mining"), zone_index, zone_planets())
    rows = actions.candidates("build_zone", saved)["candidates"]
    types = {row["parameters"]["zone_type"] for row in rows if row["parameters"]["district_id"] == 229}
    assert types == {"zone_energy", "zone_foundry", "zone_mining"}
    for row in (row for row in rows if row["parameters"]["district_id"] == 229):
        assert row["parameters"]["slot_index"] == 0
        assert row["evidence"]["eligibility"] == "owned_save_target_requires_current_native_validation"


def test_occupied_slot_is_enumerated_only_for_zone_types_other_than_the_current_one(zone_index):
    # District 228 slot 1 holds zone_research_unity in the real save.  The click
    # corpus established that zones can be replaced, so a different type is a
    # legitimate candidate while the installed one is not.
    saved = make_saved(zone_rules("zone_research_unity", "zone_energy"), zone_index, zone_planets())
    rows = actions.candidates("build_zone", saved)["candidates"]
    slot_one = [row["parameters"] for row in rows
                if row["parameters"]["district_id"] == 228 and row["parameters"]["slot_index"] == 1]
    assert {row["zone_type"] for row in slot_one} == {"zone_energy"}


def test_tech_prerequisite_gates_zone_enumeration(zone_index):
    rules = zone_rules("zone_energy", "quantum_zone")
    keys = [(source("common/zones/00_test.txt", 1), definition("zone_energy")),
            (source("common/zones/00_test.txt", 2), definition("quantum_zone", prerequisites=("tech_zero_point_power",)))]
    rules.index._families["zones"] = keys
    saved = make_saved(rules, zone_index, zone_planets(), known=())
    rows = actions.candidates("build_zone", saved)["candidates"]
    assert {row["parameters"]["zone_type"] for row in rows} == {"zone_energy"}
    upgraded = make_saved(rules, zone_index, zone_planets(), known=("tech_zero_point_power",))
    rows = actions.candidates("build_zone", upgraded)["candidates"]
    assert "quantum_zone" in {row["parameters"]["zone_type"] for row in rows}


def test_disabled_definition_is_never_enumerated(zone_index):
    keys = [(source("common/zones/00_test.txt", 1), definition("zone_energy")),
            (source("common/zones/00_test.txt", 2), definition("zone_hidden", always_no=True))]
    rules = make_rules({"zones": keys})
    rows = actions.candidates("build_zone", make_saved(rules, zone_index, zone_planets()))["candidates"]
    assert {row["parameters"]["zone_type"] for row in rows} == {"zone_energy"}


def test_exact_target_filtering_applies_before_the_bounded_window(zone_index):
    # 18 filler definitions all sort before the target key in enumeration
    # order; without pre-window filtering the exact target would be truncated away.
    fillers = [f"zone_filler_{index:02d}" for index in range(18)]
    rules = zone_rules(*fillers, "zone_z_target")
    saved = make_saved(rules, zone_index, zone_planets())
    exact = zone_target(zone_type="zone_z_target")
    rows = actions.candidates("build_zone", saved, target=exact)
    assert rows["truncated"] is False
    assert [row["parameters"] for row in rows["candidates"]] == [exact]


def test_definition_key_is_honored_or_rejected_but_never_silently_ignored(zone_index):
    # Contract: definition_key filters before the bounded limit (harness tool
    # schema and automatic_planning both forward it).  Silently ignoring it
    # hands callers unfiltered candidates labelled as filtered.
    rules = zone_rules("zone_energy", "zone_foundry")
    saved = make_saved(rules, zone_index, zone_planets())
    try:
        rows = actions.candidates("build_zone", saved, definition_key="zone_foundry")
    except ValueError:
        return  # explicit rejection is acceptable for this action family
    types = {row["parameters"]["zone_type"] for row in rows["candidates"]}
    assert types <= {"zone_foundry"}
    assert types, "the filtered definition is a legal candidate and must survive filtering"


def test_result_matches_the_saved_department_candidates_envelope(zone_index):
    # harness/native.py returns this dict verbatim from inspect_saved_action_candidates;
    # every other action family answers with schema/action_type/status/snapshot_id/game_date.
    rules = zone_rules("zone_energy")
    saved = make_saved(rules, zone_index, zone_planets())
    rows = actions.candidates("build_zone", saved)
    for key in ("schema", "action_type", "status", "snapshot_id", "game_date"):
        assert key in rows, f"missing envelope key {key}"
    assert rows["schema"] == "saved_department_candidates.v1"
    assert rows["status"] == "observed"


def test_wrong_version_state_is_reported_as_mismatch_not_as_empty_candidates(zone_index):
    rules = zone_rules("zone_energy")
    saved = make_saved(rules, zone_index, zone_planets(), game_version="4.5.4")
    rows = actions.candidates("build_zone", saved)
    assert rows.get("status") == "rules_version_mismatch", (
        "an indistinguishable empty result misleads callers into believing no candidate exists")


@pytest.mark.parametrize("mutate", ["foreign_planet_owner", "foreign_queue_owner"])
def test_foreign_ownership_produces_no_candidates(zone_index, mutate):
    planets = dict(zone_index.planets())
    queues = dict(zone_index.construction_queues())
    planet = planets[3]
    queue = queues[3221225472]
    if mutate == "foreign_planet_owner":
        planets[3] = planet.replace("\t\t\towner=0\n", "\t\t\towner=1\n", 1)
        assert planets[3] != planet
    else:
        queues[3221225472] = queue.replace("owner=0", "owner=1", 1)
        assert queues[3221225472] != queue

    class MutatedIndex:
        def numeric_map(self, name):
            return zone_index.numeric_map(name)

        def planets(self):
            return planets

        def construction_queues(self):
            return queues

        def construction_items(self):
            return zone_index.construction_items()

        def optional_section(self, name):
            return zone_index.optional_section(name)

        def optional_numeric_map(self, name):
            return zone_index.optional_numeric_map(name)

    rules = zone_rules("zone_energy")
    saved = make_saved(rules, MutatedIndex(), zone_planets())
    rows = actions.candidates("build_zone", saved)["candidates"]
    assert rows == []


def test_no_candidate_is_enumerated_for_a_slot_with_conflicting_queued_work(zone_index):
    # Read the real after-click save: the player queued zone_energy at district
    # 229 slot 0.  A pending zone_research order for the same slot can never be
    # legal at once, so no second candidate may be offered for that slot.
    after = reference_save("build-zone", "after")
    after_index = WorldStateIndex(after["gamestate"])
    rules = zone_rules("zone_energy", "zone_research")
    saved = make_saved(rules, after_index, zone_planets())
    rows = actions.candidates("build_zone", saved)["candidates"]
    slot_zero = [row["parameters"] for row in rows
                 if row["parameters"]["district_id"] == 229 and row["parameters"]["slot_index"] == 0]
    assert slot_zero == [], "queued zone work must suppress every further candidate for the same slot"


def test_identical_queued_district_is_not_reoffered_but_its_completion_progress_is_read(zone_index):
    after = reference_save("build-district", "after")
    after_index = WorldStateIndex(after["gamestate"])
    families = {"districts": [(source("common/districts/00_test.txt", 1), definition("district_generator")),
                              (source("common/districts/00_test.txt", 2), definition("district_mining"))]}
    saved = make_saved(make_rules(families), after_index, zone_planets())
    rows = actions.candidates("build_district", saved)["candidates"]
    types = {row["parameters"]["district_type"] for row in rows}
    assert "district_generator" not in types
    assert "district_mining" in types


def test_starbase_candidates_skip_slots_with_pending_module_work():
    # starbase-building/before.sav already queues starbase_laser_battery at
    # starbase 0 slot 2.  Nothing may be offered again for that exact slot.
    save = reference_save("starbase-building")
    index = WorldStateIndex(save["gamestate"])
    bases = [{"starbase_index": 0, "build_queue": {"build_queue_id": 2, "queue_length": 1},
              "level_rule": {"module_slot_count": 4, "building_slot_count": 2}}]
    families = {"starbase_modules": [(source("common/starbase_modules/00_test.txt", 1), definition("shipyard")),
                                     (source("common/starbase_modules/00_test.txt", 2), definition("anchorage"))]}
    saved = make_saved(make_rules(families), index, starbases=bases)
    rows = actions.candidates("set_starbase_module", saved)["candidates"]
    slot_two = [row["parameters"] for row in rows if row["parameters"]["slot_index"] == 2]
    assert slot_two == []
    assert rows, "empty slots 1 and 3 must still be offered"


def test_starbase_module_and_building_candidates_respect_owned_queue_and_slot_count(starbase_index):
    bases = [{"starbase_index": 0, "build_queue": {"build_queue_id": 2, "queue_length": 0},
              "level_rule": {"module_slot_count": 4, "building_slot_count": 2}}]
    families = {
        "starbase_modules": [(source("common/starbase_modules/00_test.txt", 1), definition("shipyard"))],
        "starbase_buildings": [(source("common/starbase_buildings/00_test.txt", 1), definition("hydroponics_bay"))],
    }
    saved = make_saved(make_rules(families), starbase_index, starbases=bases)
    module_rows = actions.candidates("set_starbase_module", saved)["candidates"]
    assert {row["parameters"]["slot_index"] for row in module_rows} == {1, 2, 3}
    building_rows = actions.candidates("set_starbase_building", saved)["candidates"]
    # Slot 0 already holds crew_quarters in the real save; replacement offers
    # for another type are the implementation's intended enumeration choice,
    # so slot 0 may appear, but the empty slot 1 must always be present and no
    # out-of-capacity slot may appear.
    slots = {row["parameters"]["slot_index"] for row in building_rows}
    assert 1 in slots
    assert slots <= {0, 1}
    assert {row["parameters"]["component_id"] for row in building_rows} == {"hydroponics_bay"}


def test_starbase_unique_building_is_not_reoffered_for_other_slots(starbase_index):
    bases = [{"starbase_index": 0, "build_queue": {"build_queue_id": 2, "queue_length": 0},
              "level_rule": {"module_slot_count": 4, "building_slot_count": 2}}]
    families = {"starbase_buildings": [(source("common/starbase_buildings/00_test.txt", 1), definition("crew_quarters")),
                                       (source("common/starbase_buildings/00_test.txt", 2), definition("hydroponics_bay"))]}
    saved = make_saved(make_rules(families), starbase_index, starbases=bases)
    rows = actions.candidates("set_starbase_building", saved)["candidates"]
    assert {row["parameters"]["component_id"] for row in rows} == {"hydroponics_bay"}


def test_candidate_rows_are_bounded_and_report_truncation(zone_index):
    keys = [f"zone_type_{index:02d}" for index in range(20)]
    rules = zone_rules(*keys)
    saved = make_saved(rules, zone_index, zone_planets())
    rows = actions.candidates("build_zone", saved)
    assert len(rows["candidates"]) <= 16
    assert rows["truncated"] is True
    rows = actions.candidates("build_zone", saved, limit=1)
    assert len(rows["candidates"]) == 1 and rows["truncated"] is True


@pytest.mark.parametrize("limit", [0, 65, -1, 1.5, True])
def test_limit_validation_rejects_out_of_range_values(zone_index, limit):
    rules = zone_rules("zone_energy")
    saved = make_saved(rules, zone_index, zone_planets())
    with pytest.raises(ValueError):
        actions.candidates("build_zone", saved, limit=limit)


@pytest.mark.parametrize("bad_target", [
    {"colony_id": COLONY_ID, "district_id": 229, "slot_index": -1, "zone_type": "zone_energy"},
    {"colony_id": COLONY_ID, "district_id": 229, "slot_index": 0},
    {"colony_id": COLONY_ID, "district_id": 229, "slot_index": 0, "zone_type": ""},
])
def test_invalid_zone_targets_are_rejected_by_the_action_model(zone_index, bad_target):
    rules = zone_rules("zone_energy")
    saved = make_saved(rules, zone_index, zone_planets())
    with pytest.raises((ValidationError, ValueError)):
        actions.candidates("build_zone", saved, target=bad_target)
    with pytest.raises((ValidationError, ValueError)):
        actions.bindings("build_zone", bad_target, OWNER, zone_index)


def test_binding_and_candidate_enumeration_agree_on_the_persistent_slot_reference(zone_index):
    exact = zone_target()
    values = {row.field: row for row in actions.bindings("build_zone", exact, OWNER, zone_index)}
    assert values["buildable"].text_value == "zone.3221225472.229.603979779.zone_energy"
    assert values["queue"].value == 3221225472
    rules = zone_rules("zone_energy")
    saved = make_saved(rules, zone_index, zone_planets())
    rows = actions.candidates("build_zone", saved, target=exact)["candidates"]
    assert rows and rows[0]["parameters"] == exact
