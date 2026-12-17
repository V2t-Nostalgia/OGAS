"""Exercise automatic turns through the existing isolated desktop product fixture."""
import json
import threading
import time
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from apps.desktop.tests.acceptance.simulation import START, TARGETS, UUID_A, save
from iag.harness.contracts import AgentRole, HarnessAction, PlanTask, StructuredPlan
from iag.harness.calendar import GameDate
from iag.platform.automatic_planning import PLANNING, PlanningBatch, SavedTargets
from iag.platform.automatic_turn import binding_identity, saving_or_month_boundary
from iag.platform.tests.test_desktop_execution import desktop_backend, grant, launch, signed_in
from iag.platform.tests.test_launch import install


class PauseRuntime:
    def __init__(self, runtime):
        self.runtime = runtime
        self.permitted = self.owned = False
        self.calls = []
        self.refuse_resume = None
        self.pause_outcome = "confirmed"
        self.locked = False

    def __call__(self, endpoint, session, operation):
        self.calls.append(operation)
        runtime = self.runtime
        assert runtime.binds == [session["token"]]
        if not runtime.guard["write_allowed"]:
            return "rejected", "multiplayer_locked", {}
        if operation in {"grant", "revoke"}:
            self.permitted = operation == "grant"
        elif operation == "pause":
            assert self.permitted
            if runtime.paused:
                return "rejected", "already_paused_not_by_ogas", {}
            if self.pause_outcome != "rejected":
                runtime.paused = self.owned = True
            else:
                return "rejected", "pause_locked", {}
        elif operation == "resume":
            assert self.permitted
            if self.refuse_resume:
                self.owned = False
                return "rejected", self.refuse_resume, {}
            assert self.owned
            runtime.paused = self.owned = False
        return (self.pause_outcome if operation == "pause" else "confirmed"), operation, {
            "schema": "ogas.pause_control.v1", "paused": runtime.paused,
            "permitted": self.permitted, "ogas_pause_owned": self.owned, "pause_locked": self.locked,
            "paused_by": "ogas" if self.owned else "other" if runtime.paused else "none",
        }


def establish(f, *, actions=("start_research", "move_fleet"), enabled=True):
    pause = f.service.automatic_turn
    pause.available = True
    native = pause.transport = PauseRuntime(f.runtime)
    launch(f)
    scope = signed_in(f)
    advance(f, 0, name="pacing-initial.sav")
    for action in actions:
        grant(f, scope, action)
    f.runtime.paused = True
    tick = f.call("tick", {"run_models": False})
    assert f.runtime.binds
    for job in tick["jobs"]:
        from iag.platform.tests.test_read_only_planning import wait_job
        wait_job(f.call, {"job": job})
    current = f.call("status")["session"]["desktop_execution"]["automatic_pause"]
    assert current["enabled"] is False
    scope = {**scope, "campaign_id": current["campaign_id"]}
    f.call("bridge/automatic-pause", {**scope, "enabled": enabled})
    f.call("settings", {"autonomy_enabled": True})
    f.runtime.paused = False
    return scope, native


def advance(f, days, *, research=False, build=False, name=None):
    f.runtime.date = str(GameDate.parse(f.runtime.date).add_days(days))
    path = save(f.root, name or (f.runtime.date + ".sav"), f.runtime.date, research=research, build=build)
    with ZipFile(path) as archive:
        meta = archive.read("meta")
        text = archive.read("gamestate").decode()
    text = text.replace(f'galaxy={{ name="{UUID_A}" template="medium" }}',
                        f'galaxy=\n{{\n name="{UUID_A}"\n template="medium"\n}}')
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", text)
    return path


def ready_fixture(f, monkeypatch, *, actions=("start_research", "move_fleet")):
    _, native = establish(f, actions=actions)
    service = f.service
    research_entered, military_entered, research_release, military_release = (threading.Event() for _ in range(4))
    completed_query = []
    original = service.native_ports.prepare_action

    def prepare(session, country, request):
        if request.arguments != TARGETS.get(request.action_type):
            return original(session, country, request)
        assert f.runtime.paused
        offer = service.native_ports.adapters[request.application_id].service(session, country).query(request.action_type)
        completed_query.append(request.action_type)
        return request.model_copy(update={"arguments": {"instance_id": offer["instances"][0]["instance_id"]}})

    def completion(endpoint, messages, **_):
        view = PLANNING.get()
        assert view is not None
        action, = view.actions
        if action == "start_research":
            research_entered.set()
            assert research_release.wait(10)
        elif action == "move_fleet":
            military_entered.set()
            assert military_release.wait(10)
        text = "\n".join(str(row.get("content", "")) for row in messages)
        role = "military" if action == "move_fleet" else "economy"
        if "Form a concise department brief" in text:
            return {"content": json.dumps({"domain": role, "brief": "Review",
                                            "priorities": [], "constraints": []})}
        name = ("fleet_operations" if role == "military" else "economy_governance") + "__inspect_saved_targets"
        reply = next((row for row in reversed(messages) if row["role"] == "tool" and row.get("name") == name), None)
        if reply is None:
            return {"tool_calls": [{"id": "saved", "type": "function", "function": {
                "name": name, "arguments": json.dumps({"action_type": action})}}]}
        handle = json.loads(reply["content"])["result"]["instances"][0]["instance_id"]
        return {"content": json.dumps({"title": "Plan", "objective": "Apply the checked target", "tasks": [{
            "node_id": "task", "title": "Task", "objective": "Select the saved target", "due": "immediate",
            "action": {"action_type": action, "target_id": handle, "arguments": {"instance_id": handle}}}]})}

    monkeypatch.setattr(service, "rules", lambda: None)
    monkeypatch.setattr(service, "_automatic_turn_roles", lambda country: frozenset(
        AgentRole.MILITARY if action == "move_fleet" else AgentRole.ECONOMY for action in actions))
    monkeypatch.setattr(SavedTargets, "targets", lambda self, action: [TARGETS[action]])
    monkeypatch.setattr(service.native_ports, "prepare_action", prepare)
    service.completion_fn = completion
    return native, completed_query, (research_entered, military_entered), (research_release, military_release)


