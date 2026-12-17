from dataclasses import replace
from types import SimpleNamespace as NS
import threading

import pytest

from iag.agent.python_tool import python_tool
from iag.agent.tools import Tool, ToolCall
from iag.harness.calendar import GameDate
from iag.platform.office_tasks import office_tools, schedule
from iag.platform.store import PlatformStore
from iag.plugin import Caller, EventRouter
from iag.plugin.host import PluginHost
from iag.rules.saved_expansion import SavedExpansionCandidates
from pathlib import Path


def cabinet(tmp_path):
    root = Path(__file__).resolve().parents[4] / "plugins"
    host = PluginHost([root], data_dir=tmp_path, emit=None)
    host.load()
    assert not host.errors
    plugin = next(p for p in host.active() if p.name == "cabinet_orders")
    def invoke(caller, op, **args):
        tool = next(t for t in host.tools(caller) if t.name == "cabinet_order")
        return tool.handler(dict(operation=op, **args), None)
    return plugin, invoke


def test_order_to_busy_office_survives_restart_and_requires_leader_acceptance(tmp_path):
    plugin, invoke = cabinet(tmp_path)
    lead = Caller(0, "supreme_leader", "Earth", "2216.01.01", "s", 5)
    economy = replace(lead, role="economy")
    task = dict(to="economy", text="Inspect idle vessels and report their orders.")
    assert invoke(lead, "issue", **task)["id"] == 1
    assert invoke(lead, "issue", **task)["id"] == 1
    with pytest.raises(PermissionError):
        invoke(economy, "issue", **task)
    with pytest.raises(ValueError):
        invoke(lead, "accept", id=1)
    for other in (replace(lead, country_id=15), replace(lead, timeline=6),
                  replace(lead, campaign="different"), replace(economy, role="military")):
        assert invoke(other, "list") == []
        with pytest.raises(ValueError):
            invoke(other, "report", id=1, text="claimed")
    plugin, invoke = cabinet(tmp_path)
    calls = []
    router = EventRouter(("supreme_leader","economy"), lambda role,batch: calls.append(role) or len(calls)>1)
    def tick():
        router.observe(plugin.name, list(plugin.pending_work(lead)), lead.game_date)
        return router.check()
    assert tick() == []
    assert tick() == ["economy"]
    assert tick() == []
    invoke(economy, "blocked", id=1, text="No available ship")
    assert tick() == ["supreme_leader"]
    assert not router.buckets["economy"].bucket
    with pytest.raises(ValueError):
        invoke(lead, "accept", id=1)
    invoke(lead, "return", id=1, text="Review fleet 482")
    assert tick() == ["economy"]
    invoke(economy, "report", id=1, text="482 surveying, order 123")
    assert tick() == ["supreme_leader"]
    with pytest.raises(ValueError):
        invoke(economy, "accept", id=1)
    assert invoke(lead, "accept", id=1)["state"] == "accepted"
    assert tick() == []
    assert not any(b.bucket for b in router.buckets.values())
    assert len(invoke(lead, "list", id=1)["history"]) == 5
    assert invoke(lead, "issue", **task)["id"] == 2
    assert invoke(lead, "cancel", id=2, text="Recall")["state"] == "cancelled"
    assert tick() == []


def test_partial_failure_wakes_owner_and_replacement_clears_old_work(tmp_path, monkeypatch):
    from iag.platform import office_tasks
    monkeypatch.setattr(office_tasks, "launch", lambda agent,key,fn: fn())
    s = NS(session_id="s", observations=NS(timeline=5), store=PlatformStore(tmp_path/"test.db"),
           settings=lambda: {"autonomy_enabled": True}, require_scope=lambda *_: None, _harness_config=lambda _: NS(role=lambda _: NS(endpoint=NS(enabled=True))))
    agent = NS(service=s, _work_lock=threading.RLock(), _tasks=set(),
               _caller=lambda *a:NS(game_date="2200.01.01"), key=lambda *_:"s")
    def submit(args, call):
        if args["action"] == "survey_system":
            raise ValueError("survey_target_outside_current_intelligence")
        return {"accepted":True, "run_id":"play-1"}
    agent._tools = lambda *_: [python_tool(lambda: [Tool("do_action","",{},submit)])]
    routine = office_tools(agent,0,"economy")[0].handler
    call = ToolCall("s","t","x","routine",lambda:False)
    code = """try:
 do_action("survey_system", {"fleet_id": 482, "system_id": 168})
except Exception:
 pass
do_action("build_mining_station", {"fleet_id": 515, "system_id": 471})"""
    routine(dict(name="ships",code=code,days=90),call)
    turns = []
    router = EventRouter(("economy",),lambda role,batch: turns.append(batch) or True)
    def tick():
        schedule(agent,0,router,GameDate.parse("2200.01.01"))
        return router.check()
    tick()
    assert tick() == ["economy"]
    assert tick() == []
    assert len(turns)==1 and "168" in turns[0][0].detail
    last = routine({"name":"ships"}, call)["last"]
    assert last["ok"] and last["review"] == ["survey_system"]
    assert last["orders"][0]["error"] == "survey_target_outside_current_intelligence"
    assert last["orders"][1]["run_id"] == "play-1"
    routine(dict(name="ships", code="result=42", days=10),call)
    assert tick() == []
    assert not router.buckets["economy"].bucket
    revised = routine({"name":"ships"},call)
    assert revised["revision"] == 2 and "42" in revised["last"]["result"]


def test_unknown_frontier_and_unstaffed_ship_have_distinct_observation_reasons():
    saved = SavedExpansionCandidates.__new__(SavedExpansionCandidates)
    saved.idle = [{"fleet_id":482,"ship_class":"shipclass_science_ship"}]
    saved.unstaffed = [482]
    saved.systems = {168:{"system_id":168}}
    saved.known = set()
    target = {"fleet_id":482,"system_id":168}
    assert saved.missing_target("survey_system", target) == "science_ship_needs_scientist"
    saved.unstaffed.clear()
    assert saved.missing_target("survey_system", target) == "survey_target_outside_current_intelligence"


def test_idle_and_unrelated_success_do_not_erase_a_failed_survey():
    from iag.platform.office_tasks import record_run, routine_receipt
    script = {}
    record_run(script, routine_receipt({"orders":[dict(action="survey_system", status="error",
                                                        error="unknown system", target={"system_id":168})]}))
    record_run(script, routine_receipt({"result":"idle"}))
    record_run(script, routine_receipt({"orders":[dict(action="build_mining_station", status="accepted")]}))
    assert script["problems"]["survey_system"]["target"]["system_id"] == 168
    record_run(script, routine_receipt({"orders":[dict(action="survey_system",status="accepted")]}))
    assert not script["problems"]
