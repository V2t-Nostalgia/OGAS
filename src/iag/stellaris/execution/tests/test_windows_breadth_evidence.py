"""Read the independent Windows OGAS and Linux player-click 4.6 save pairs."""
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import os

import pytest

from iag.rules.load_order import build_load_plan
from iag.rules.parser import CwtoolsParser
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.rules.store import RuleIndex
from iag.stellaris.execution.department_actions import WINDOWS_BREADTH_ACTIONS, windows_breadth_bindings
from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.extract_game_state import extract_game_state
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot


COLONY = "colonize_with_existing_ship"
TRADITION = "activate_tradition"
BUY = "market_buy_resource"
SELL = "market_sell_resource"
DECISION = "enact_planet_decision"
MERGE = "merge_fleets"
WINDOWS = "OGAS_WINDOWS_BREADTH_SAVE_PAIRS"
PLAYER = "OGAS_PLAYER_CLICK_SAVE_PAIRS"

CASES = (
    (WINDOWS, "p05_matrix/out", "acc_breadth_before_1.sav", "acc_breadth_after_1.sav", "acc_breadth_settled_1.sav",
     COLONY, {"colony_ship_fleet_id": 251659446, "target_planet_id": 6079}, {"target_planet_id": 16783255}),
    (PLAYER, "colonize", "before.sav", "after.sav", "result.sav",
     COLONY, {"colony_ship_fleet_id": 644, "target_planet_id": 1077}, {"target_planet_id": 3}),
    (WINDOWS, "p07_remaining/out", "acc_breadth_before_1.sav", "acc_breadth_after_1.sav", None,
     TRADITION, {"definition_key": "tr_enmity_consumate_contrarian"}, {"definition_key": "tr_expansion_reach_for_the_stars"}),
    (PLAYER, "tradition-adopt", "before.sav", "after.sav", None,
     TRADITION, {"definition_key": "tr_expansion_reach_for_the_stars"}, {"definition_key": "tr_discovery_adopt"}),
    (PLAYER, "tradition-tree", "before.sav", "after.sav", None,
     TRADITION, {"definition_key": "tr_discovery_adopt"}, {"definition_key": "tr_expansion_reach_for_the_stars"}),
    (WINDOWS, "p06_natural/out", "acc_breadth_before_2.sav", "acc_breadth_after_2.sav", None,
     BUY, {"resource_key": "minerals", "lots": 2}, {"resource_key": "food"}),
    (PLAYER, "market-buy", "before.sav", "after.sav", None,
     BUY, {"resource_key": "minerals", "lots": 1}, {"resource_key": "food"}),
    (WINDOWS, "p07_remaining/out", "acc_breadth_before_2.sav", "acc_breadth_after_2.sav", None,
     SELL, {"resource_key": "food", "lots": 1}, {"resource_key": "minerals"}),
    (PLAYER, "market-sell", "before.sav", "after.sav", None,
     SELL, {"resource_key": "minerals", "lots": 1}, {"resource_key": "food"}),
    (WINDOWS, "p08_final/out", "acc_breadth_before_1.sav", "acc_breadth_after_1.sav", None,
     DECISION, {"colony_id": 3221225472, "definition_key": "decision_planet_luxuries_boost"}, {"colony_id": 3}),
    (PLAYER, "planet-decision", "before.sav", "after.sav", None,
     DECISION, {"colony_id": 3221225472, "definition_key": "decision_planet_luxuries_boost"}, {"colony_id": 3}),
    (WINDOWS, "p08_final/out", "acc_breadth_before_2.sav", "acc_breadth_after_2.sav", "acc_driver_final.sav",
     MERGE, {"fleet_id": 668, "other_fleet_id": 1362}, {"other_fleet_id": 999999}),
    (PLAYER, "fleet-merge", "before.sav", "after.sav", "result.sav",
     MERGE, {"fleet_id": 1050, "other_fleet_id": 836}, {"other_fleet_id": 999999}),
)


@pytest.fixture(scope="module")
def rules():
    root = os.environ.get("OGAS_RULE_WITNESS_GAME_ROOT")
    bridge = os.environ.get("OGAS_CWTOOLS_BRIDGE")
    if not root or not bridge:
        pytest.skip("The 4.6 rule files and CWTools parser are required.")
    game = Path(root)
    families = ("strategic_resources", "tradition_categories", "traditions", "decisions")
    paths = tuple(f"common/{family}/" for family in families)
    with CwtoolsParser(Path(bridge)) as parser:
        plan = build_load_plan(game, parser, game_version="4.6.0", read_launcher_order=False)
        plan = replace(plan, files=tuple(file for file in plan.files if file.relative_path.startswith(paths)))
        index = RuleIndex(load_plan=plan, parser=parser)
        try:
            assert not index.package.parse_errors
            yield SavedDepartmentRules(index), game
        finally:
            index.close()


def load_capture(env, folder, filename):
    root = os.environ.get(env)
    if root is None:
        pytest.skip(f"{env} does not name the private save capture directory.")
    path = Path(root) / folder / filename
    assert path.is_file(), path
    return read_save(path)


