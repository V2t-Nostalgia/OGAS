"""Reference T-091 save evidence. Set OGAS_WILLPOWER_INDEX for the local archive."""
import hashlib
import json
import os
from pathlib import Path
from zipfile import ZipFile

import pytest

from iag.platform.campaign_binding import read_save_galaxy_uuid
from iag.platform.service import PlatformService
from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.empire_profiles import willpower_observation
from iag.stellaris.state.extract_game_state import player_identity
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.fixture(scope="module")
def records():
    manifest = os.environ.get("OGAS_WILLPOWER_INDEX")
    if not manifest:
        pytest.skip("Set OGAS_WILLPOWER_INDEX to T-091/INDEX.json")
    path = Path(manifest)
    rows = {}
    for record in json.loads(path.read_text("utf-8"))["saves"]:
        save = path.parent / record["file"]
        assert hashlib.sha256(save.read_bytes()).hexdigest() == record["sha256"]
        rows[record["date"]] = (save, record["found"])
    return rows


def observe(records, date, country, **scope):
    path, evidence = records[date]
    with ZipFile(path) as archive:
        index = WorldStateIndex(archive.read("gamestate").decode("utf-8"))
    return willpower_observation(index, country, {}, **scope), evidence


def test_real_empty_state_distinguishes_unknown_from_empty(records):
    observed, _ = observe(records, "2200.01.01", 0)
    assert observed["galaxy_enabled"] is True
    assert observed["active_ideology_status"] == "none"
    assert observed["active_tenets"] == observed["local_ideologies"] == observed["galactic_halls"] == []
    assert observed["willpower_stockpile"] is observed["actual_followers_raw"] is observed["selectable_tenets"] is None


def test_real_2230_strength_emitter_faction_and_advocate(records):
    observed, found = observe(records, "2230.01.01", 16777222, visible_systems=(1,))
    ideology = observed["active_ideology"]
    assert (ideology["ideology_id"], ideology["type"], ideology["faction_id"]) == (0, "xenophile", 5)
    assert observed["ideological_strength_points"] == 60.77891
    assert observed["last_month_ideological_momentum"] == 2.29975
    follower = next(row for row in found["followers"] if row["country"] == "16777222")
    assert observed["actual_followers_raw"] == int(follower["last_month_pops"]) == 5170
    reach = next(row for row in found["ideology_reach"] if row["ideology"] == "0"
                 and row["field"] == "emitters" and row["emitter"] == "6")
    assert {"scope": reach["scope"], "emitter_id": 6, "system_id": None,
            "reach": float(reach["reach"])} in ideology["reach"]["own_emitters"]
    assert ideology["reach"]["visible_affected_system_ids"] == [1]
    assert all(row["system_id"] == 1 for row in ideology["reach"]["visible_systems_from_own_emitters"])
    assert ideology["own_advocate_leader_ids"] == [203]
    leader = next(row for row in observed["advocate_roster"] if row["leader_id"] == 203)
    assert leader["class"] == "official" and leader["listed_as_advocate"]
    assert leader["assignment"] == {"type": "ideology", "object_id": 0, "assignment": "ideology"}
    assert leader["eligible_for_new_assignment"] is None
    other, _ = observe(records, "2230.01.01", 0, visible_systems=(1,))
    assert other["active_ideology"] is None and not other["local_ideologies"]
    assert 203 not in [row["leader_id"] for row in other["advocate_roster"]]


def test_real_2255_active_tenets_and_independent_hall(records):
    observed, found = observe(records, "2255.01.01", 16777222)
    tenets = {(int(row["id"]), row["type"].strip('"'), int(row["tier"]))
              for row in found["active_tenets"] if row["country"] == "16777222"}
    assert {(row["tenet_id"], row["type"], row["tier"]) for row in observed["active_tenets"]} == tenets
    assert observed["selectable_tenets"] == [] and observed["saved_tenet_reroll_counts"] == [0, 0, 0]
    hall, = observed["galactic_halls"]
    witness, = found["galactic_hall"]
    assert hall["megastructure_id"] == int(witness["id"]) == 10
    assert hall["planet_id"] == int(witness["planet"]) == 96 and hall["system_id"] == 1
    assert hall["modules"] == [{"ordinal": 0, "type": "galactic_hall_module_integration",
                                "is_active": True, "construction_date": "2252.02.11"}]


