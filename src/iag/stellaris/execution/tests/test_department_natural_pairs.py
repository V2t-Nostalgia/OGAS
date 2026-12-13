"""Receipt regressions against the optional 4.6.0 human_ai checkpoint corpus."""
from functools import lru_cache
from dataclasses import replace
import os
from pathlib import Path

import pytest

from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.department_action_facts import fleet_ships
from iag.stellaris.state.fleet_profiles import integer_scalar, optional_section, quoted_value


NATURAL = (
    ("enable_edict", "2215.01.01", "2220.01.01", 0, {"definition_key": "mining_subsidies"}),
    ("set_empire_policy", "2255.01.01", "2260.01.01", 37, {
        "policy_group_key": "diplomatic_stance", "policy_option_key": "diplo_stance_belligerent", "policy_option_index": 0,
    }),
    ("activate_tradition", "2200.01.01", "2205.01.01", 0, {"definition_key": "tr_diplomacy_adopt"}),
    ("build_colony_ship", "2205.01.01", "2210.01.01", 0, {
        "shipyard_starbase_id": 0, "design_id": 50333313, "species_id": 1996488705,
    }),
    ("build_ship", "2205.01.01", "2210.01.01", 16777222, {
        "shipyard_starbase_id": 6, "design_id": 16779066, "quantity": 1,
    }),
    ("upgrade_starbase", "2220.01.01", "2225.01.01", 0, {
        "starbase_id": 94, "target_level": "starbase_level_starport",
    }),
    ("upgrade_building", "2250.01.01", "2255.01.01", 0, {
        "colony_id": 3221225472, "building_object_id": 1, "target_building_id": "building_factory_2",
    }),
    ("adopt_ideology", "2225.01.01", "2230.01.01", 16777222, {"ideology_id": 0}),
    ("abandon_ideology", "2235.01.01", "2240.01.01", 16777220, {"ideology_id": 2}),
    ("select_ideology_tenet", "2235.01.01", "2240.01.01", 16777222, {"ideology_id": 0, "tenet_id": 0}),
    # The resulting object is exact. The constructing fleet is unobserved.
    ("build_galactic_hall", "2250.01.01", "2255.01.01", 16777222, {
        "planet_id": 96, "structure_key": "galactic_halls_0_xenophile",
    }),
)


@lru_cache(maxsize=4)
def save(path):
    return read_save(path)


@pytest.fixture(scope="module")
def checkpoints():
    root = os.environ.get("OGAS_NATURAL_CHECKPOINTS")
    if not root:
        pytest.skip("OGAS_NATURAL_CHECKPOINTS does not name the private save corpus")
    return Path(root)


def effect(action, target, actor, before, after, **proof):
    basis = capture_department_effect_basis(action, target, actor, WorldStateIndex(before["gamestate"]), **proof)
    receipt = {"game_date": before["date"], "department_effect_basis": basis}
    assert EFFECT_READERS[action](target, actor, before, receipt)["verified"] is None
    return EFFECT_READERS[action](target, actor, after, receipt)


@pytest.mark.parametrize(("action", "before", "after", "actor", "target"), NATURAL,
                         ids=[row[0] for row in NATURAL])
def test_natural_checkpoint_receipt(action, before, after, actor, target, checkpoints):
    observation = effect(action, target, actor, save(checkpoints / f"{before}.sav"), save(checkpoints / f"{after}.sav"))
    assert observation["verified"] is True
    assert observation["observed"]["before"] != observation["observed"]["after"]


def test_independent_hall_module_has_no_baseline_at_coarse_cadence(checkpoints):
    observation = effect("build_galactic_hall_module",
                         {"megastructure_id": 10, "module_key": "galactic_hall_module_integration"}, 16777222,
                         save(checkpoints / "2250.01.01.sav"), save(checkpoints / "2255.01.01.sav"))
    assert observation["verified"] is None
    assert observation["reason"] == "department_effect_evidence_incomplete"


def test_monthly_player_corvette_fleets_have_exact_merge_effect(checkpoints):
    directory = checkpoints / "monthly/2225"
    before, after = (directory / f"2226.{month:02d}.01.sav" for month in (1, 2))
    if not before.is_file() or not after.is_file():
        pytest.skip("The T-119 January and February 2226 monthlies are not installed.")
    target = {"fleet_id": 3, "target_fleet_id": 836}
    observation = effect("merge_fleets", target, 0, save(before), save(after))
    assert observation["verified"] is True
    old, new = observation["observed"]["before"], observation["observed"]["after"]
    assert len(old["source"]) == 8
    assert len(old["destination"]) == 4
    assert new["source"] == []
    assert set(new["destination"]) == set(old["source"]) | set(old["destination"])