@pytest.mark.parametrize("env,folder,pre,post,settled,action,target,wrong", CASES,
                         ids=[("ogas" if row[0] == WINDOWS else "click") + "-" + row[5] for row in CASES])
def test_breadth_captures_confirm_exact_effect(env, folder, pre, post, settled, action, target, wrong, rules):
    before, after = (load_capture(env, folder, n) for n in (pre, post))
    assert before["date"] == after["date"]
    rule_db, game = rules
    before_index = WorldStateIndex(before["gamestate"])
    scoped = rule_db.bind(SimpleNamespace(index=before_index), {
        "country_id": 0, "snapshot_id": before["sha256"], "game_date": before["date"], "game_version": "4.6.0",
        "domains": {},
    }, game, "4.6.0")

    def settle(parameters, outcome=after, witness=None):
        basis = capture_department_effect_basis(action, parameters, 0, before_index,
                                                **scoped.effect_proof(action, parameters))
        return EFFECT_READERS[action](parameters, 0, outcome, {
            "game_date": before["date"], "department_effect_basis": basis, "previous_save_effect": witness,
        })

    assert WINDOWS_BREADTH_ACTIONS[action].value == "build_validation_pending"
    assert settle(target, before)["verified"] is None
    evidence = settle(target)
    assert evidence["verified"] is True, evidence["observed"]
    mismatch = settle({**target, **wrong})
    if action == MERGE:
        assert mismatch["verified"] is False and mismatch["reason"] == "fleet_merge_reversed"
    else:
        assert mismatch["verified"] is None
    wire = windows_breadth_bindings(action, target, 0, before_index)
    if action == COLONY:
        path = before["path"]
        stat = path.stat()
        snapshot = WorldSnapshot(SnapshotIdentity(path, stat.st_size, stat.st_mtime_ns,
                                                  before["sha256"], None, None))
        scoped.snapshot = snapshot
        scoped.domains["military"] = snapshot.fleet_profile(owner=0)
        candidates = scoped.query(action, target=target)["candidates"]
        if env == PLAYER:
            assert len(candidates) == 1 and candidates[0]["evidence"]["habitability_species_id"] == 1996488705
        else:
            assert not candidates  # The witnessed OGAS order replaced an already-active colonization order.
            assert 16783255 not in {row["planet_id"] for row in scoped.expansion["colonizable_planets"]}
        assert wire == {"fleet": target["colony_ship_fleet_id"], "planet": target["target_planet_id"],
                        "queue": False, "queue_to_front": False}
        assert evidence["effect_stage"] == "order_recorded"
        result = load_capture(env, folder, settled)
        assert settle(target, result)["verified"] is None
        final = settle(target, result, evidence)
        assert final["verified"] is True and final["effect_stage"] == "colony_established"
        assert final["observed"]["after"]["colony_id"] == (219 if env == WINDOWS else 48)
        assert settle({**target, **wrong}, result, evidence)["verified"] is None
        assert settle({**target, "colony_ship_fleet_id": 3})["verified"] is None
    elif action == TRADITION:
        candidates = scoped.query(action, target=target)["candidates"]
        assert len(candidates) == 1
        assert candidates[0]["evidence"]["operation"] == ("open_tree" if folder == "tradition-tree" else "adopt_tradition")
        assert wire == {"country": 0, "object": target["definition_key"]}
        assert evidence["observed"]["after"]["tree_open"] is (True if folder == "tradition-tree" else None)
    elif action in (BUY, SELL):
        assert wire == {"country": 0, "resource": target["resource_key"], "multiplier": target["lots"],
                        "direction": int(action == SELL)}
        assert evidence["observed"]["after"]["currency"] == "trade"
        assert settle({**target, "lots": target["lots"] + 1})["verified"] is None
        quote = scoped.query(action, target=target, lots=target["lots"])["candidates"]
        assert len(quote) == 1
        terms = quote[0]["evidence"]
        assert terms["units_per_lot"] == 100 and terms["current_price"] is None
        if action == SELL:
            maximum = terms["stockpile_max_lots"]
            assert maximum == int(terms["saved_stockpile"] // 100)
            assert not scoped.query(action, target={**target, "lots": maximum + 1}, lots=maximum + 1)["candidates"]
        else:
            assert terms["currency_stockpile"] > 0 and terms["stockpile_max_lots"] is None
    elif action == DECISION:
        planets = extract_game_state(before_index.text, owner=0, state_index=before_index)["planets"]
        scoped.domains["economy"] = {"planets": planets}
        candidates = scoped.query(action, target=target)["candidates"]
        assert len(candidates) == 1 and candidates[0]["evidence"]["planet_id"] == 3
        assert not scoped.query(action, target={**target, **wrong})["candidates"]
        assert wire == {"country": 0, "planet": 3, "decision": target["definition_key"], "carrier_type": 0}
        assert evidence["observed"]["after"]["modifiers"] == ["planet_luxuries_boost_fow"]
        with pytest.raises(ValueError, match="colony-to-planet"):
            windows_breadth_bindings(action, {**target, **wrong}, 0, before_index)
    else:
        scoped.domains["military"] = extract_fleet_profiles(before_index.text, owner=0, state_index=before_index)
        candidates = scoped.query(action, target=target)["candidates"]
        assert len(candidates) == 1
        ids = sorted((target["fleet_id"], target["other_fleet_id"]))
        assert candidates[0]["evidence"]["fleet_ids_in_native_order"] == ids
        assert wire == {"country": 0, "fleets": ids,
                        "mia_reinforce": False, "cancel_orders": False}
        surviving = evidence["surviving_fleet_id"]
        before_fleets = evidence["observed"]["before"]["fleets"]
        after_fleets = evidence["observed"]["after"]["fleets"]
        assert set(after_fleets[str(surviving)]["linked_ships"]) == set().union(
            *(set(row["ships"]) for row in before_fleets.values()))
        assert settle(target, load_capture(env, folder, settled))["verified"] is True

@pytest.mark.parametrize(("action", "target", "completed"), [
    (COLONY, {"colony_ship_fleet_id": 1, "target_planet_id": 2}, "colony_established"),
    ("survey_system", {"fleet_id": 1, "system_id": 110}, "survey_completed"),
    ("build_outpost", {"fleet_id": 2, "system_id": 287}, "outpost_built"),
    ("build_mining_station", {"fleet_id": 2, "system_id": 12}, "stations_built"),
    ("build_research_station", {"fleet_id": 2, "system_id": 13}, "stations_built"),
])
def test_colony_order_receipt_remains_pending_across_reopen(tmp_path, action, target, completed):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
    from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome
    from iag.stellaris.execution.tests.test_native_capabilities import candidate, context, receipt, validation

    cap = candidate()
    cap = cap.model_copy(update={"target": target, "tool": cap.tool.model_copy(update={"action_type": action})})
    ledger = tmp_path / "capabilities.sqlite3"
    store = NativeCapabilityStore(ledger, context())
    store.validated(cap, validation(cap))
    store.reserve("attempt", cap, 0, target)
    row = receipt(cap)
    row.update(executed=False, postcondition_verified=False, effect_query=False, execution_dispatch_observed=False)
    store.finish("attempt", cap, row)
    ordered = {"verified": True, "effect_stage": "order_recorded", "expected": target}
    response = store.finish_from_save("attempt", cap, ordered)
    assert response.outcome is NativeRuntimeOutcome.PENDING
    reopened = NativeCapabilityStore(ledger, context())
    pending, = reopened.pending()
    assert pending["result"]["evidence"]["save_evidence"] == ordered
    assert reopened.finish_from_save("attempt", cap, {"verified": None}).evidence["save_evidence"] == ordered
    assert reopened.saved_receipts(ledger, ["attempt"]) == {}
    shown = reopened.saved_receipts(ledger, ["attempt"], include_construction_progress=True)["attempt"]
    assert shown["evidence"]["save_evidence"] == ordered
    complete = {"verified": True, "effect_stage": completed, "expected": target}
    assert reopened.finish_from_save("attempt", cap, complete).outcome is NativeRuntimeOutcome.CONFIRMED
    assert reopened.pending() == ()
    assert reopened.saved_receipts(ledger, ["attempt"])["attempt"]["evidence"]["save_evidence"] == complete


def test_construction_progress_and_price_survive_monthly_settlement(tmp_path):
    from iag.stellaris.execution.native_capabilities import NativeCapabilityStore
    from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome
    from iag.stellaris.execution.tests.test_native_capabilities import candidate, context, receipt, validation

    cap = candidate()
    cap = cap.model_copy(update={"tool": cap.tool.model_copy(update={"action_type": "build_district"})})
    ledger = tmp_path / "capabilities.sqlite3"
    store = NativeCapabilityStore(ledger, context())
    store.validated(cap, validation(cap))
    store.reserve("construction", cap, 0, cap.target)
    price = {"price_status": "current_engine", "price": {"minerals": 300}}
    store.finish("construction", cap, {**receipt(cap), "executed": False, "postcondition_verified": False,
                                     "effect_query": False, "execution_dispatch_observed": False,
                                     "validated_price": price})
    for stage in ("order_recorded", "construction_in_progress"):
        evidence = {"verified": True, "effect_stage": stage}
        response = store.finish_from_save("construction", cap, evidence)
        assert response.outcome is NativeRuntimeOutcome.PENDING
        store = NativeCapabilityStore(ledger, context())
        assert store.saved_receipts(ledger, ["construction"]) == {}
        loaded = store.saved_receipts(ledger, ["construction"], include_construction_progress=True)["construction"]
        assert loaded["evidence"]["save_evidence"] == evidence
    completed = store.finish_from_save("construction", cap, {"verified": True, "effect_stage": "construction_completed"})
    assert completed.outcome is NativeRuntimeOutcome.CONFIRMED
    assert completed.evidence["execution_receipt"]["validated_price"] == price
    assert store.pending() == ()
