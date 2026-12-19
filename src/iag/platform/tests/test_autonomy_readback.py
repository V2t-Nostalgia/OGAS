"""Regression cases from the 2245 two-empire campaign."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from types import SimpleNamespace as NS

import pytest

from iag.agent.python_tool import ProgramTimeout, PythonJobs, python_tool
from iag.agent.session import ModelBinding, _session_binding
from iag.agent.tests.test_agent_loop import endpoint
from iag.agent.tools import Tool, ToolCall
from iag.platform.observation import ObservationSource
from iag.platform.office_tasks import reconcile_orders, record_run
from iag.platform.store import PlatformStore
from iag.platform.tests.test_shared_live_reading import Reader
from iag.stellaris.execution.live_world_reader import LiveWorldReader, _ReadMetrics
from iag.stellaris.execution.native_runtime import NativeRuntimeError


def test_stale_reference_isolated_without_one_pipe_call_per_object():
    calls = []
    def inspect(**kw):
        calls.append(kw["objects"])
        if ("CArmy", 31) in kw["objects"]:
            raise NativeRuntimeError("missing")
        return NS(elapsed_ns=1, game_date=42, next_index=None,
                  objects=[NS(native_type=k, reference=r, data_hex="61", sha256=None, total_bytes=1)
                           for k, r in kw["objects"]])
    reader = LiveWorldReader(NS(inspect_native_objects=inspect))
    catalog = NS(native_object_query_types=["CArmy"], native_object_query_max_bytes=512,
                 native_object_time_budget_us=4000, native_object_response_budget=20000)
    refs = [("CArmy", i) for i in range(128)]
    metrics = _ReadMetrics()
    result = reader._fetch_objects(catalog=catalog, country_id=0, world_identity=1, native_date=42,
                                  token="game", requests=refs, metrics=metrics)
    assert set(result) == set(refs) - {("CArmy", 31)}
    assert metrics.missing == [("CArmy", 31)] and len(calls) < 24


def test_live_lanes_overlap_and_old_results_cannot_cross_reload(tmp_path, monkeypatch):
    source = ObservationSource(tmp_path)
    reader = LiveWorldReader(NS())
    source.attach_live_reader(reader)
    gate = Barrier(2)
    hold = Event()
    def read(self, country=None, *, only=None):
        snap = Reader().read_world(country, only=only)
        if country is not None:
            gate.wait(timeout=3)
            if country == 15:
                assert self is not reader
                assert hold.wait(3)
        return snap
    monkeypatch.setattr(LiveWorldReader, "read_world", read)
    source.refresh_live()
    with ThreadPoolExecutor(2) as pool:
        player, managed = [pool.submit(source.refresh_live, n, only=frozenset({"economy"})) for n in (0, 15)]
        assert player.result().country_id == 0
        source.timeline += 1
        hold.set()
        assert managed.result() is None
    assert source.snapshot.country_id == 0


def test_timed_out_order_keeps_call_id_and_can_be_checked_after_return():
    jobs = PythonJobs()
    release = Event()
    submitted = []
    def slow(args, call):
        submitted.append(call.call_id)
        release.wait(3)
        return {"accepted": True, "run_id": "r"}
    tool = python_tool(lambda: [Tool("do_action", "", {}, slow)], seconds=.5, jobs=jobs)
    call = ToolCall("s", "turn", "outer", "run_python", lambda: False)
    try:
        with pytest.raises(ProgramTimeout) as caught:
            tool.handler({"code": "do_action('survey_system', {'fleet_id': 2})\ndo_action('survey_system', {})"}, call)
        job = caught.value.job
        assert jobs.jobs[job.id].status()["orders"][0]["status"] == "pending"
    finally:
        release.set()
    assert job.done.wait(3)
    assert submitted == ["outer-1"]
    assert job.status()["orders"][0]["run_id"] == "r"
    assert job.status()["state"] == "timed_out"


@pytest.mark.parametrize("confirmed", [True, False])
def test_save_settles_only_matching_order_and_reconciles_routine(tmp_path, confirmed):
    store = PlatformStore(tmp_path / "db")
    svc = NS(store=store, session_id="s", observations=NS(timeline=2))
    target = {"planet_id": 3632}
    request = NS(action_type="research_anomaly", arguments={"instance_id":"h"},
                 application_id="economy_governance", plan_id="plan", node_id="outer-1")
    result = dict(accepted=True, verified=False, run_id="r",
                  evidence=dict(offered_parameters=target, outcome_tier="accepted_unverified"))
    store.record_agent_receipt("s", 15, "economy", request, result, timeline=2)
    script = {}
    record_run(script, {"orders":[dict(action=request.action_type, status="accepted", target=target, run_id="r")]})
    assert store.agent_orders("s", 15, 2, "economy", pending=True)[0]["target"] == target
    store.settle_agent_save("s", 0, "r", True)
    assert not reconcile_orders(svc, 15, script)
    store.settle_agent_save("s", 15, "r", confirmed)
    store.settle_agent_save("s", 15, "r", not confirmed)
    assert not store.agent_orders("s", 15, 2, "economy", pending=True)
    assert not store.agent_orders("s", 15, 3, "economy")
    assert not store.agent_orders("s", 15, 2, "military")
    assert reconcile_orders(svc, 15, script)
    assert script["last"]["orders"][0]["status"] == ("verified" if confirmed else "unconfirmed")
    assert bool(script["problems"]) != confirmed
    assert not reconcile_orders(svc, 15, script)


def test_magpie_session_key_respects_overrides_and_conversation_boundaries():
    from pydantic import AnyHttpUrl
    ep = endpoint().model_copy(update=dict(model="devin/swe-2",base_url=AnyHttpUrl("http://127.0.0.1:55555")))
    def key(session, overrides):
        instance = _session_binding(ModelBinding(ep, {"request_body_overrides":overrides}), session)
        return instance.request_options["request_body_overrides"]["prompt_cache_key"]
    assert key("office-a", {}) == key("office-a", {}) != key("office-b", {})
    assert key("office-a", {"prompt_cache_key":"custom"}) == "custom"


def test_map_queries_reuse_only_the_programs_current_actor_snapshot():
    from iag.core.tool_timing import batch

    calls = []
    def project(country, root, *, presentation, snapshot, focus):
        calls.append((country, snapshot))
        return dict(domains={}, source="running_game", game_date="2233.01.01", snapshot_id="map"), snapshot

    service = NS(visible_snapshot=project)
    first, second = (NS(index=NS(optional_numeric_map=lambda key: {})) for _ in range(2))
    token = batch.set({"world":first})
    try:
        for _ in range(3):
            ObservationSource.galaxy_map(service, 0, snapshot=first)
        batch.get()["world"] = second
        ObservationSource.galaxy_map(service, 0, snapshot=second)
        ObservationSource.galaxy_map(service, 12, snapshot=second)
        batch.get().clear()
        ObservationSource.galaxy_map(service, 12, snapshot=second)
        assert len(calls) == 4
        assert calls[0][1] is first and calls[1][1] is second
        assert [c for c, _ in calls] == [0, 0, 12, 12]
    finally:
        batch.reset(token)


def test_positional_tool_aliases_keep_exact_mappings():
    def echo(args, call):
        return args
    tools = [Tool(n, "", {}, echo) for n in ("observe_empire", "fleet_plan")]
    command = "result = [fleet_plan('list'), observe_empire('diplomacy')]"
    call = ToolCall("s", "t", "c", "run_python", lambda: False)
    assert python_tool(lambda: tools).handler({"code":command}, call)["result"] == [
        {"op":"list"}, {"domain":"diplomacy"}]


def test_program_lists_only_the_current_offices_callable_tools():
    call = ToolCall("s", "t", "c", "run_python", lambda: False)
    tools = [Tool(name, "", {}, lambda args, call: None)
             for name in ("run_python", "observe_empire", "python_job", "fleet_plan")]
    program = python_tool(lambda: tools)
    assert program.handler({"code":"result = tool_names()"}, call)["result"] == ["fleet_plan", "observe_empire"]
    tools.pop()
    assert program.handler({"code":"result = tool_names()"}, call)["result"] == ["observe_empire"]


def test_routine_error_identifies_the_failing_line_in_the_ministers_program():
    call = ToolCall("s", "t", "c", "run_python", lambda: False)
    code = "envoy = {'location': None}\nresult = envoy.get('location', {}).get('assignment')"
    with pytest.raises(ValueError, match="AttributeError.*line 2.*envoy.get"):
        python_tool(lambda: []).handler({"code": code}, call)


def test_late_order_error_preserves_posted_receipts():
    from iag.agent.python_tool import PartialExecution
    def dispatch(args, call):
        if args["arguments"]["fleet_id"] == 2:
            raise ValueError("no alloys")
        return {"accepted": True, "verified": False, "run_id": "posted-1"}

    tools = [Tool("do_action", "", {}, dispatch)]
    call = ToolCall("s", "t", "c", "run_python", lambda: False)
    code = "for i in (1,2):\n    do_action(action='build_ship', arguments={'fleet_id': i})"
    with pytest.raises(PartialExecution, match="posted-1") as failure:
        python_tool(lambda: tools).handler({"code":code}, call)
    assert [o["status"] for o in failure.value.orders] == ["accepted", "error"]


def test_station_quotes_for_same_busy_ship_are_alternatives(tmp_path):
    from threading import Lock
    from unittest.mock import Mock
    from iag.core.tool_timing import assignments, batch
    from iag.platform.agents import PlatformAgents
    adapter = Mock()
    adapter.service.return_value._offer_action.side_effect = lambda handle: NS(
        target=NS(model_dump=lambda **kwargs: {"fleet_id":67,"system_id":int(handle)}))
    from iag.stellaris.state.state_index import WorldStateIndex
    world = NS(index=WorldStateIndex("fleet=\n{\n\t67=\n\t{\n\t\tcurrent_order={ id=1 }\n\t}\n}\n"))
    service = NS(session_id="s", agent_history=NS(scope=1), observations=NS(timeline=2, world=lambda _:world),
                 resolve_application=lambda *args:"economy_governance",
                 prepare_harness_action=lambda s,n,request:request,
                 native_ports=NS(adapters={"economy_governance":adapter}),store=PlatformStore(tmp_path/"s.db"))
    agent = PlatformAgents.__new__(PlatformAgents)
    agent.service, agent._dispatching, agent._dispatch_lock = service, set(), Lock()
    def dispatch(*args):
        batch.get().update(world=world)
        return dict(accepted=True, verified=False, run_id="station-1")
    agent._dispatch = Mock(side_effect=dispatch)
    def issue(action, handle):
        return agent._submit_action(12,"economy",action,{"instance_id":handle},
                                    ToolCall("s","turn",handle,"do_action",lambda:False))
    reading = batch.set({})
    reserved = assignments.set({})
    try:
        assert issue("build_research_station","220")["accepted"]
        held = issue("build_mining_station","551")
        assert held["held"] and held["previous_run_id"] == "station-1"
        agent._dispatch.assert_called_once()
        service.observations.world = lambda _: NS()
        batch.get().clear()
        assert issue("build_mining_station","598")["held"]
        agent._dispatch.assert_called_once()
        # The next program gets a fresh reservation set.
        assignments.set({})
        issue("build_mining_station","598")
        assert agent._dispatch.call_count == 2
    finally:
        assignments.reset(reserved)
        batch.reset(reading)
        service.store.close()


def test_plan_locked_order_returns_the_owner_without_aborting_a_patrol():
    from unittest.mock import Mock
    from iag.platform.agents import PlatformAgents
    adapter = Mock()
    adapter.service.return_value._offer_action.return_value.target.model_dump.return_value = {"fleet_id":68}
    plan = dict(state="active", controller="player", id="guard", revision=4, fleet_ids=[68])
    agent = PlatformAgents.__new__(PlatformAgents)
    agent.service = NS(session_id="s", agent_history=NS(scope=1), observations=NS(timeline=2),
                       resolve_application=lambda *args:"fleet_operations",
                       prepare_harness_action=lambda s,n,request:request,
                       native_ports=NS(adapters={"fleet_operations":adapter}),
                       fronts=NS(status=lambda _:{"guard":plan}), submit=Mock())
    result = agent._submit_action(12, "military", "upgrade_fleet", {"instance_id":"q"},
                                  ToolCall("s","turn","c","do_action",lambda:False))
    assert result["held"] and not result["accepted"]
    assert result["evidence"]["plan_id"] == "guard"
    agent.service.submit.assert_not_called()


def test_quoted_same_target_with_new_handle_keeps_the_pending_run(tmp_path):
    from threading import Lock
    from unittest.mock import Mock
    from iag.platform.agents import PlatformAgents
    target = {"fleet_id":1575,"system_id":385}
    adapter = Mock()
    adapter.service.return_value._offer_action.return_value.target.model_dump.return_value = target
    service = NS(session_id="s", agent_history=NS(scope=1), observations=NS(timeline=2),
                 resolve_application=lambda *args:"economy_governance",
                 prepare_harness_action=lambda s,n,request:request,
                 native_ports=NS(adapters={"economy_governance":adapter}),
                 store=PlatformStore(tmp_path / "db"),
                 submit=Mock(return_value={"accepted":True,"verified":False,"run_id":"run",
                                           "evidence":{"outcome_tier":"accepted_unverified","offered_parameters":target}}))
    agent = PlatformAgents.__new__(PlatformAgents)
    agent.service, agent._dispatching, agent._dispatch_lock = service, set(), Lock()
    def send(handle):
        return agent._submit_action(0,"economy","survey_system",{"instance_id":handle},
                                    ToolCall("s","turn",handle,"do_action",lambda:False))
    assert send("first")["accepted"]
    second = send("second")
    assert second["already_submitted"] and second["run_id"] == "run"
    service.submit.assert_called_once()


def test_cache_metrics_distinguish_missing_zero_and_hit(tmp_path):
    from iag.agent.tests.test_agent_loop import build
    responses = iter([None, 0, 150])
    def complete(endpoint, messages, **kwargs):
        cached = next(responses)
        return {"role":"assistant", "content":"OK", "usage":{} if cached is None else
                {"prompt_tokens":200, "prompt_tokens_details":{"cached_tokens":cached}}}
    session, events, _ = build(tmp_path, complete)
    for ask in ("a","b","c"):
        session.run_turn(ask)
    rows = [e for e in events.after(0)["events"] if e["type"] == "request.metrics"]
    assert [e["cache_status"] for e in rows] == ["unreported","zero_on_append","hit"]


def test_conditional_labels_require_one_matching_slot_and_current_availability():
    from iag.stellaris.execution.tests.test_player_event_choices import Choices, live, opt
    from iag.stellaris.execution.player_event_choices import match_runtime_choices
    class Rules(Choices):
        def event(self, key, locale):
            definition = super().event(key, locale)
            definition["options"][1].update(conditional_label=True, text_keys=["peace","alternate"])
            definition["options"][0]["conditional_label"] = self.ambiguous
            return definition
    rules = Rules()
    def check(ambiguous=False, available=True, role="diplomacy", key="first_contact.5.option."):
        rules.ambiguous = ambiguous
        return match_runtime_choices([live(159,"first_contact.5",opt(1,key,available))],country_id=0,
                                     rules=rules,role=role,categories=("first_contact",))[1]
    assert len(check()) == 1
    assert not check(ambiguous=True)
    assert not check(available=False)
    assert not check(role="military")
    assert not check(key="other.5.option.")

def test_external_pause_can_surround_a_live_advance_but_never_a_reload():
    import pytest
    from iag.applications.native_discovery import _same_frame, ConcurrentPost

    frame = dict(world_identity=4, world_generation=3, country_id=12, instance_id=20,
                 paused=True, pause_owned=False, game_date=100, post_invocations=6)
    current = {**frame, "game_date": 101}
    service = NS(_frame=lambda: current)
    _same_frame(service, frame)
    with pytest.raises(ValueError, match="date boundary"):
        _same_frame(service, frame, same_date=True)
    with pytest.raises(ValueError, match="date boundary"):
        _same_frame(service, {**frame, "pause_owned": True})
    with pytest.raises(ValueError, match="date boundary"):
        _same_frame(service, {**frame, "game_date": 102})
    with pytest.raises(ValueError, match="session boundary"):
        _same_frame(service, {**frame, "world_generation": 2})
    with pytest.raises(ConcurrentPost):
        _same_frame(service, {**frame, "post_invocations": 5})


def test_two_empires_receive_and_clear_only_their_own_alerts():
    from iag.platform.minister_work import alert_work, ALERT_WORK
    from iag.plugin.event import EventRouter
    def fresh():
        return EventRouter(("economy", "diplomacy", "supreme_leader", "military"), lambda *_: True)
    player, managed = fresh(), fresh()
    for _ in range(2):
        alert_work(player, ["alert_unlock_tradition"], "2232.12.01", {})
        alert_work(managed, list(ALERT_WORK), "2232.12.01", {74:["trait_a"]})
    assert [len(managed.buckets[r].bucket) for r in ("economy", "diplomacy", "supreme_leader", "military")] == [41,15,1,18]
    alert_work(managed, [], "2232.12.02", {})
    assert not any(b.bucket for b in managed.buckets.values())
    assert [e.event_name for e in player.buckets["economy"].bucket] == ["alert_unlock_tradition"]


@pytest.mark.parametrize("others", [
    [],  # ancrel.2001
    [{"available": False, "eligible": False}, {"available": False, "eligible": False}],
    [{"available": True, "eligible": True}],  # second option rejected by native validation
])
def test_only_valid_option_is_executed_without_a_minister_turn(tmp_path, monkeypatch, others):
    import json
    from threading import RLock
    from unittest.mock import Mock, call
    from iag.harness.calendar import GameDate
    from iag.platform import office_tasks as tasks
    from iag.platform.agents import PlatformAgents
    from iag.platform.minister_work import reconcile_choices, timed_events

    now = GameDate.parse("2232.12.01")
    config = NS(role=lambda _: NS(endpoint=NS(enabled=bool(others))))
    service = NS(session_id="s", observations=NS(timeline=1), agent_history=NS(scope="s"),
                 store=PlatformStore(tmp_path/"s.db"), require_scope=Mock(),
                 execution_config=lambda _:{"allowed_actions":[tasks.EVENT]}, _harness_config=lambda _:config)
    agent = PlatformAgents.__new__(PlatformAgents)
    agent.service, agent._routers, agent._work_lock, agent._tasks = service, {}, RLock(), set()
    agent.runtime = Mock()
    agent.runtime.state.return_value = {"running": False, "queued": False}
    agent._caller = Mock(return_value=NS(game_date=str(now)))
    router = agent._router(0)
    bucket = router.buckets["economy"]
    ident = "event/59/ancrel.2001"
    detail = json.dumps(dict(open_event_id=59, expire_date="2233.01.01"))
    reconcile_choices(router, "game/events", [("economy", ident, tasks.EVENT, detail)], str(now), complete=True)
    assert not router.advance(3)
    options = [*others, {"available": True, "eligible": True}]
    response = {"instances": [{"instance_id": "chosen"}],
                "event_window": {"events": [{"open_event_id": 59, "options": options}]}}
    invoke = Mock(side_effect=[response, {"accepted": True, "verified": True}])
    queued = []
    monkeypatch.setattr(tasks, "execute_task", lambda agent, key, fn: fn(invoke))
    monkeypatch.setattr(tasks, "launch", lambda agent, key, run: queued.append(run))
    tasks.schedule(agent, 0, router, now)
    assert len(queued) == 1
    assert not tasks.minister_items(service, 0, bucket.bucket)
    config.role = lambda _: NS(endpoint=NS(enabled=True))
    router.observe("game/alerts", [("economy", "research", "free_slot", "physics")], str(now))
    assert router.check() == ["economy"]
    assert [e["event_id"] for e in agent.runtime.submit.call_args.kwargs["metadata"]["events"]] == ["research"]
    queued[0]()
    assert invoke.call_args_list == [
        call(tasks.QUERY, {"action_type": tasks.EVENT, "filters": {"open_event_id": {"eq": 59}}, "limit": 16}),
        call("do_action", {"action": tasks.EVENT, "arguments": {"instance_id": "chosen"}})]
    assert not timed_events(tasks.minister_items(service, 0, bucket.bucket))
    assert agent.runtime.submit.call_count == 1
    from iag.platform.minister_work import settle_consumed
    settle_consumed(service, 0, router, set())
    reconcile_choices(router, "game/events", [], str(now), complete=True)
    assert [e.event_id for e in bucket.bucket] == ["research"]
    assert not router.check()
    service.store.close()


@pytest.mark.parametrize("window", [
    {"truncated": True},
    {"events": [{"open_event_id": 59, "options_truncated": True}]},
    {"events": [{"open_event_id": 59, "options": [{"available": True, "eligible": False}]}]},
])
def test_partial_or_player_reserved_choice_does_not_auto_post(window):
    from unittest.mock import Mock
    from iag.platform.office_tasks import resolve_popup
    invoke = Mock(return_value={"instances": [{"instance_id": "a"}], "event_window": window})
    assert resolve_popup(invoke, 59)["choices"] == []
    assert invoke.call_count == 1


def test_timed_choice_wakes_on_first_quote_and_changes_are_repriced(tmp_path, monkeypatch):
    import json
    from threading import RLock
    from unittest.mock import Mock
    from iag.platform import office_tasks as tasks
    from iag.harness.calendar import GameDate
    from iag.plugin.event import EventRouter

    config = NS(role=lambda _: NS(endpoint=NS(enabled=True)))
    service = NS(session_id="s", observations=NS(timeline=1), store=PlatformStore(tmp_path/"s.db"),
                 execution_config=lambda _:{"allowed_actions":[tasks.EVENT]}, _harness_config=lambda _:config)
    agent = NS(service=service, _tasks=set(), _work_lock=RLock(), _keep=Mock())
    wakes = []
    router = EventRouter(("economy",), lambda role, events:wakes.append(events) or True)
    now = GameDate.parse("2232.12.01")
    choices = [dict(instance_id=str(i), parameters={"option_index":i}, parameter_sources={}) for i in (0,1)]
    quote = Mock(return_value={"instances":choices})
    monkeypatch.setattr(tasks, "execute_task", lambda agent, key, fn:fn(quote))
    monkeypatch.setattr(tasks, "launch", lambda agent, key, run:run())
    ident = "event/49/paragon.40700"
    def observe(day):
        detail = json.dumps(dict(open_event_id=49, expire_date=day))
        router.observe("game/events", [("economy",ident,tasks.EVENT,detail)], str(now))
    observe("2233.02.09")
    tasks.schedule(agent, 0, router, now)
    assert len(wakes) == 1 and tasks.quoted_choice(wakes[0][0])
    tasks.schedule(agent, 0, router, now.add_days(20))
    assert quote.call_count == 1
    observe("2233.02.12")
    tasks.schedule(agent, 0, router, now.add_days(21))
    assert quote.call_count == len(wakes) == 2
    service.store.close()


def test_country_alerts_are_routed_once_and_retired_by_their_own_observation():
    from iag.platform.minister_work import ALERT_WORK, alert_work
    from iag.plugin.event import EventRouter
    from iag.stellaris.execution.topbar_alerts import ALERT_DEPARTMENTS

    assert len(ALERT_DEPARTMENTS) == 74
    assert ALERT_WORK.keys() == ALERT_DEPARTMENTS.keys()
    offices = ("economy", "military", "diplomacy", "supreme_leader")
    router = EventRouter(offices, lambda *_: True)
    for day in ("2232.12.01", "2232.12.02"):
        alert_work(router, list(ALERT_DEPARTMENTS), day, {})
        assert [len(router.buckets[r].bucket) for r in offices] == [41, 18, 15, 1]
        for role in offices[:3]:
            for event in router.buckets[role].bucket:
                assert event.detail == ALERT_WORK[event.event_name]
                assert ALERT_DEPARTMENTS[event.event_name] == role
    alert_work(router, ["alert_mia", "alert_espionage_event"], "2232.12.03", {})
    assert [len(router.buckets[r].bucket) for r in offices] == [0, 1, 1, 0]
    assert router.buckets["military"].bucket[0].event_name == "alert_mia"
    alert_work(router, [], "2232.12.04", {})
    assert not any(bucket.bucket for bucket in router.buckets.values())


def test_timed_events_and_alert_handoff_stay_in_the_right_bucket():
    import json
    from iag.platform.minister_work import alert_work, event_priority, timed_events
    from iag.plugin.event import EventRouter
    router = EventRouter(("economy","diplomacy","supreme_leader"), lambda *_: True)
    today = "2232.12.01"
    alert_work(router, ["alert_unlock_tradition", "alert_assign_advocate",
                        "alert_unspent_leader_trait_points"], today, {7:["trait_a"]})
    assert len(router.buckets["diplomacy"].bucket) == 1
    assert len(router.buckets["supreme_leader"].bucket) == 1
    bucket = router.buckets["economy"]
    assert "trait_a" in bucket.bucket[1].detail
    router.observe("game/events", [
        ("economy", "event/1/a", "choice", json.dumps(dict(expire_date="2233.05.01"))),
        ("economy", "event/2/b", "choice", json.dumps(dict(expire_date="2233.02.09")))], today)
    rows = sorted(bucket.bucket, key=event_priority)
    assert [v["id"] for v in timed_events(rows)] == ["event/2/b", "event/1/a"]
    alert_work(router, [], today, {})
    assert not router.buckets["supreme_leader"].bucket and len(bucket.bucket) == 2


def test_routine_holds_only_repeated_matching_pre_post_denials():
    from iag.platform.office_tasks import order_key, routine_receipt
    from iag.agent.tools import Tool, ToolCall
    from iag.agent.python_tool import python_tool
    script = {}
    target = {"proposal":"embassy","target_country_id":9}
    key = order_key("propose_diplomatic_action", target)
    def post(_, call):
        return {"run_id":call.call_id, "accepted":False, "verified":False, "error":"no reverse relation",
                "evidence":{"offered_parameters":target,"outcome_tier":"rejected_before_post"}}
    runner = python_tool(lambda:[Tool("do_action","",{},post)])
    for i in (1,2):
        result = runner.handler({"code":"do_action(action='propose_diplomatic_action',arguments={'instance_id':'x'})"},
                                ToolCall("s","turn",str(i),"run_python",lambda:False))
        receipt = routine_receipt(result)
        assert receipt["orders"][0]["status"] == "rejected_before_post"
        record_run(script, receipt)
        record_run(script, receipt)
        assert script["rejections"][key]["count"] == i
    record_run(script, {"orders":[dict(action="propose_diplomatic_action", target={"target_country_id":8},
                                         status="accepted")]})
    assert script["rejections"][key]["count"] == 2
    record_run(script, {"orders":[dict(action="propose_diplomatic_action", target=target, status="verified")]})
    assert not script["rejections"]


def test_idle_fleet_retires_previous_target_only_after_new_evidence(tmp_path):
    store = PlatformStore(tmp_path / "orders")
    target = {"fleet_id":1, "system_id":28}
    request = NS(action_type="survey_system",arguments={"instance_id":"orig"},
                 application_id="economy_governance",plan_id="old",node_id="x")
    result = dict(run_id="old",accepted=True,verified=False,
                  evidence=dict(instance_id="orig",outcome_tier="accepted_unverified",offered_parameters=target))
    store.record_agent_receipt("s",0,"economy",request,result,timeline=2)
    assert not store.retire_idle_order("agent-s-0-old", 3, "2226.09.15")
    assert store.agent_orders("s",0,2,"economy",pending=True)
    assert store.retire_idle_order("agent-s-0-old", 2, "2226.09.15")
    assert not store.agent_orders("s",0,2,"economy",pending=True)
    assert store.execution("agent-s-0-old")["result"]["accepted"] is True


def test_query_joins_inflight_reader_but_post_witness_cannot(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time
    from iag.platform.observation import ObservationSource
    entered, release = Event(), Event()
    calls=[]
    def read(country, only):
        calls.append(only)
        if len(calls)==1:
            entered.set()
            assert release.wait(3)
        return NS(country_id=0, game_date="2232.12.01", willpower_recorded=False)
    source = ObservationSource(tmp_path)
    source.attach_live_reader(NS(read_world=read))
    domains = frozenset({"military","economy"})
    with ThreadPoolExecutor(max_workers=3) as pool:
        owner = pool.submit(source.refresh_live,0,only=domains)
        assert entered.wait(3)
        posted = time.monotonic()
        join = pool.submit(source.refresh_live,0,only=frozenset({"ships"}),share=True)
        for _ in range(200):
            if any("ships" in pending for pending in source._pending_reads.values()):
                break
            time.sleep(.005)
        release.set()
        assert owner.result() is join.result()
        assert "ships" in source.program_domains(0, posted)
        assert "ships" not in source.program_domains(0, posted, after_post=True)
        assert source.refresh_live(0,only=domains) is not owner.result()
        assert "ships" in source.program_domains(0, posted, after_post=True)
    assert len(calls)==2

def test_routine_uses_only_current_actor_tick_and_discards_it_after_dispatch():
    from iag.core.tool_timing import assignments, batch
    from iag.platform.office_tasks import ROUTINE_TICK
    from iag.platform.service import PlatformTools

    queries = []
    today = "2233.01.15"
    snapshot = NS(country_id=12, game_date=today, domain_timestamps={
        "military": dict(status="read", game_date=today),
        "economy": dict(status="read", game_date="2232.12.15")})
    obs = NS(world=lambda country: snapshot, timeline=2, live_active=lambda: True)
    service = NS(observations=obs, read_now=lambda c, ds, share: queries.append((c, ds)))
    tools = PlatformTools(service)
    reading = batch.set({})
    reserved = assignments.set({})
    tick = ROUTINE_TICK.set(("s",12,2,today))
    try:
        assert tools.read_for_query("s", 12, {"ships", "economy"}) is snapshot
        assert tools.read_for_query("s", 12, {"own_fleets"}) is snapshot
        assert queries == [(12, {"economy"})]
        batch.get().clear()
        tools.read_for_query("s", 12, {"ships"})
        assert queries[-1] == (12, {"ships"})
        ROUTINE_TICK.set(("s",12,2,today))
        tools.read_for_query("s", 0, {"military"})
        assert queries[-1] == (0, {"military"})
    finally:
        ROUTINE_TICK.reset(tick)
        assignments.reset(reserved)
        batch.reset(reading)


def test_pending_survey_needs_fresh_idle_fleet_before_replacement(tmp_path):
    from iag.platform.agents import PlatformAgents
    from iag.stellaris.execution.tests.test_expansion_slice import SaveRows, saved_fleet, SCIENCE_SHIP_CLASS
    store = PlatformStore(tmp_path / "orders")
    target = {"fleet_id": 1, "system_id": 28}
    request = NS(action_type="survey_system", arguments={"instance_id": "orig"},
                 application_id="economy_governance", plan_id="old", node_id="x")
    evidence = dict(instance_id="orig", outcome_tier="accepted_unverified", offered_parameters=target,
                    native_result={"evidence":{"backend_evidence":{"execution_receipt":{
                        "posted_save_game_date": "2215.09.13"}}}})
    store.record_agent_receipt("s", 0, "economy", request,
                               dict(run_id="old", accepted=True, verified=False, evidence=evidence), timeline=2)
    order, = store.agent_orders("s", 0, 2, "economy", pending=True)
    snap = NS(country_id=0, game_date="2226.09.15", index=SaveRows(busy=(1,)),
              domain_timestamps={"ships":{"status":"read"}},
              fleet_profile=lambda owner: {"fleets":[saved_fleet(1, SCIENCE_SHIP_CLASS)]})
    obs = NS(live_active=lambda: True, refresh_live=lambda actor, only: snap, timeline=2)
    agent = NS(service=NS(store=store, session_id="s", observations=obs))
    def retire():
        return PlatformAgents._retire_idle_order(agent, "s", 0, 2, order, request)
    assert not retire()
    request.arguments = {"instance_id": "new"}
    assert not retire()
    snap.index = SaveRows()
    snap.domain_timestamps["ships"]["status"] = "partial"
    assert not retire()
    snap.domain_timestamps["ships"]["status"] = "read"
    assert retire()
    assert not store.agent_orders("s", 0, 2, "economy", pending=True)

def test_routine_separates_missing_candidates_native_denials_and_execution():
    from iag.harness.native import TargetNotOffered
    from iag.stellaris.execution.capability_provider import NativeRuleRejected
    from iag.platform.office_tasks import routine_receipt

    def attempt(arguments, call):
        if arguments["action"] == "build_mining_station":
            raise TargetNotOffered("no_free_surveyed_deposit_for_station")
        if arguments["action"] == "survey_system":
            raise NativeRuleRejected("closed borders")
        return dict(accepted=True, verified=False, run_id="only-post")

    code = """for name in ['build_mining_station', 'survey_system', 'activate_tradition']:
    try:
        do_action(action=name, arguments={})
    except ValueError:
        pass"""
    run = python_tool(lambda: [Tool("do_action", "", {}, attempt)])
    receipt = routine_receipt(run.handler({"code":code}, ToolCall("s","t","id","run_python",lambda:False)))
    assert receipt["ok"] is True
    assert receipt["order_counts"] == {"not_offered":1, "rule_not_satisfied":1, "accepted":1}
    assert receipt["review"] == ["build_mining_station", "survey_system"]
    assert [r.get("run_id") for r in receipt["orders"]] == [None, None, "only-post"]