def near_checkpoints(*paths):
    if not all(path.is_file() for path in paths):
        pytest.skip("Install the T-119 monthly and hall-day save witnesses.")
    return tuple(save(path) for path in paths)


@pytest.fixture(scope="module")
def market_counter_definitions():
    from iag.rules.load_order import build_load_plan
    from iag.rules.parser import CwtoolsParser
    from iag.rules.saved_department_actions import SavedDepartmentRules
    from iag.rules.store import RuleIndex

    game = os.environ.get("OGAS_RULE_WITNESS_GAME_ROOT")
    bridge = os.environ.get("OGAS_CWTOOLS_BRIDGE")
    if not game or not bridge or not Path(bridge).is_file() or not Path(game).is_dir():
        pytest.skip("Set OGAS_RULE_WITNESS_GAME_ROOT and OGAS_CWTOOLS_BRIDGE for the 4.6 vanilla definitions.")
    parser = CwtoolsParser(Path(bridge))
    try:
        plan = build_load_plan(Path(game), parser, game_version="4.6.0", read_launcher_order=False)
        files = tuple(file for file in plan.files if file.relative_path.startswith("common/strategic_resources/"))
        index = RuleIndex(load_plan=replace(plan, files=files), parser=parser)
        try:
            assert not index.package.parse_errors
            return SavedDepartmentRules(index).market_counter_definitions
        finally:
            index.close()
    finally:
        parser.close()


@pytest.mark.parametrize(("action", "dates", "resource", "expected"), (
    ("market_buy_resource", ("2226.02.01", "2226.03.01"), "minerals", (3000, 4000)),
    ("market_buy_resource", ("2229.05.01", "2229.06.01"), "minerals", (4000, 5000)),
    ("market_buy_resource", ("2229.06.01", "2229.07.01"), "minerals", (5000, 6000)),
    ("market_sell_resource", ("2229.04.01", "2229.05.01"), "food", (0, 5000)),
))
def test_monthly_market_saved_counter_signature(action, dates, resource, expected, checkpoints,
                                               market_counter_definitions):
    directory = checkpoints / "monthly/2225"
    before, after = near_checkpoints(*(directory / f"{date}.sav" for date in dates))
    proof = market_counter_definitions[resource]
    lots, remainder = divmod(expected[1] - expected[0], proof["units_per_lot"])
    assert remainder == 0 and lots > 0
    target = {"resource_key": resource, "lots": lots}
    receipt = effect(action, target, 0, before, after, **proof)
    assert receipt["verified"] is True
    assert tuple(receipt["observed"][phase]["amount"] for phase in ("before", "after")) == expected
    assert effect(action, {**target, "lots": lots + 1}, 0, before, after, **proof)["verified"] is None
    other = market_counter_definitions["food" if resource == "minerals" else "minerals"]
    assert effect(action, target, 0, before, after, **other)["verified"] is None


@pytest.fixture(scope="module")
def hall_days(checkpoints):
    default = checkpoints.parents[1] / "sol/T-119/evidence/hall-days"
    return Path(os.environ.get("OGAS_GALACTIC_HALL_CHECKPOINTS", default))


def test_daily_galactic_hall_has_a_matching_owned_construction_order(hall_days):
    before, after = near_checkpoints(*(hall_days / f"2252.02.{day}.sav" for day in ("09", "10")))
    owner, fleet = 16777222, 16778432
    target = {"fleet_id": fleet, "planet_id": 96, "structure_key": "galactic_halls_0_xenophile"}
    index = WorldStateIndex(before["gamestate"])
    assert fleet_ships(index, owner, fleet) == [3015]
    order = optional_section(optional_section(index.numeric_map("fleet")[fleet], "current_order"),
                             "build_megastructure_fleet_order")
    assert (integer_scalar(order, "order_id"), integer_scalar(order, "planet"), quoted_value(order, "type")) == (
        3, target["planet_id"], target["structure_key"])
    receipt = effect("build_galactic_hall", target, owner, before, after)
    assert receipt["verified"] is True
    assert receipt["observed"] == {"before": {"matching_halls": []}, "after": {"matching_halls": [9]}}