def next_window(service, *, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = service.tick()
        if "window" in result or result["state"] in {"pause_rejected", "pause_unconfirmed"}:
            return result
        time.sleep(.02)
    raise AssertionError([row["payload"] for row in service.store.events_after(service.session_id, (0,))
                          if row["kind"] == "automatic_review"])


def test_month_start_pause_keeps_ready_work_for_two_owned_windows(desktop_backend, monkeypatch):
    f = desktop_backend
    scope, native = establish(f, actions=("start_research",))
    service = f.service
    controller = service.automatic_turn
    f.call("bridge/automatic-pause", {**scope, "minimum_game_days": 240})
    endpoint, session = controller.context(0)
    controller.batch = PlanningBatch(
        "monthly-regression", controller.scope(0), service.session_id, 0,
        service.visible(0), None, time.monotonic() + 30, binding_identity(endpoint, session), ())
    monkeypatch.setattr(service, "_automatic_ready", lambda batch: [{"role": "economy"}])
    monkeypatch.setattr(controller, "_research_tick", lambda *_args, **_kw: ())
    dispatched = []

    def dispatch(*_args):
        assert f.runtime.paused and native.owned
        dispatched.append(f.runtime.date)
        return {}

    monkeypatch.setattr(service, "_dispatch_automatic_review", dispatch)
    first_of_month = GameDate.parse(f.runtime.date).add_months(1)
    first_of_month = GameDate(first_of_month.year, first_of_month.month, 1)
    advance(f, GameDate.parse(f.runtime.date).days_until(first_of_month))
    f.runtime.paused = True
    assert service.tick()["state"] == "automatic_waiting_for_save"
    assert not dispatched and "pause" not in native.calls
    assert not controller.measure(controller.scope(0)).get("pause_date")
    assert not controller.status(0, paused=True)["external_pause"]
    assert controller.status(0, paused=True)["save_guard"] == {
        "source": "month_boundary", "save_in_progress": None, "waiting": True,
    }
    assert controller.batch.id == "monthly-regression"

    f.runtime.paused = False
    advance(f, 1)
    first = next_window(service)["window"]
    assert first["phase"] == "resumed"
    advance(f, 239)
    assert service.tick()["state"] == "automatic_planning"
    advance(f, 1)
    second = next_window(service)["window"]
    assert second["phase"] == "resumed"
    assert len(dispatched) == 2
    assert GameDate.parse(first["game_date"]).days_until(GameDate.parse(second["game_date"])) == 240


def test_save_signal_and_event_evidence_take_precedence_over_month_boundary():
    state = {"paused": True, "paused_by": "other"}
    assert saving_or_month_boundary(state, "2389.09.01")
    assert not saving_or_month_boundary(state, "2389.09.02")
    assert not saving_or_month_boundary(state, "2389.09.01", {"source": "event_popup"})
    assert not saving_or_month_boundary({**state, "save_in_progress": False}, "2389.09.01")
    assert saving_or_month_boundary({**state, "save_in_progress": True}, "2389.09.02")
    assert saving_or_month_boundary({**state, "save_in_progress": None}, "2389.09.02", {"source": "event_popup"})


def test_bound_save_guard_holds_ready_work_and_projects_source(desktop_backend, monkeypatch):
    f = desktop_backend
    scope, native = establish(f, actions=("start_research",))
    service = f.service
    controller = service.automatic_turn
    endpoint, session = controller.context(0)
    controller.batch = PlanningBatch(
        "save-guard", controller.scope(0), service.session_id, 0,
        service.visible(0), None, time.monotonic() + 30, binding_identity(endpoint, session), ())
    monkeypatch.setattr(service, "_automatic_ready", lambda batch: [{"role": "economy"}])
    monkeypatch.setattr(controller, "_research_tick", lambda *_args, **_kw: ())
    saving = True

    def transport(endpoint, session, operation):
        outcome, reason, state = native(endpoint, session, operation)
        return outcome, reason, {**state, "save_in_progress": saving}

    monkeypatch.setattr(controller, "transport", transport)
    f.runtime.paused = True
    advance(f, 5)
    for saving in (True, None):
        assert service.tick()["state"] == "automatic_waiting_for_save"
        assert controller.status(0, paused=True)["save_guard"] == {
            "source": "runtime", "save_in_progress": saving, "waiting": True,
        }
        assert controller.status(0, paused=True)["external_pause"] is None
        assert controller.batch.id == "save-guard"
        assert not controller.measure(controller.scope(0)).get("pause_date")
    assert "pause" not in native.calls
    assert [row["payload"]["save_in_progress"] for row in service.store.events_after(service.session_id, (0,))
            if row["kind"] == "automatic_save_guard"][-2:] == [True, None]
    f.call("bridge/automatic-pause", {**scope, "enabled": False})
    assert controller.status(0, paused=True)["save_guard"] is None


def test_byoa_window_feed_tracks_confirmed_player_and_automatic_windows(desktop_backend, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    f = desktop_backend
    native, _, entered, release_model = ready_fixture(f, monkeypatch, actions=("start_research",))
    service = f.service
    issued = f.call("byoa/tokens", {"country_id": 0, "profile": "empire_read",
                                    "mode": "empire_governor", "label": "window test"}, status=201)
    authorization = "Bearer " + issued["bearer"]

    def external(endpoint):
        return service.byoa.external("GET", endpoint, authorization, {}, lambda: {})

    f.runtime.paused = True
    service._poll_session()
    player = external("window")
    assert player["open"] and player["source"] == "player" and not player["submission_enabled"]
    service._poll_session()
    assert external("window") == player
    f.runtime.paused = False
    assert not external("window")["open"]
    assert service.tick()["state"] == "automatic_planning"
    assert entered[0].wait(5)

    dispatch_entered, release_window = threading.Event(), threading.Event()

    def dispatch_stub(*args):
        dispatch_entered.set()
        assert release_window.wait(8)
        return {}

    monkeypatch.setattr(service, "_dispatch_automatic_review", dispatch_stub)
    release_model[0].set()
    with ThreadPoolExecutor(max_workers=1) as worker:
        result = worker.submit(next_window, service)
        try:
            assert dispatch_entered.wait(8)
            automatic = external("window")
            assert automatic["open"] and automatic["source"] == "ogas"
            assert automatic["window_seq"] > player["window_seq"]
        finally:
            release_window.set()
        assert result.result(timeout=10)["window"]["phase"] == "resumed"
    assert not external("window")["open"]
    events = external("events")["events"]
    assert [(row["type"], row["window_seq"]) for row in events[-4:]] == [
        ("window_opened", player["window_seq"]), ("window_closed", player["window_seq"]),
        ("window_opened", automatic["window_seq"]), ("window_closed", automatic["window_seq"]),
    ]
    assert native.calls.count("pause") == native.calls.count("resume") == 1
    assert f.runtime.posts == []


@pytest.mark.parametrize("stale, delay", [(False, False), (True, False), (False, True)])
def test_preselected_research_uses_first_live_empty_window(desktop_backend, monkeypatch, stale, delay):
    from types import SimpleNamespace
    from iag.platform import automatic_turn

    f = desktop_backend
    native, _, _, _ = ready_fixture(f, monkeypatch, actions=("start_research",))
    service = f.service
    turn = service.automatic_turn
    observed = service.observations.snapshot.identity.sha256
    research = [{"area": 0, "technology": "tech_incumbent"}]
    original_status = f.runtime.research_session
    requests = []

    def status(**kwargs):
        response = original_status(**kwargs)
        if kwargs["operation"] == "status":
            response.target_echo = json.dumps({**json.loads(response.target_echo), "authorized": True,
                                               "research_state": research})
        return response

    def review(batch, roles):
        assert roles == {AgentRole.ECONOMY}
        requests.append(batch.refill_for)
        if batch.refill_for[1] is None:
            assert batch.discarded_research == TARGETS["start_research"]["technology_id"]
            return
        action = HarnessAction(action_type="start_research", application_id="economy_governance",
                               arguments={"automatic_batch": batch.id, "automatic_research_refill": True,
                                          "automatic_target": TARGETS["start_research"]})
        batch.plans[AgentRole.ECONOMY] = StructuredPlan(
            plan_id=batch.id, role=AgentRole.ECONOMY, title="Refill", objective="Select the next technology",
            tasks=[PlanTask(node_id="refill", title="Next project", action=action, due="immediate")])

    monkeypatch.setattr(f.runtime, "research_session", status)
    monkeypatch.setattr(automatic_turn, "research_samples", lambda _: {"physics": ("tech_incumbent", 900)})
    monkeypatch.setattr(automatic_turn, "refill_forecast", lambda *_: 45)
    monkeypatch.setattr(service, "rules", lambda: SimpleNamespace())
    monkeypatch.setattr(service, "_start_automatic_reviews", review)
    monkeypatch.setattr(service, "_automatic_turn_roles", lambda _: frozenset())
    if stale:
        def invalid(*_):
            raise ValueError("current_native_selector_did_not_validate_requested_target")
        monkeypatch.setattr(service.native_ports, "prepare_action", invalid)
    service.tick()
    assert requests == [("physics", "tech_incumbent")]
    assert not f.runtime.posts and "pause" not in native.calls
    research.clear()
    turn.research_read_at = None
    if delay:
        # The old write-provider sample can exceed its age limit before
        # automatic pacing finishes processing saved observations.
        original_poll = service._poll_session

        def poll():
            policy = original_poll()
            if frame := getattr(service, "_windows_research_frame", None):
                service._windows_research_frame = (frame[0], frame[1] - 3, frame[2])
            return policy

        monkeypatch.setattr(service, "_poll_session", poll)
    result = service.tick()
    assert result["window"]["decision"] == "completed", result
    assert result["window"]["submitted"] == len(f.runtime.posts) == (0 if stale else 1)
    assert result["window"]["discarded"] == int(stale), result
    assert service.observations.snapshot.identity.sha256 == observed
    assert native.calls.count("pause") == 1
    traces = [sample for sample in turn.research_trace.view()["samples"] if sample["sent"]]
    assert len(traces) == 2
    assert [(s["outcome"], s["published"], s["consumed_by"], s["slots"]["physics"]) for s in traces] == [
        ("confirmed", True, "automatic_turn", ("tech_incumbent",)),
        ("confirmed", True, "automatic_turn", ()),
    ]
    if stale:
        service.tick()
        service.tick()
        assert requests == [("physics", "tech_incumbent"), ("physics", None)]
        assert not f.runtime.posts and native.calls.count("pause") == 1


def test_parallel_review_submits_research_while_military_is_still_thinking(desktop_backend, monkeypatch):
    f = desktop_backend
    native, queried, entered, release = ready_fixture(f, monkeypatch)
    service = f.service
    turn = service.automatic_turn
    key = turn.scope(0)
    service.store.put("automatic_turn_settings", key, {**turn.settings(key), "minimum_game_days": 180})
    try:
        assert service.tick()["state"] == "automatic_planning"
        assert all(event.wait(5) for event in entered)
        assert not f.runtime.paused and "pause" not in native.calls and queried == []
        release[0].set()
        row = next_window(service)["window"]
        assert (row["phase"], row["submitted"]) == ("resumed", 1)
        assert queried == ["start_research"]
        assert not release[1].is_set() and not f.runtime.paused
        advance(f, 30, research=True)
        service.tick(run_models=False)
        assert any(item["raw_state"] == "confirmed_by_save" for item in service.bridge.executions()["executions"])
        release[1].set()
        for future in service.automatic_turn.batch.futures:
            future.result(timeout=5)
        assert service.tick()["state"] == "automatic_planning"
        assert queried == ["start_research"]
        advance(f, 150, research=True)
        assert next_window(service)["window"]["submitted"] == 1
        assert queried == ["start_research", "move_fleet"]
    finally:
        for event in release:
            event.set()


def test_planning_deadline_does_not_pause_or_accept_a_late_plan(desktop_backend, monkeypatch):
    f = desktop_backend
    native, queried, entered, release = ready_fixture(f, monkeypatch, actions=("start_research",))
    service = f.service
    assert service.tick()["state"] == "automatic_planning"
    try:
        assert entered[0].wait(5)
        batch = service.automatic_turn.batch
        batch.deadline = time.monotonic() - 1
        assert service.tick()["state"] == "automatic_planning"
        assert batch.stopped.is_set()
        release[0].set()
        for future in batch.futures:
            future.result(timeout=5)
        service.tick()
        assert queried == [] and "pause" not in native.calls
        assert not f.runtime.posts
    finally:
        release[0].set()


def test_ready_research_dispatches_before_the_same_department_searches_for_construction(desktop_backend, monkeypatch):
    f = desktop_backend
    _, queried, _, _ = ready_fixture(f, monkeypatch, actions=("start_research", "build_building"))
    started_construction, finish = threading.Event(), threading.Event()
    tool = "economy_governance__inspect_saved_targets"

    def completion(_endpoint, messages, *, tools, **_):
        text = "\n".join(str(row.get("content", "")) for row in messages)
        if "Form a concise department brief" in text:
            return {"content": json.dumps({"domain": "economy", "brief": "Review",
                                            "priorities": [], "constraints": []})}
        assert "prepare_plan_task" in {row["function"]["name"] for row in tools}
        assert "Department answer evidence" not in text
        schema = next(row["function"]["parameters"] for row in tools
                      if row["function"]["name"] == "finalize_plan")
        assert "reply_kind" not in schema["properties"]
        results = [row for row in messages if row["role"] == "tool"]
        if not results:
            name, arguments = tool, {"action_type": "start_research"}
        elif len(results) == 1:
            handle = json.loads(results[0]["content"])["result"]["instances"][0]["instance_id"]
            name, arguments = "prepare_plan_task", {
                "node_id": "research", "title": "Suitable research", "objective": "Start an available project",
                "due": "immediate", "action": {"action_type": "start_research", "target_id": handle,
                                                "arguments": {"instance_id": handle}},
            }
        elif len(results) == 2:
            assert json.loads(results[-1]["content"])["state"] == "ready_for_revalidation"
            started_construction.set()
            assert finish.wait(10)
            name, arguments = tool, {"action_type": "build_building"}
        else:
            name, arguments = "finalize_plan", {"title": "Research selected", "objective": "Await construction",
                                                "tasks": []}
        return {"tool_calls": [{"id": f"call-{len(messages)}", "type": "function",
                                "function": {"name": name, "arguments": json.dumps(arguments)}}]}

    service = f.service
    service.completion_fn = completion
    try:
        assert service.tick()["state"] == "automatic_planning"
        assert started_construction.wait(5)
        row = next_window(service)["window"]
        assert (row["phase"], row["submitted"]) == ("resumed", 1)
        assert queried == ["start_research"]
        finish.set()
        for future in service.automatic_turn.batch.futures:
            future.result(timeout=5)
        service.tick()
        rows = service.harness(0).store.schedule(service.session_id, "0")
        research = [task for task in rows if task["node_id"] == "research"]
        assert len(research) == 1 and research[0]["state"] in {"accepted", "verified"}
    finally:
        finish.set()


@pytest.mark.parametrize("case", ["stale", "takeover", "player_resumed", "pending", "player_pause", "player_pause_locked", "timeout"])
def test_short_window_safety_and_external_pause(desktop_backend, monkeypatch, case):
    f = desktop_backend
    native, _, entered, release = ready_fixture(f, monkeypatch, actions=("start_research",))
    service = f.service
    if case == "player_resumed":
        # This case tests ownership transitions, not thread scheduling or elapsed
        # execution budget. Run prepared work synchronously on a fixed clock.
        from concurrent.futures import Future
        def inline_submit(function, *args, **kwargs):
            future = Future()
            future.set_result(function(*args, **kwargs))
            return future
        release[0].set()
        monkeypatch.setattr(service.pool, "submit", inline_submit)
        monkeypatch.setattr(time, "monotonic", lambda: 1000.0)
    if case == "stale":
        def stale(*_):
            assert f.runtime.paused
            raise ValueError("exact target no longer exists")
        monkeypatch.setattr(service.native_ports, "prepare_action", stale)
    if case == "pending":
        def transport(endpoint, session, operation):
            if operation == "pause":
                return "pending", "pause_state_unconfirmed_after_post", {}
            return native(endpoint, session, operation)
        service.automatic_turn.transport = transport
    if case in {"takeover", "player_resumed", "timeout"}:
        original = service.native_ports.prepare_action
        changed = False

        def prepare(*args):
            nonlocal changed
            if case == "timeout":
                time.sleep(.3)
            prepared = original(*args)
            if not changed and case in {"takeover", "player_resumed"}:
                changed = True
                native.owned = False
                f.runtime.paused = case == "takeover"
            return prepared
        monkeypatch.setattr(service.native_ports, "prepare_action", prepare)
    assert service.tick()["state"] == "automatic_planning"
    assert entered[0].is_set() if case == "player_resumed" else entered[0].wait(5)
    if case == "timeout":
        turn = service.automatic_turn
        key = turn.scope(0)
        service.store.put("automatic_turn_settings", key, {**turn.settings(key), "timeout_seconds": .1})
    if case in {"player_pause", "player_pause_locked"}:
        f.runtime.paused = True
        native.locked = case == "player_pause_locked"
        service.tick()
        event, = [event for event in service.bridge.events()["events"] if event["kind"] == "automatic_external_pause"]
        assert event["automatic_pause"] == {"phase": "external_pause", "waiting": 0,
                                             "cause": {"kind": "unknown", "event_key": None}}
        assert service.desktop_execution(0)["automatic_pause"]["external_pause"] == {
            "game_date": event["game_date"], "waiting": 0,
            "cause": {"kind": "unknown", "event_key": None},
        }
    release[0].set()
    result = service.tick() if case == "player_resumed" else next_window(service)
    if case == "pending":
        assert result["state"] == "pause_unconfirmed" and "resume" not in native.calls
    else:
        row = result["window"]
        if case == "stale":
            assert row["phase"] == "resumed" and row["discarded"] == 1 and row["submitted"] == 0
        elif case == "takeover":
            assert (row["phase"], row["reason"], row["submitted"]) == ("player_paused", "player_owns_pause", 1)
            assert row["player_pause"] and row["submitted_during_player_pause"] == len(f.runtime.posts) == 1
            assert "resume" not in native.calls and f.runtime.paused
            assert service.tick(run_models=False)["state"] == "automatic_external_pause"
        elif case == "player_resumed":
            assert (row["phase"], row["reason"], row["submitted"]) == ("not_resumed", "game_already_running", 0)
            assert service.automatic_turn.batch is not None
            assert service.tick(run_models=False)["state"] == "automatic_planning"
            assert native.calls.count("pause") == 1 and not f.runtime.posts
            f.runtime.paused = True
            later = service.tick()["window"]
            assert later["window_id"] != row["window_id"]
            assert later["submitted_during_player_pause"] == len(f.runtime.posts) == 1
        elif case == "timeout":
            assert (row["phase"], row["decision"], row["submitted"]) == ("resumed", "deadline", 0)
            assert service.automatic_turn.batch is None
        else:
            assert row["phase"] == "player_paused" and row["submitted"] == 1
            assert "pause" not in native.calls and "resume" not in native.calls
            assert f.runtime.paused
            assert any(event["automatic_pause"].get("waiting") == 1 for event in service.bridge.events()["events"]
                       if event["kind"] == "automatic_external_pause")
    if case not in {"takeover", "player_pause", "player_pause_locked", "player_resumed"}:
        assert not f.runtime.posts


def test_permission_rejection_is_exposed_for_the_current_campaign(desktop_backend):
    f = desktop_backend
    scope, native = establish(f, enabled=False)

    def transport(endpoint, session, operation):
        if operation == "grant":
            return "rejected", "session_control_requires_bound_session", {}
        return native(endpoint, session, operation)

    f.service.automatic_turn.transport = transport
    status = f.call("bridge/automatic-pause", {**scope, "enabled": True})
    assert status["permission_issue"] == "session_control_requires_bound_session"
    assert f.call("tick", {})["reason"] == status["permission_issue"]
    assert not f.runtime.posts and "pause" not in native.calls


def test_disabled_and_manually_paused_keep_existing_behavior(desktop_backend):
    f = desktop_backend
    scope, native = establish(f, enabled=False)
    assert f.call("tick", {})["reason"] == "game_not_paused"
    assert native.calls == ["status", "status"]
    native.calls.clear()
    f.call("bridge/automatic-pause", {**scope, "enabled": True})
    assert native.calls == ["status", "grant", "status"] and native.permitted
    f.runtime.paused = True
    assert f.call("tick", {})["state"] == "automatic_external_pause"
    assert f.runtime.paused and native.calls == ["status", "grant", "status", "status"]
    external = f.service.desktop_execution(0)["automatic_pause"]["external_pause"]
    assert external["waiting"] == 0 and external["cause"]["kind"] == "unknown"
    f.runtime.paused = False
    f.call("tick", {})
    assert f.service.desktop_execution(0)["automatic_pause"]["external_pause"] is None


def test_rules_build_blocks_new_pause_but_keeps_inherited_pause_visible(desktop_backend, monkeypatch):
    f = desktop_backend
    _, native = establish(f)
    monkeypatch.setattr(f.service, "_rules_waiting", lambda: True)
    f.service._rule_index_status = {"stage": "building"}
    tick = f.call("tick", {})
    assert tick["state"] == "rules_pending"
    assert not f.runtime.paused

    f.runtime.paused = native.owned = True
    assert f.call("tick", {})["state"] == "automatic_pause_interrupted"
    window = f.call("status")["session"]["desktop_execution"]["automatic_pause"]["window"]
    assert window["phase"] == "interrupted"
    assert "pause" not in native.calls and "resume" not in native.calls


@pytest.mark.parametrize("gate", ["game_disabled", "no_action_grant", "mismatch", "multiplayer"])
def test_pause_never_admitted_through_closed_gate(desktop_backend, gate):
    f = desktop_backend
    scope, native = establish(f)
    if gate == "game_disabled":
        f.call("settings", {"autonomy_enabled": False})
    elif gate == "no_action_grant":
        grant(f, scope, None, False)
    elif gate == "mismatch":
        f.runtime.campaign = "foreign"
    else:
        f.runtime.guard.update(sticky_locked=True, write_allowed=False, reason="fixture_multiplayer")
    assert not f.call("tick", {})["jobs"]
    assert "pause" not in native.calls and not f.runtime.posts


def test_backend_exception_resumes_and_refusal_does_not_retry(desktop_backend, monkeypatch):
    f = desktop_backend
    native, _, entered, release = ready_fixture(f, monkeypatch, actions=("start_research",))
    native.refuse_resume = "pause_changed_since_ogas_paused"
    def boom(*args, **kwargs):
        raise RuntimeError("fixture failure")
    monkeypatch.setattr(f.service, "_dispatch_automatic_review", boom)
    assert f.service.tick()["state"] == "automatic_planning"
    assert entered[0].wait(5)
    release[0].set()
    row = next_window(f.service)["window"]
    assert (row["phase"], row["decision"], row["reason"]) == (
        "not_resumed", "backend_error", "pause_changed_since_ogas_paused")
    f.call("tick", {"run_models": False})
    assert native.calls.count("resume") == 1
    assert f.runtime.paused


def test_restart_surfaces_unresolved_pause_without_touching_it(desktop_backend):
    f = desktop_backend
    scope, native = establish(f)
    turn = f.service.automatic_turn
    key = scope["campaign_id"]
    turn._record(key, {"phase": "deciding", "window_id": "prior", "session_id": scope["session_id"],
                       "country_id": 0, "game_date": START, "roles": ["economy"]})
    f.runtime.paused = True
    native.owned = native.permitted = True
    assert turn.status(0)["window"]["phase"] == "interrupted"
    assert f.call("tick", {})["state"] == "automatic_pause_interrupted"
    assert native.calls == ["status", "status", "grant", "status", "status"] and f.runtime.paused


def test_settings_are_bound_to_campaign_and_release_has_no_control(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    assert f.call("status")["session"]["desktop_execution"]["automatic_pause"] is None
    assert f.call("bridge/automatic-pause", {**scope, "enabled": True}, status=403)["error"] == "automatic_pause_unavailable"
    advance(f, 0, name="pause-settings.sav")
    f.call("tick", {"run_models": False})
    f.service.automatic_turn.available = True
    current = f.call("status")["session"]["desktop_execution"]["automatic_pause"]
    scope.update(campaign_id=current["campaign_id"])
    f.call("bridge/automatic-pause", {**scope, "minimum_game_days": 12, "timeout_seconds": 45, "planning_timeout_seconds": 240})
    f.call("bridge/automatic-pause", {**scope, "timeout_seconds": 0}, status=400)
    f.call("bridge/automatic-pause", {**scope, "campaign_id": "other", "enabled": True}, status=403)
    f.call("bridge/automatic-pause", {**scope, "campaign_id": "other", "pause_on_submit": True}, status=403)
    assert f.service.automatic_turn.settings(scope["campaign_id"]) == {
        "enabled": False, "pause_on_submit": False, "minimum_game_days": 12, "timeout_seconds": 45, "planning_timeout_seconds": 240,
        "research_lookahead_game_days": 90, "opportunity_backoff_months": 6, "opportunity_refreshes_per_year": 8}
    assert f.service.automatic_turn.settings("other")["minimum_game_days"] == 30


def test_t101_adapter_dispatches_through_public_client(monkeypatch):
    from types import SimpleNamespace
    import json
    from iag.platform import automatic_turn

    requests = []
    class Pipe:
        def __init__(self, endpoint, *, timeout_seconds):
            assert endpoint == "fixture" and timeout_seconds in {3, 12}

        def pause_control_status(self, *, request_id, **session):
            assert request_id.startswith("auto-pause-")
            requests.append(("status", session))
            return {"schema": "ogas.pause_control.v1", "permitted": False}

        def pause_control(self, *, request_id, operation, **session):
            assert request_id.startswith("auto-pause-")
            requests.append((operation, session))
            return SimpleNamespace(outcome=SimpleNamespace(value="confirmed"), detail="fixture",
                                   target_echo=json.dumps({"schema": "ogas.pause_control.v1"}))
    monkeypatch.setattr(automatic_turn, "NativeRuntimeClient", Pipe)
    session = {"country_id": 3, "world_identity": 12, "instance_id": 20, "token": "test-session"}
    assert automatic_turn.pause_control("fixture", None, "status")[0] == "confirmed"
    for operation in ("status", "grant", "pause", "resume", "revoke"):
        assert automatic_turn.pause_control("fixture", session, operation)[0] == "confirmed"
    assert requests == [("status", {}), *((operation, session) for operation in ("status", "grant", "pause", "resume", "revoke"))]


def test_submit_preference_before_first_pause_and_after_binding(desktop_backend):
    f = desktop_backend
    turn = f.service.automatic_turn
    turn.available = True
    native = turn.transport = PauseRuntime(f.runtime)
    launch(f)
    scope = signed_in(f)
    advance(f, 0, name="submit-bind.sav")
    f.runtime.paused = False
    f.call("tick", {"run_models": False})
    scope["campaign_id"] = turn.scope(0)
    current = f.call("status")["session"]["desktop_execution"]["automatic_pause"]
    assert current["capability"]["reason"] == "pause_control_status_unconfirmed"
    result = f.call("bridge/automatic-pause", {**scope, "pause_on_submit": True})
    assert result["pause_on_submit"] and not result["enabled"]
    assert result["permission_issue"] == "session_control_requires_bound_session"
    assert not native.calls
    assert f.call("status")["session"]["desktop_execution"]["automatic_pause"]["pause_on_submit"]
    f.runtime.paused = True
    f.service._poll_session()
    assert native.permitted
    assert turn.status(0)["permission_issue"] is None
    with turn.submission_pause(0):
        assert f.runtime.paused
    assert f.runtime.paused and "resume" not in native.calls
    f.runtime.paused = False
    with turn.submission_pause(0):
        assert f.runtime.paused and native.owned
    assert not f.runtime.paused and "resume" in native.calls
    result = f.call("bridge/automatic-pause", {**scope, "pause_on_submit": False})
    assert not result["pause_on_submit"] and not native.permitted


def test_event_draft_saved_only_for_matching_campaign(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    body = {**scope, "grants": {"actions": [], "event_categories": ["colony"], "event_irreversible": True}}
    campaign = f.runtime.campaign
    f.runtime.campaign = "_1474567734"
    f.call("bridge/execution-grants", body, status=403)
    assert not f.call("status")["session"]["desktop_execution"]["player_event_irreversible"]["granted"]
    f.runtime.campaign = campaign
    saved = f.call("bridge/execution-grants", body)
    assert saved["player_event_irreversible"]["granted"]
    assert f.call("status")["session"]["desktop_execution"]["player_event_irreversible"]["granted"]
    assert not f.runtime.posts


def test_first_manual_binding_grants_permission_and_running_session_retains_it(desktop_backend):
    f = desktop_backend
    turn = f.service.automatic_turn
    turn.available = True
    native = turn.transport = PauseRuntime(f.runtime)
    launch(f)
    scope = signed_in(f)
    advance(f, 0, name="paused-bind.sav")
    f.runtime.paused = False
    f.call("tick", {"run_models": False})
    scope["campaign_id"] = turn.scope(0)
    f.call("bridge/automatic-pause", {**scope, "pause_on_submit": True})
    assert not f.runtime.binds and not native.calls
    f.runtime.paused = True
    f.service._poll_session()
    assert native.calls == ["status", "grant", "status"]
    f.runtime.paused = False
    f.service._poll_session()
    assert native.permitted and native.calls == ["status", "grant", "status"]
    f.call("bridge/automatic-pause", {**scope, "pause_on_submit": False})
    assert not native.permitted and native.calls[-1] == "revoke"


def test_binding_obeys_disabled_preference_with_an_existing_native_grant(desktop_backend):
    f = desktop_backend
    turn = f.service.automatic_turn
    turn.available = True
    native = turn.transport = PauseRuntime(f.runtime)
    launch(f)
    signed_in(f)
    native.permitted = True
    advance(f, 0, name="resume-binding.sav")
    f.runtime.paused = True
    f.service.observe()
    f.service._poll_session()
    assert turn.grant is None and not native.permitted
    assert native.calls == ["status", "revoke"]


def test_capability_follows_the_selected_adapter_and_current_process(desktop_backend, monkeypatch):
    f = desktop_backend
    establish(f, enabled=False)
    turn = f.service.automatic_turn
    assert turn.status(0)["capability"] == {"supported": True, "reason": None}
    monkeypatch.setattr(f.service, "_selected_edition", lambda: {"game_version": "4.5.4"})
    assert turn.status(0)["capability"] == {"supported": False, "reason": "adapter_without_pause_control"}
    assert turn.context(0) is None


def test_save_transitions_track_only_completed_or_arrived_targets():
    from iag.platform.automatic_planning import transitions

    before = {"start_research": {"physics": "selected", "society": "unknown"},
              "build_building": {10: 1, 20: 0}, "move_fleet": {2: (False, 7), 3: (True, 8)}}
    after = {"start_research": {"physics": "empty", "society": "empty"},
             "build_building": {10: 0, 20: 0}, "move_fleet": {2: (True, 8), 3: (True, 8), 4: (True, 9)}}
    assert transitions(before, after) == {"start_research": {"physics"}, "build_building": {10}, "move_fleet": {2}}


def test_exact_game_rejection_suppresses_only_the_same_saved_target(desktop_backend, monkeypatch):
    from iag.stellaris.execution.capability_provider import NativeRuleRejected
    from iag.platform.automatic_planning import REJECTION_REVIEW_DAYS

    f = desktop_backend
    _, _, entered, release = ready_fixture(f, monkeypatch, actions=("start_research",))
    service = f.service
    target = TARGETS["start_research"]

    def reject(*args):
        raise NativeRuleRejected("predicate_returned_false")

    monkeypatch.setattr(service.native_ports, "prepare_action", reject)
    assert service.tick()["state"] == "automatic_planning"
    assert entered[0].wait(5)
    release[0].set()
    result = next_window(service)
    assert result["window"]["discarded"] == 1 and not f.runtime.posts
    batch = service.automatic_turn.batch
    view = SavedTargets(batch, frozenset({"start_research"}))
    result = view.read("economy_governance__inspect_saved_targets", {"action_type": "start_research"})
    assert not result["instances"]
    assert [entry["target"] for entry in result["prior_game_rejections"]] == [target]
    date = GameDate.parse(batch.observation["game_date"])
    assert not service.automatic_turn._rejections(
        batch.key, batch.observation, date.add_days(REJECTION_REVIEW_DAYS), batch.rules)


def test_player_pause_reuses_window_when_a_second_department_becomes_ready(desktop_backend, monkeypatch):
    f = desktop_backend
    native, _, entered, release = ready_fixture(f, monkeypatch)
    service = f.service
    assert service.tick()["state"] == "automatic_planning"
    assert all(event.wait(5) for event in entered)
    f.runtime.paused = True
    release[0].set()
    first = next_window(service)["window"]
    assert first["player_pause"] and first["submitted_during_player_pause"] == 1
    release[1].set()
    second = next_window(service)["window"]
    assert second["window_id"] == first["window_id"]
    assert second["submitted"] == second["submitted_during_player_pause"] == len(f.runtime.posts) == 2
    assert "pause" not in native.calls and "resume" not in native.calls


@pytest.mark.parametrize(("language", "budget", "title"), [
    ("zh-CN", "token", "部门审议已达到模型用量上限"),
    ("zh-CN", "request", "部门审议已达到模型请求次数上限"),
    ("en", "token", "Department review reached its token limit"),
    ("en", "request", "Department review reached its request limit"),
])
def test_bridge_separates_planning_deadline_from_department_model_limit(desktop_backend, language, budget, title):
    f = desktop_backend
    establish(f)
    f.service.save_settings({"player_language": language})
    store = f.service.store
    reason = f"department_model_{budget}_budget_exhausted"
    base = {"batch_id": "review", "game_date": "2200.02.01"}
    store.event(f.service.session_id, 0, "automatic_planning", {**base, "phase": "deadline"})
    store.event(f.service.session_id, 0, "automatic_review", {
        **base, "role": "economy", "limit": reason,
    })
    events = f.service.bridge.events()["events"]
    deadline = next(row for row in events if row.get("automatic_pause", {}).get("phase") == "planning_deadline")
    limit = next(row for row in events if row["kind"] == "automatic_review_limit")
    assert deadline["automatic_pause"]["batch_id"] == limit["review_limit"]["batch_id"] == "review"
    assert limit["review_limit"]["reason"] == reason
    assert limit["title"] == title
    assert limit["detail"] == ("游戏暂停时，OGAS 仍会核对已经就绪的决定。" if language == "zh-CN"
                               else "Ready decisions will still be checked when the game is paused.")


def test_unrelated_queue_activity_does_not_reopen_a_rejected_building():
    from iag.platform.automatic_planning import rejection_facts

    target = {"colony_id": 10, "zone_id": 3, "building_id": "building_a"}
    construction = {"pending_items": []}
    observed = {"domains": {"economy": {"planets": [{
        "colony_id": 10, "zones": [{"zone_id": 3, "buildings": []}], "construction": construction,
    }]}}}
    empty = rejection_facts(observed, "build_building", target, None)
    construction["pending_items"].append({"item_id": 1, "zone_id": 4, "building_id": "building_b"})
    assert rejection_facts(observed, "build_building", target, None) == empty
    construction["pending_items"].append({"item_id": 2, "zone_id": 3, "building_id": "building_c"})
    assert rejection_facts(observed, "build_building", target, None) != empty


def test_saved_construction_prepares_one_colony_and_building_without_a_zone():
    action = "build_building"
    choices = [
        {"colony_id": 0, "zone_id": 0, "options": [{"building_key": "building_foundry_1"}]},
        {"colony_id": 0, "zone_id": 2, "options": [{"building_key": "building_foundry_1"}]},
        {"colony_id": 7, "zone_id": 1, "options": [{"building_key": "building_foundry_1"}]},
    ]
    rules = SimpleNamespace(saved_construction=SimpleNamespace(candidates=lambda *_, **kwargs: choices))
    batch = PlanningBatch("plan", "player", "campaign", 0, {"domains": {}}, rules,
                          time.monotonic() + 10, (), (),
                          trigger_actions=frozenset({action}), triggers={action: {0}})
    view = SavedTargets(batch, frozenset({action}))
    offers = view.read("economy_governance__inspect_saved_targets",
                       {"action_type": action, "definition_key": "building_foundry_1"})["instances"]
    assert [row["parameters"]["zone_id"] for row in offers] == [0, 2]
    offer = offers[0]
    expected = {"colony_id": 0, "zone_id": 0, "building_id": "building_foundry_1"}
    assert offer["parameters"] == expected
    prepared = view.prepare(HarnessAction(action_type=action, application_id=offer["application_id"],
                                           arguments={"instance_id": offer["instance_id"]}))
    assert prepared.arguments == {"automatic_batch": "plan", "automatic_target": expected}


def test_automatic_movement_offers_and_path_queries_share_the_saved_edge():
    from iag.harness.military_state import HyperlanePair, known_hyperlane_paths, military_tables
    from iag.platform.automatic_planning import with_saved_fleet_routes

    original = {"snapshot_id": "save", "domains": {"military": {
        "systems": [{"system_id": 7, "hyperlane_neighbors": []}],
    }}}
    observed = with_saved_fleet_routes(original, [{"system_id": 7, "hyperlane_neighbors": [25]}])
    systems = observed["domains"]["military"]["systems"]
    assert original["domains"]["military"]["systems"] == [{"system_id": 7, "hyperlane_neighbors": []}]
    assert systems == [{"system_id": 7, "hyperlane_neighbors": [25]}, {"system_id": 25}]
    query = HyperlanePair(source_system_id=7, target_system_id=25)
    tables, _ = military_tables(observed["domains"]["military"], 0)
    answer, = known_hyperlane_paths(tables, [query])
    assert answer["status"] == "observed_path" and answer["path"] == [7, 25]


def test_each_department_gets_its_annual_review_even_if_it_becomes_due_later(desktop_backend, monkeypatch):
    f = desktop_backend
    establish(f)
    service = f.service
    due = {AgentRole.MILITARY}
    reviews = []
    monkeypatch.setattr(service, "rules", lambda: None)
    monkeypatch.setattr(service, "_automatic_turn_roles", lambda country: set(due))
    monkeypatch.setattr(service, "_start_automatic_reviews", lambda batch, roles: reviews.append(set(roles)))
    assert service.tick()["state"] == "automatic_planning"
    due.add(AgentRole.ECONOMY)
    assert service.tick()["state"] == "automatic_planning"
    assert reviews == [{AgentRole.MILITARY}, {AgentRole.ECONOMY}]
    assert service.automatic_turn.measure(service.automatic_turn.scope(0))["review_roles"] == ["economy", "military"]


def test_construction_trigger_filters_colonies_before_the_offer_limit():
    from types import SimpleNamespace

    def candidates(*_, **kwargs):
        return [{"colony_id": i, "zone_id": i, "options": [{"building_key": "building_a"}]} for i in range(30)]

    batch = SimpleNamespace(observation={"domains": {}}, trigger_actions=frozenset({"build_building"}),
                            triggers={"build_building": {29}},
                            rules=SimpleNamespace(saved_construction=SimpleNamespace(candidates=candidates)))
    view = SavedTargets(batch, batch.trigger_actions)
    assert view.targets("build_building") == [{"colony_id": 29, "zone_id": 29, "building_id": "building_a"}]


def test_player_pending_event_requires_matching_country_and_category(desktop_backend, monkeypatch):
    f = desktop_backend
    service = f.service
    _, _ = establish(f, actions=())
    turn = service.automatic_turn
    key = turn.scope(0)
    session = turn.context(0)[1]
    monkeypatch.setattr(service, "execution_config", lambda _: {"allowed_actions": [
        "select_event_option", "set_galactic_proposal_stance", "withdraw_galactic_proposal",
    ]})
    service.store.put("player_event_categories/" + service.session_id, "0", ["first_contact"])
    pause = {"open_events": {"country_id": 0, "epoch": 2, "events": [
        {"open_event_id": 3, "event_key": "first_contact.1"},
        {"open_event_id": 4, "event_key": "crisis.1"},
    ]}}
    issued = {"event/2/3"}
    assert turn._player_pending_trigger(0, key, session, pause) == (False, issued, issued, {"diplomacy"})
    service.store.put("automatic_turn", key, {"player_pending_seen": sorted(issued)})
    assert turn._player_pending_trigger(0, key, session, pause)[1] == set()
    pause["open_events"]["country_id"] = 1
    assert turn._player_pending_trigger(0, key, session, pause)[2:] == (set(), set())
