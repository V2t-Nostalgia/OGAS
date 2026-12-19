from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from iag.military.fronts import Fronts
from iag.platform.office_tasks import construction, review_colonies, scope
from iag.platform.tests.test_autonomy18 import rig
from iag.plugin.event import EventRouter


def test_replacement_must_arrive_before_repair_and_relieved_fleet_returns(tmp_path):
    fronts, service, data = rig(tmp_path)
    a, b = data["fleets"]
    a["needs_repair"] = True
    b["movement"]["current_system_id"] = 2
    plan = fronts.change(0, dict(op="start", kind="relief", waypoints=[1], fleet_ids=[3,4]), "military")
    def actions():
        fronts.tick(0)
        return [(c.args[2], c.args[3]) for c in service.agents._act.call_args_list]
    assert actions() == [("move_fleet", {"fleet_id":4, "destination_system_id":1})]
    assert fronts.status(0)[plan["id"]]["progress"]["3"]["state"] == "relief"
    b["movement"]["current_system_id"] = 1
    assert actions()[-1] == ("repair_fleet", {"fleet_id":3})
    a["has_current_order"] = True
    assert len(actions()) == 2
    a.update(has_current_order=False, needs_repair=False)
    a["movement"]["current_system_id"] = 2
    assert actions()[-1] == ("move_fleet", {"fleet_id":3,"destination_system_id":1})


def test_escort_tracks_changes_only_after_current_leg_and_reloads(tmp_path):
    fronts, service, data = rig(tmp_path)
    escort, target = data["fleets"]
    target["movement"]["current_system_id"] = 2
    p = fronts.change(0, dict(op="start",kind="escort",fleet_ids=[3],escort_target=4), "military")
    fronts.tick(0)
    target["movement"]["current_system_id"] = 3
    fronts = Fronts(service)
    fronts.tick(0)
    assert service.agents._act.call_count == 1
    escort["movement"]["current_system_id"] = 2
    fronts.tick(0)
    assert service.agents._act.call_args.args[3]["destination_system_id"] == 3
    service.observations.timeline += 1
    fronts.tick(0)
    assert service.agents._act.call_count == 2
    assert not fronts.status(0)
    assert p["id"] in service.store.get("fronts/test/0/0","plans")


def test_front_ownership_edit_lock_war_and_ceasefire(tmp_path):
    f,s,d = rig(tmp_path)
    p = f.change(0,dict(op="start",kind="front",fleet_ids=[3,4],locks=[4],
                        waypoints=[1,2],locked_edges=[[2,3]]),"player")
    assert p["anchors"] == [2]
    p = f.change(0,dict(op="handover",id=p["id"],revision=1,controller="military"),"player")
    edit = dict(op="save",id=p["id"],revision=p["revision"],kind="advance",waypoints=[1,3],war_id=55)
    with pytest.raises(PermissionError):
        f.change(0,dict(edit,locks=[]),"military")
    with pytest.raises(ValueError):
        f.change(0,edit,"military")
    d.update(active_war_ids=[55],active_war_opponent_country_ids=[15])
    p = f.change(0,dict(edit,min_power=125),"military")
    f.tick(0)
    s.agents._act.assert_not_called()
    d["fleets"][0]["military_power"] = 150
    f.tick(0)
    assert s.agents._act.call_args.args[3] == {"fleet_id":3,"destination_system_id":2}
    d["fleets"][0]["movement"]["current_system_id"] = 2
    f.tick(0)
    assert s.agents._act.call_args.args[3] == {"fleet_id":3,"destination_system_id":3}
    d["active_war_ids"] = []
    f.tick(0)
    assert f.status(0)[p["id"]]["state"] == "paused"
    assert s.agents._act.call_count == 2
    assert f.change(0,edit,"military")["conflict"]["revision"] == 3
    f.change(0,dict(op="cancel",id=p["id"],revision=3),"player")
    f.change(0,dict(op="archive",id=p["id"],revision=4),"player")
    assert f.status(0) == {}


