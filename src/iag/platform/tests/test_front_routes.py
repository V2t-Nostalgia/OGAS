from unittest.mock import Mock

import pytest

from iag.military.fronts import assigned_fleets
from iag.platform.tests.test_autonomy18 import rig


def test_listing_reads_committed_plans_while_navigation_is_in_progress(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    fronts, service, data = rig(tmp_path)
    entered, finish = Event(), Event()
    def navigation(country, commands):
        entered.set()
        finish.wait(5)
        return {}

    fronts.navigation = navigation
    with ThreadPoolExecutor(2) as pool:
        preview = pool.submit(fronts.change, 0, dict(op="preview", kind="guard", fleet_ids=[3],
                                                   waypoints=[3]), "player")
        try:
            assert entered.wait(2)
            assert pool.submit(fronts.change, 0, dict(op="list"), "military").result(1) == {}
        finally:
            finish.set()
        preview.result()


@pytest.mark.parametrize("kind", ["guard", "escort", "front", "relief", "advance", "patrol"])
def test_approach_is_per_ship_and_preview_matches_first_hop(tmp_path, kind):
    f, service, data = rig(tmp_path)
    data["systems"][2].update(owned_by_owner=True, owner_country_id=0)
    data.update(active_war_ids=[0], active_war_opponent_country_ids=[15])
    data["fleets"][1]["movement"]["current_system_id"] = 3
    args = dict(kind=kind, waypoints=[3], fleet_ids=[3], war_id=0)
    if kind == "escort":
        args.update(escort_target=4, waypoints=[])
    if kind == "relief":
        args["fleet_ids"].append(4)
    f.navigation = Mock(return_value={})
    preview = f.change(0, dict(op="preview", **args), "player")
    assert preview["next"] == [(3, "move_fleet", 2)]
    p = f.change(0, dict(op="start", **args), "player")
    for location, destination in [(1, 2), (2, 3)]:
        data["fleets"][0]["movement"]["current_system_id"] = location
        f.tick(0)
        f.tick(0)
        assert service.agents._act.call_count == location
        assert service.agents._act.call_args.args[3]["destination_system_id"] == destination
    data["fleets"][0]["movement"]["current_system_id"] = 3
    f.tick(0)
    track = f.status(0)[p["id"]]["progress"]["3"]
    if kind == "patrol":
        assert track["dest"] == 2
    else:
        assert track["state"] == "holding"
        assert service.agents._act.call_count == 2


def test_reserve_and_main_arrive_from_different_origins(tmp_path):
    f, s, d = rig(tmp_path)
    d["fleets"][1]["movement"]["current_system_id"] = 3
    f.change(0, dict(op="start", kind="guard", fleet_ids=[3, 4], reserve=[4],
                     waypoints=[3], rally=1), "player")
    f.tick(0)
    assert [c.args[3] for c in s.agents._act.call_args_list] == [
        {"fleet_id": i, "destination_system_id": 2} for i in (3, 4)]


def test_finish_previous_order_then_resume_plan(tmp_path):
    f, s, d = rig(tmp_path)
    ship = d["fleets"][0]
    ship["has_current_order"] = True
    p = f.change(0, dict(op="start", kind="guard", fleet_ids=[3], waypoints=[1]), "player")
    f.tick(0)
    assert f.status(0)[p["id"]]["progress"]["3"]["state"] == "waiting"
    s.agents._act.assert_not_called()
    ship["has_current_order"] = False
    ship["movement"]["current_system_id"] = 3
    f.tick(0)
    assert s.agents._act.call_args.args[3]["destination_system_id"] == 2


@pytest.mark.parametrize("error", [ValueError("fleet_destination_no_longer_adjacent"),
                                   dict(accepted=False, error="unavailable")])
def test_fault_is_visible_and_preserves_player_assignment(tmp_path, error):
    f, s, d = rig(tmp_path)
    args = dict(op="start", kind="guard", fleet_ids=[3], waypoints=[3])
    p = f.change(0, args, "player")
    s.agents._act.side_effect = [error, dict(accepted=True)]
    f.tick(0)
    f.tick(0)
    failed = f.status(0)[p["id"]]
    assert failed["state"] == "paused" and failed["fault"]
    assert failed["history"][-1]["target"] == 2
    assert failed["history"][-1]["error"] in ("fleet_destination_no_longer_adjacent", "unavailable")
    assert 3 in assigned_fleets(failed)
    assert f.change(0, args, "military")["conflict"]["id"] == p["id"]
    assert s.agents._act.call_count == 1
    resumed = f.change(0, dict(op="start", id=p["id"], revision=1), "player")
    assert not resumed.get("fault")
    f.tick(0)
    assert s.agents._act.call_count == 2
    paused = f.change(0, dict(op="pause", id=p["id"], revision=2), "player")
    assert 3 not in assigned_fleets(paused)


def test_jump_of_escort_target_waits_without_losing_the_plan(tmp_path):
    f, s, data = rig(tmp_path)
    p = f.change(0, dict(op="start", kind="escort", fleet_ids=[3], escort_target=4), "player")
    target = data["fleets"][1]["movement"]
    target["current_system_id"] = None
    f.tick(0)
    assert f.status(0)[p["id"]]["progress"]["3"]["state"] == "rendezvous"
    s.agents._act.assert_not_called()
    target["current_system_id"] = 3
    f.tick(0)
    assert s.agents._act.call_args.args[3]["destination_system_id"] == 2


def test_only_charted_links_can_bridge_the_route(tmp_path):
    f, s, data = rig(tmp_path)
    middle = data["systems"][1]
    middle.update(owned_by_owner=False, discovered_by_owner=False, map_known=True)
    plan = f.change(0, dict(op="start", kind="guard", fleet_ids=[3], waypoints=[3]), "player")
    assert plan["route"] == [1, 2, 3]
    middle["map_known"] = False
    f.tick(0)
    assert "无已知航道" in f.status(0)[plan["id"]]["blocked"]
    s.agents._act.assert_not_called()


def test_repair_observation_survives_return_order_and_keeps_original_receipt(tmp_path):
    f, s, data = rig(tmp_path)
    damaged, replacement = data["fleets"]
    damaged["needs_repair"] = True
    p = f.change(0, dict(op="start", kind="relief", fleet_ids=[3, 4], waypoints=[1]), "player")
    s.agents._act.side_effect = [dict(run_id="repair", accepted=True, verified=False),
                                 dict(run_id="return", accepted=True, verified=True)]
    f.tick(0)
    damaged["movement"]["current_system_id"] = 2
    f.tick(0)
    assert "observed" not in f.status(0)[p["id"]]["history"][-1]
    damaged["needs_repair"] = False
    f.tick(0)
    damaged["movement"]["current_system_id"] = 1
    f.tick(0)
    repair, home = f.status(0)[p["id"]]["history"][-2:]
    assert repair["verified"] is False
    assert repair["observed"] == dict(outcome="repaired", system_id=2, date="2200.01.01")
    assert home["observed"] == dict(outcome="arrived", system_id=1, date="2200.01.01")
