import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from iag.agent.tools import ToolCall
from iag.core.tool_timing import measure
from iag.agent.python_tool import python_tool
from iag.agent.tools import Tool
from iag.military.fronts import Fronts
from iag.platform.agents import _action_rows
from iag.platform.office_tasks import choose, office_tools
from iag.platform.store import PlatformStore


def rig(tmp_path):
    def ship(fid):
        return {"fleet_id":fid,"player_controllable":True,"stationary_installation":False,"needs_repair":False,
                "military_power":100, "ship_class":"shipclass_military","movement":{"current_system_id":1},
                "has_current_order":False,"in_combat_with":[]}
    ships = [ship(3),ship(4)]
    data = {"fleets":ships,"systems":[{"system_id":i,"hyperlane_neighbors":nb,"owned_by_owner":i<3,
            "discovered_by_owner":True,"owner_country_id":0 if i<3 else 15} for i,nb in [(1,[2]),(2,[1,3]),(3,[2])]],
            "active_war_ids":[],"active_war_opponent_country_ids":[]}
    world = NS(fleet_profile=lambda owner:data,game_date="2200.01.01")
    ob = NS(timeline=0,world=lambda c:world,game_date=world.game_date)
    service = NS(session_id="test",observations=ob,store=PlatformStore(tmp_path/"db"),require_scope=Mock(),
                 agents=NS(_act=Mock(return_value={"accepted":True,"verified":True,"run_id":"native"})))
    return Fronts(service),service,data


def test_patrol_waits_for_arrival_and_two_circuits_survive_restart(tmp_path):
    plans,s,data=rig(tmp_path)
    p=plans.change(0,dict(op="start",fleet_ids=[3],waypoints=[2]),"player")
    for i,pos in enumerate([1,2,1,2,1]):
        data["fleets"][0]["movement"]["current_system_id"]=pos
        plans.tick(0)
        plans=Fronts(s)
        plans.tick(0)
        assert s.agents._act.call_count==i+1
    assert plans.status(0)[p["id"]]["progress"]["3"]["circuits"]==2
    assert plans.change(0,dict(op="pause",id=p["id"],revision=0),"player")["conflict"]
    assert plans.change(0,dict(op="start",fleet_ids=[3],waypoints=[2]),"military")["conflict"]
    with pytest.raises(PermissionError):
        plans.change(0,dict(op="pause",id=p["id"],revision=1),"military")
    plans.change(0,dict(op="handover",id=p["id"],revision=1,controller="military"),"player")
    plans.change(0,dict(op="pause",id=p["id"],revision=2),"military")
    plans.tick(0)
    assert s.agents._act.call_count==5
    s.observations.timeline+=1
    assert not plans.status(0)


def test_guard_relief_no_departure_until_replacement_is_on_station(tmp_path):
    plans,s,data=rig(tmp_path)
    data["fleets"][0]["needs_repair"]=True
    plans.change(0,dict(op="start",kind="relief",fleet_ids=[3,4],waypoints=[2]),"military")
    plans.tick(0)
    assert s.agents._act.call_args.args[3]=={"fleet_id":4,"destination_system_id":2}
    data["fleets"][1]["movement"]["current_system_id"]=2
    plans.tick(0)
    assert s.agents._act.call_args.args[2]=="repair_fleet"
    plans.tick(0)
    assert s.agents._act.call_count==2


def test_no_crossing_in_peace_and_manual_moves_are_preserved(tmp_path):
    plans,s,data=rig(tmp_path)
    args=dict(op="start",kind="advance",war_id=7,fleet_ids=[3],waypoints=[1,3])
    with pytest.raises(ValueError):plans.change(0,args,"player")
    data["active_war_ids"]=[7]
    data["active_war_opponent_country_ids"]=[15]
    p=plans.change(0,args,"player")
    plans.tick(0)
    data["fleets"][0]["movement"]["target_system_id"]=3
    plans.tick(0)
    assert plans.status(0)[p["id"]]["progress"]["3"]["state"]=="manual"
    data["active_war_ids"]=[]
    plans.tick(0)
    assert plans.status(0)[p["id"]]["state"]=="paused"
    assert s.agents._act.call_count==1