def test_obstructed_route_and_war_change_do_not_dispatch(tmp_path):
    f,s,d = rig(tmp_path)
    p = f.change(0,dict(op="start",fleet_ids=[3],waypoints=[2]),"player")
    d["systems"][0]["hyperlane_neighbors"] = []
    f.tick(0)
    assert f.status(0)[p["id"]]["state"] == "paused"
    s.agents._act.assert_not_called()
    with pytest.raises(ValueError):
        f.change(0,dict(op="start",fleet_ids=[3],waypoints=[999]),"military")


def test_in_flight_orders_and_prior_identical_lab_are_accounted_separately(tmp_path):
    _,s,_ = rig(tmp_path)
    zone = dict(zone_id=8, type="zone_research", buildings=[dict(type="lab")])
    planet = dict(colony_id=9, zones=[zone], districts=[], construction=dict(queue_depth=2, pending_items=[]))
    economy = dict(country={},planets=[planet])
    s.observations.world(0).economy_state = lambda owner:economy
    router = EventRouter(("economy",), Mock(return_value=True))
    ns = scope(s,0,"colony_orders")
    for n in (1,2):
        target = dict(colony_id=9,zone_id=8,building_id="lab")
        construction(s,"test",0,"build_building",target,dict(accepted=True,verified=True,run_id=str(n)))
        planet["construction"]["pending_items"].append(dict(item_id=n,**target))
    review_colonies(s,0,economy,router,"2200.01.01")
    assert [s.store.get(ns,k)["item_id"] for k in ("1","2")] == [1,2]
    zone["buildings"].append(dict(type="lab"))
    planet["construction"].update(queue_depth=0,pending_items=[])
    for day in ("2200.02.01","2200.02.02"):
        review_colonies(s,0,economy,router,day)
        assert [s.store.get(ns,k)["status"] for k in ("1","2")] == ["built","check_outcome"]
    assert len(router.buckets["economy"].bucket) == 1


def test_rejected_leg_can_restart_but_accepted_leg_waits(tmp_path):
    f, s, data = rig(tmp_path)
    plan = f.change(0,dict(op="start",kind="guard",fleet_ids=[3],waypoints=[2]),"player")
    s.agents._act.side_effect = [dict(accepted=False,error="unavailable"),dict(accepted=True,run_id="r")]
    f.tick(0)
    f.tick(0)
    assert s.agents._act.call_count == 1
    for revision in (1,2):
        f.change(0,dict(op="start",id=plan["id"],revision=revision),"player")
        f.tick(0)
    assert s.agents._act.call_count == 2
    assert f.status(0)[plan["id"]]["progress"]["3"]["state"] == "moving"


def test_specific_war_controls_advance_and_reserve_assignment(tmp_path):
    f, s, data = rig(tmp_path)
    world = s.observations.world(0)
    data.update(active_war_ids=[8,9],active_war_opponent_country_ids=[15,22])
    def war(a,b):
        return f'\nattackers=\n{{\n {{\n country={a}\n }}\n}}\ndefenders=\n{{\n {{\n country={b}\n }}\n}}\n'
    world.index = NS(optional_numeric_map=lambda section:{8:war(22,0),9:war(0,15)})
    plan = dict(op="start",kind="advance",waypoints=[1,3],fleet_ids=[3,4],reserve=[4])
    with pytest.raises(ValueError,match="当前战争"):
        f.change(0,dict(plan,war_id=8),"military")
    p = f.change(0,dict(plan,war_id=9),"military")
    f.tick(0)
    assert [c.args[3]["fleet_id"] for c in s.agents._act.call_args_list] == [3]
    other = f.change(0,dict(op="start",kind="guard",fleet_ids=[4],waypoints=[2]),"player")
    assert other["conflict"]["id"] == p["id"]