def test_monthly_galactic_hall_module_appears_before_activation(checkpoints, hall_days):
    before, after = near_checkpoints(hall_days / "2252.02.12.sav", checkpoints / "monthly/2250/2252.03.01.sav")
    target = {"megastructure_id": 9, "module_key": "galactic_hall_module_integration"}
    receipt = effect("build_galactic_hall_module", target, 16777222, before, after)
    assert receipt["verified"] is True
    assert receipt["observed"]["before"]["modules"] == []
    [module] = receipt["observed"]["after"]["modules"]
    assert module["construction_date"] == "2252.02.13"
    assert module["is_active"] is False


def test_timed_decision_modifier_on_owned_colony(checkpoints):
    observation = effect("enact_planet_decision",
                         {"colony_id": 22, "definition_key": "decision_thought_police"}, 37,
                         save(checkpoints / "2215.01.01.sav"), save(checkpoints / "2220.01.01.sav"),
                         decision_modifier="thought_police_established")
    assert observation["verified"] is True
    assert observation["observed"] == {
        "before": {"planet_id": 4036, "modifier": "thought_police_established", "active": False},
        "after": {"planet_id": 4036, "modifier": "thought_police_established", "active": True},
    }


def test_existing_colony_ship_order_distinguishes_two_same_country_colonizations(checkpoints):
    before, after = (save(checkpoints / f"{date}.sav") for date in ("2205.01.01", "2210.01.01"))
    for planet, expected in ((2097, True), (247, None)):
        observation = effect("colonize_with_existing_ship",
                             {"colony_ship_fleet_id": 16777671, "target_planet_id": planet}, 16777219,
                             before, after)
        assert observation["observed"]["before"]["colony_order_target_planet_id"] == 2097
        assert observation["observed"]["after"]["country"] == 16777219
        assert observation["verified"] is expected


def test_new_existing_colony_ship_order_before_colony_materializes(checkpoints):
    observation = effect("colonize_with_existing_ship", {"colony_ship_fleet_id": 673, "target_planet_id": 1189}, 1,
                         save(checkpoints / "2215.01.01.sav"), save(checkpoints / "2220.01.01.sav"))
    assert observation["observed"]["before"]["colony_order_target_planet_id"] is None
    assert observation["observed"]["after"]["colony_order_target_planet_id"] == 1189
    assert observation["observed"]["after"]["colony_id"] is None
    assert observation["verified"] is True


def test_forced_arkship_module_uses_same_ship_and_exact_slot(checkpoints):
    observation = effect("build_arkship_galactic_hall",
                         {"starbase_id": 4, "slot_index": 0, "module_key": "arkship_galactic_hall"}, 16777220,
                         save(checkpoints / "2260.02.03.sav"), save(checkpoints / "2260.03.04.sav"))
    assert observation["verified"] is True
    assert observation["observed"]["before"] == {"station_ship_id": 24, "module_key": "arkship_engineering_bay"}
    assert observation["observed"]["after"] == {"station_ship_id": 24, "module_key": "arkship_galactic_hall"}


def test_t107_controlled_policy_receipt():
    root = os.environ.get("OGAS_T107_POLICY_PAIR")
    if not root:
        pytest.skip("OGAS_T107_POLICY_PAIR does not name the controlled T-107 save pair")
    root = Path(root)
    target = {"policy_group_key": "economic_policy", "policy_option_key": "economic_policy_civilian",
              "policy_option_index": 0}
    observation = effect("set_empire_policy", target, 0, save(root / "acc_breadth_before_2.sav"),
                         save(root / "acc_breadth_after_2.sav"))
    assert observation["verified"] is True
    assert observation["observed"]["before"]["selected"] == "economic_policy_balanced"
    assert observation["observed"]["after"]["selected"] == "economic_policy_civilian"


def test_t102_controlled_disband_receipt_reads_killed_records():
    root = os.environ.get("OGAS_T102_DISBAND_PAIR")
    if not root:
        pytest.skip("OGAS_T102_DISBAND_PAIR does not name the controlled T-102 save pair")
    root = Path(root)
    observation = effect("disband_fleet", {"fleet_id": 3}, 0, save(root / "acc_breadth_before_3.sav"),
                         save(root / "acc_breadth_after_3.sav"))
    assert observation["observed"]["before"]["source"] == [3, 4, 5]
    assert observation["observed"]["after"] == {"source": [], "survivors": []}
    assert observation["verified"] is True