def test_only_handle_is_executed_and_requotes_cannot_double_post(tmp_path):
    _,s,_=rig(tmp_path)
    target={"open_event_id":277,"option_index":0}
    port=Mock()
    port._offer_action.return_value.action_type="select_event_option"
    port._offer_action.return_value.target.model_dump.return_value=target
    s.native_ports=NS(adapters={"event_choices":NS(service=lambda *a:port)})
    agent=NS(service=s,_choice_lock=threading.Lock(),_submit_action=Mock(return_value={"accepted":True,"verified":False}))
    assert _action_rows()["select_event_option"]["arguments"]["required"]==["instance_id"]
    assert choose(agent,0,"diplomacy",target,None)["refresh"]
    assert choose(agent,0,"diplomacy",dict(instance_id="a",option_index=1),None)["error"]
    assert choose(agent,0,"diplomacy",dict(instance_id="a",**target),None)["accepted"]
    assert choose(agent,0,"diplomacy",dict(instance_id="b"),None)["duplicate"]
    from iag.platform.minister_work import settle_consumed
    from iag.platform.office_tasks import scope
    ns = scope(s, 0, "event_orders")
    s.store.put(ns, "277", dict(accepted=True, verified=True, run_id="play-a",
                                 evidence={"offered_parameters": target}))
    settle_consumed(s, 0, NS(buckets={}), set())
    replay = choose(agent, 0, "diplomacy", dict(instance_id="c"), None)
    assert replay["duplicate"] and replay["previous"]["run_id"] == "play-a"
    assert not replay["accepted"]
    assert agent._submit_action.call_args.args[3]=={"instance_id":"a"}
    assert agent._submit_action.call_count==1


def test_callback_timing_and_revocable_routine_isolation(tmp_path):
    _,s,_=rig(tmp_path)
    call=ToolCall("s","t","x","run_python",lambda:False)
    tool=Tool("read_now","read",{},lambda a,c:42)
    with measure("x","run_python") as rec:
        assert python_tool(lambda:[tool]).handler({"code":"result=read_now()"},call)["result"]==42
    assert rec["callbacks"][0]["phases"]["serialize"]["count"]==1
    agent=NS(service=s,_work_lock=threading.Lock(),_caller=lambda *a:NS(game_date="2200.01.01"))
    def get(role):return office_tools(agent,0,role)[0].handler
    script=dict(name="check",code="result=42",days=10)
    assert get("economy")(script,call)["revision"]==1
    assert get("economy")(script,call)["revision"]==2
    assert not get("military")({},call)
    assert get("economy")(dict(name="check",remove=True),call)["removed"]=="check"


def test_long_tool_history_compacts_instead_of_rolling_the_prefix(tmp_path):
    from iag.core.conversation_store import ConversationStore
    from iag.agent.tests.test_agent_loop import endpoint, call
    from iag.core.context_window import build_context_messages
    store = ConversationStore(tmp_path/"long.sqlite3", conversation_id="economy")
    store.append("user","Keep building on the capital.")
    previous = []
    changes = cuts = 0
    for i in range(36):
        messages,stats = build_context_messages(store,{},endpoint=endpoint(32768),request_options={},
            system_prompt="economy",tool_schemas=[],completion_fn=lambda *a,**k:dict(content="The treasury was reviewed."))
        changes += messages[:len(previous)] != previous
        cuts += stats["compacted_now"]
        assert stats["omitted_segments"] == 0
        previous = messages
        invocation = {**call("read_ledger"),"id":str(i)}
        store.append("assistant","",tool_calls=[invocation],metadata={"usage":{"prompt_tokens":20800,"completion_tokens":50}})
        store.append("tool",str(i)+"x"*7200,tool_name="read_ledger",tool_call_id=str(i))
    assert changes == cuts == 2


def test_compiled_fleet_declaration_excludes_previous_quote_evidence():
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient
    client = NativeRuntimeClient.__new__(NativeRuntimeClient)
    client._manifest_lock = threading.RLock()
    client._manifest = object()
    client._capabilities = Mock()
    first = client.compiled_manifest()
    assert client.describe_tools() is client._capabilities.manifest.return_value
    assert client.compiled_manifest() is first
    client._capabilities.manifest.assert_called_once_with(first)


def test_schedule_uses_first_run_and_only_saves_successful_programs(tmp_path):
    from iag.platform.office_tasks import programmable
    _, s, _ = rig(tmp_path)
    agent = NS(service=s, _work_lock=threading.Lock(), _caller=lambda *a:NS(game_date="2200.01.01"))
    routine = office_tools(agent, 0, "economy")[0]
    call = ToolCall("s","t","x","run_python",lambda:False)
    runner = programmable(python_tool(lambda:[]), routine)
    args = {"code":"result=3", "schedule":{"name":"ships","days":30}}
    assert runner.handler(args, call)["next"] == "2200.02.01"
    with pytest.raises(Exception, match="zero"):
        runner.handler(dict(args,code="result=3/0"), call)
    assert routine.handler({},call)["ships"]["revision"] == 1
    assert routine.handler({},call)["ships"]["last"]["ok"]


def test_busy_office_receives_alarm_once_and_retains_game_work():
    from iag.plugin.event import EventRouter, EventMessage
    turns = []
    router = EventRouter(("economy",),lambda role,batch: turns.append(batch) or len(turns)>1)
    bucket = router.buckets["economy"]
    bucket.push(EventMessage(event_name="your_own_reminder", source="platform"))
    bucket.push(EventMessage(event_name="select_event_option", source="game/events"))
    for _ in range(3):
        router.wake("economy")
    assert [len(turn) for turn in turns] == [2,2,1]
    assert turns[-1][0].source == "game/events"