def test_real_forced_arkship_envoy_stock_and_takeover_authority(records, tmp_path):
    forced, _ = records["2260.03.04"]
    takeover, _ = records["2260.04.05"]
    ark, _ = observe(records, "2260.03.04", 16777220)
    base, = ark["arkship_halls"]
    assert (base["starbase_id"], base["station_ship_id"], base["station_fleet_id"]) == (4, 24, 16)
    assert base["hall_slot_indices"] == [0]
    service = PlatformService(tmp_path, read_only_planning=True)
    try:
        assert [r["country_id"] for r in service.bridge.inspect({"save_path": str(forced), "follow_latest": False})["player_candidates"]] == [0]
        service.bridge.confirm({"country_id": 0})
        state = service.visible(0)["domains"]["economy"]["ideology"]["willpower"]
        assert state["willpower_stockpile"] == 600
        assert state["cultural_envoys"]["ships"] == [{"ship_id": 3543, "fleet_id": 1867, "ship_size": "cultural_envoy_ship"}]
        assert state["arkship_halls"] == [] and state["galactic_halls"] == []
        with pytest.raises(ValueError, match="not registered"):
            service.visible(16777220)
        inspect = service.bridge.inspect({"save_path": str(takeover), "follow_latest": False})
        assert [r["country_id"] for r in inspect["player_candidates"]] == [16777222]
        with ZipFile(takeover) as archive:
            text = archive.read("gamestate").decode("utf-8")
        assert player_identity(text)["country_id"] == 16777222
        assert read_save_galaxy_uuid(forced) == read_save_galaxy_uuid(takeover) is not None
        service.bridge.confirm({"country_id": 16777222})
        assert service.status()["session"]["write_allowed"] is False
        state = service.visible(16777222)["domains"]["economy"]["ideology"]["willpower"]
        assert state["willpower_stockpile"] == 3
        assert state["saved_civic_keys"] == ["civic_mining_guilds", "civic_civil_education"]
        assert state["ideological_strength_points"] == 903.32957
        assert state["last_month_ideological_momentum"] == 2.28248
        assert state["willpower_finances"]["objective_progress"] == [
            {"objective": "crisobj_positive_ideological_strength_gain", "progress": 3.0}]
        assert all(value is None for month in state["willpower_finances"]["budget"].values() for value in month.values())
    finally:
        service.close()


@pytest.mark.parametrize(("action", "target", "owner", "first", "last"), [
    ("adopt_ideology", {"ideology_id": 0}, 16777222, "2200.01.01", "2230.01.01"),
    ("abandon_ideology", {"ideology_id": 1}, 37, "2230.01.01", "2255.01.01"),
    ("select_ideology_tenet", {"ideology_id": 0, "tenet_id": 0}, 16777222, "2230.01.01", "2255.01.01"),
    ("build_galactic_hall", {"fleet_id": 0, "planet_id": 96, "structure_key": "galactic_halls_0_xenophile"},
     16777222, "2230.01.01", "2255.01.01"),
    ("build_arkship_galactic_hall", {"starbase_id": 4, "slot_index": 0, "module_key": "arkship_galactic_hall"},
     16777220, "2260.01.01", "2260.03.04"),
])
def test_real_snapshot_pairs_settle_exact_target_delta(records, action, target, owner, first, last):
    initial, later = (read_save(records[date][0]) for date in (first, last))
    basis = capture_department_effect_basis(action, target, owner, WorldStateIndex(initial["gamestate"]))
    posted = {"game_date": first, "department_effect_basis": basis}
    assert EFFECT_READERS[action](target, owner, initial, posted)["verified"] is None
    assert EFFECT_READERS[action](target, owner, later, posted)["verified"] is True


def test_real_envoy_presence_does_not_confirm_an_order(records):
    initial = read_save(records["2260.03.04"][0])
    later = read_save(records["2260.04.05"][0])
    action = "order_cultural_envoy_conversion"
    target = {"fleet_id": 1867, "ship_id": 3543, "planet_id": 3}
    post = {"game_date": initial["date"], "department_effect_basis":
            capture_department_effect_basis(action, target, 0, WorldStateIndex(initial["gamestate"]))}
    assert post["department_effect_basis"]["before"]["owned_envoy_in_fleet"] is True
    assert EFFECT_READERS[action](target, 0, later, post)["verified"] is None