def test_transfer_is_one_player_edit_with_both_revisions_and_live_order(tmp_path):
    f,s,d = rig(tmp_path)
    first = f.change(0,dict(op="start",kind="guard",fleet_ids=[3,4],waypoints=[2],locks=[4]),"player")
    f.tick(0)
    second = dict(op="start",kind="guard",fleet_ids=[3],waypoints=[1])
    assert "transfer" not in f.change(0,dict(second,fleet_ids=[4]),"player")
    transfer = f.change(0,second,"player")["transfer"]
    assert "conflict" in f.change(0,dict(second,transfers=[transfer]),"military")
    f.change(0,dict(op="save",id=first["id"],revision=1,name="New"),"player")
    stale = f.change(0,dict(second,transfers=[transfer]),"player")
    assert stale["transfer"]["revision"] == 2 and len(f.status(0)) == 1
    now = f.change(0,dict(second,transfers=[stale["transfer"]]),"player")
    assert f.status(0)[first["id"]]["fleet_ids"] == [4]
    assert now["progress"]["3"]["dest"] == 2
    f.tick(0)
    assert s.agents._act.call_count == 1
    d["fleets"][0]["movement"]["current_system_id"] = 2
    f.tick(0)
    assert s.agents._act.call_args.args[3]["destination_system_id"] == 1


def test_consumed_popup_with_unconfirmed_effect_retires_only_after_disappearance(tmp_path):
    from iag.platform.minister_work import settle_consumed, reconcile_choices
    _,s,_=rig(tmp_path)
    router = EventRouter(("economy",), Mock(return_value=True))
    key="event/11/ancrel.1"
    router.observe("game/events",[("economy",key,"select_event_option","{}")],"2200.01.01")
    ns=scope(s,0,"event_orders")
    native=dict(country_id=0,outcome="confirmed",detail="native_postcondition_open_event_consumed")
    receipt=dict(submitted=True,native_runtime_result=native)
    evidence=dict(offered_parameters=dict(open_event_id=11),
                  native_result=dict(evidence=dict(backend_evidence=dict(execution_receipt=receipt))))
    order=dict(run_id="play-1",accepted=True,verified=False,evidence=evidence)
    s.store.put(ns,"11",order)
    settle_consumed(s,0,router,{"11"})
    assert s.store.get(ns,"11") and router.buckets["economy"].bucket
    reconcile_choices(router,"game/events",[],"2200.01.02",complete=True)
    settle_consumed(s,0,router,set())
    assert not s.store.get(ns,"11") and not router.buckets["economy"].bucket
    event=s.store.events_after("test",(0,))[-1]
    assert event["kind"]=="event_consumed" and event["payload"]["effect_verified"] is False
    native.update(country_id=15)
    s.store.put(ns,"11",order)
    settle_consumed(s,0,router,set())
    assert s.store.get(ns,"11")==order


@pytest.mark.parametrize("token", ["repair_fleet_order", "upgrade_design_at_orbitable_fleet_order"])
def test_guard_returns_after_maintenance_without_pause_or_restart(tmp_path, token):
    f, s, data = rig(tmp_path)
    fleet = data["fleets"][0]
    plan = f.change(0, dict(op="start", kind="guard", fleet_ids=[3], waypoints=[1]), "military")
    f.tick(0)
    fleet.update(has_current_order=True, current_order_kind=token)
    fleet["movement"]["current_system_id"] = 2
    for _ in range(12):
        f.tick(0)
    assert not s.agents._act.called
    fleet.update(has_current_order=False, current_order_kind=None)
    f.tick(0)
    fleet["movement"]["current_system_id"] = 1
    for _ in range(106):
        f.tick(0)
    current = f.status(0)[plan["id"]]
    assert s.agents._act.call_count == 1
    assert current["state"] == "active" and current["revision"] == plan["revision"]
    assert current["progress"]["3"]["state"] == "holding"


def test_new_guard_preview_returns_executable_arguments(tmp_path):
    from iag.platform.office_tasks import office_tools
    fronts, service, data = rig(tmp_path)
    service.fronts = fronts
    fronts.navigation = Mock(return_value={})
    tool = next(t for t in office_tools(NS(service=service), 0, "military") if t.name == "fleet_plan")
    preview = tool.handler(dict(op="preview", name="Sol", kind="guard", fleet_ids=[3], waypoints=[1]), None)
    assert "id" not in preview and "revision" not in preview and not fronts.status(0)
    plan = tool.handler(preview["start_arguments"], None)
    assert plan["state"] == "active" and plan["revision"] == 1
    edited = tool.handler(dict(op="preview", id=plan["id"], revision=1, waypoints=[2]), None)
    assert edited["id"] == plan["id"] and edited["revision"] == 1
    assert fronts.status(0)[plan["id"]]["waypoints"] == [1]