def test_python_and_direct_economy_reads_have_the_same_treasury_and_colonies():
    from iag.platform.office_tasks import colony_work, economy_readback
    data = {"country":{"stockpile":{"minerals":324}, "monthly_balance":{"minerals":5}},
            "planets":[{"colony_id":4, "metrics":{"crime":23, "free_housing_raw":-170},
                        "planet_size":8, "districts":[{"type":"district_city","level":3}]}]}
    result = economy_readback(data)
    assert result["country"] == data["country"]
    assert result["stock"]["minerals"] == 324
    assert result["colonies"] == colony_work(data)["colonies"]
    assert result["colonies"][0]["crime"] == 23
    assert result["colonies"][0]["planet_size"] == 8
    assert result["colonies"][0]["districts"][0]["level"] == 3
    assert economy_readback({"read_status":"failed"}) == {"read_status":"failed"}


def test_model_gets_frontier_and_exact_failures_program_gets_whole_map():
    from iag.platform.office_brief import reply
    from iag.core.tool_timing import batch
    galaxy = {"systems":[{"system_id":i,"discovered":i==1,"owned":i==1} for i in (1,2,3)],
              "edges":[{"source":1,"target":2},{"source":2,"target":3}]}
    assert [s["system_id"] for s in reply("galaxy_map",galaxy)["systems"]] == [1,2]
    name = "economy_governance__inspect_native_instances"
    rejected = {"rejected":[{"reason":"No slot","target":2,"native_validation":{"trace":12}}]}
    assert reply(name,rejected)["rejected"] == [{"reason":"No slot","target":2}]
    token = batch.set({})
    try:
        assert reply("galaxy_map",galaxy) is galaxy
        assert reply(name,rejected)["rejected"][0]["native_validation"] == {"trace":12}
    finally:
        batch.reset(token)


def test_landed_colony_ship_has_a_destination_until_the_colony_opens():
    from iag.platform.office_tasks import colony_work
    world = {"country":{}, "planets":[{"planet_id":738,"colony_id":70,"is_colonizing":True}]}
    view = colony_work(world)
    assert view["colonizing"] == [{"planet_id":738,"colony_id":70}]
    assert view["colonies"] == []
    world["planets"][0]["is_colonizing"] = False
    view = colony_work(world)
    assert not view["colonizing"] and view["colonies"][0]["planet_id"] == 738


def test_old_board_text_stays_on_the_board_and_a_new_report_reaches_the_next_review():
    from iag.plugin.event import EventRouter, EventMessage
    turns = []
    router = EventRouter(("economy",),lambda role,batch: turns.append([e.event_id for e in batch]) or True)
    router.observe("llm_bulletin_board",[("economy","board/1/0/0","board_notice","Task")],"2200.01.01")
    router.wake("economy")
    router.buckets["economy"].push(EventMessage(event_id="build/5",event_name="build",source="game/construction"))
    router.wake("economy")
    assert len(router.buckets["economy"].bucket) == 2
    router.observe("llm_bulletin_board",[("economy","board/1/1/0","board_notice","Done")],"2200.01.02")
    router.wake("economy")
    assert turns == [["board/1/0/0"],["build/5"],["build/5","board/1/1/0"]]


def test_routine_reports_a_refused_order_even_if_program_catches_error():
    from iag.platform.office_tasks import routine_receipt
    def reject(args, call):
        raise ValueError("No deposit")
    tool = Tool("do_action","",{},reject)
    call = ToolCall("s","t","x","run_python",lambda:False)
    code = "try:\n do_action(action='build_mining_station')\nexcept Exception:\n result='skipped'"
    output = python_tool(lambda:[tool]).handler({"code":code},call)
    assert output["result"] == "skipped"
    assert routine_receipt(output)["review"] == ["build_mining_station"]


def test_recurring_colony_program_uses_the_same_action_with_positional_or_named_arguments():
    seen = []
    def submit(args, call):
        seen.append(args)
        return {"accepted":True,"run_id":"native"}
    t = Tool("do_action","",{},submit)
    call = ToolCall("s","t","x","run_python",lambda:False)
    code = """args={"colony_id":53,"district_type":"district_mining"}
do_action("build_district", args)
do_action(action="build_district", arguments=args)
do_action({"action":"build_district","arguments":args})"""
    out = python_tool(lambda:[t]).handler({"code":code},call)
    assert seen == [{"action":"build_district","arguments":{"colony_id":53,"district_type":"district_mining"}}]*3
    assert [o["status"] for o in out["orders"]] == ["accepted"]*3
