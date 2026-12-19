"""Ordinary desktop HTTP path, using the simulated game's existing managed lanes."""
import json
import os
import time
from types import SimpleNamespace

import pytest

from iag.platform import launch_host
from iag.platform.native_composition import DESKTOP_ROLES
from iag.platform.tests.test_automatic_turn import advance
from iag.platform.tests.test_desktop_execution import desktop_backend, launch, signed_in
from iag.platform.tests.test_launch import install
from iag.platform.tests.test_managed_automatic_turn import ManagedClientProxy, ManagedLanes

ROUTE = "bridge/managed-empires"


@pytest.fixture
def ordinary(desktop_backend, monkeypatch):
    f = desktop_backend
    launch(f)
    signed_in(f)
    advance(f, 0, name="managed.sav")
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    service = f.service
    assert not service._session_launch.get("test_instance")
    service._windows_native_session["world_generation"] = 2
    f.lanes = ManagedLanes(f.runtime, dict(service._windows_native_session))
    f.declaration = {"test_instance_only": False}
    original = f.lanes.describe_managed_empire_control
    f.lanes.describe_managed_empire_control = lambda: {**original(), **f.declaration}
    client = ManagedClientProxy(f.runtime, f.lanes)
    monkeypatch.setattr(service.executor, "native_client", lambda: client)
    return f


def request(view, operation, country=1):
    row = next(r for r in view["empires"] if r["country_id"] == country)
    return {key: view[key] for key in ("scope", "session_id", "player_country_id")} | {
        "country_id": country, "claim_sequence": row["claim_sequence"], "operation": operation}


def test_extinct_row_is_read_only_and_scoped_to_the_current_branch(ordinary):
    f = ordinary
    service = f.service
    namespace = "managed_empires/" + service.session_id
    row = dict(state="extinct", desired=False, desktop_selected=True,
               galaxy_uuid=service._observed_galaxy_uuid(), ended_branch=service.observations.timeline,
               ended_at="2284.02.01")
    for key, value in [("1", row), ("991", row), ("992", dict(row, ended_branch="other")),
                       ("993", dict(row, galaxy_uuid="other"))]:
        service.store.put(namespace, key, value)
    empires = f.call(ROUTE)["empires"]
    ended, = [e for e in empires if e["state"] == "extinct"]
    assert ended["country_id"] == 991 and ended["operations"] == [] and not ended["selected"]
    assert ended["ended_at"] == row["ended_at"]


def test_game_date_reviews_both_governments_and_managed_order(ordinary, monkeypatch):
    from apps.desktop.tests.acceptance.simulation import SimulatedApplication
    from iag.platform.agents import ROLE_OF
    from iag.platform.tests.test_byoa_actions import simulator_broker
    from iag.platform.tests.test_managed_automatic_turn import autosave

    f = ordinary
    service = f.service
    posted = simulator_broker(f, monkeypatch)

    def internal_order(app, handle, *, request_id):
        return app.broker.execute(app._offer_action(handle, request_id))

    monkeypatch.setattr(SimulatedApplication, "execute_instance", internal_order)
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    for country in (0, 1):
        f.call(f"empires/{country}/config", {"roles": {
            role: {"model": {"model": f"minister-{country}-{role}", "base_url": "http://127.0.0.1:1"}}
            for role in ROLE_OF}})
    f.call("settings", {"autonomy_enabled": True})
    calls = []
    receipts = []

    def review(endpoint, messages, **kwargs):
        text = messages[-1]["content"]
        if messages[-1]["role"] == "tool":
            receipts.append(json.loads(text))
            if "instances" in receipts[-1]:
                handle = receipts[-1]["instances"][0]["instance_id"]
                return {"tool_calls": [{"type": "function", "id": "submit-1", "function": {
                    "name": "do_action", "arguments": json.dumps({"action": "start_research",
                                                               "arguments": {"instance_id": handle}})}}]}
        elif "scheduled_review" in text:
            calls.append(endpoint.model_id)
            if endpoint.model_id == "minister-1-economy" and not receipts:
                return {"tool_calls": [{"type": "function", "id": "research-1", "function": {
                    "name": "economy_governance__inspect_native_instances",
                    "arguments": json.dumps({"action_type": "start_research", "limit": 1})}}]}
        return {"role": "assistant", "content": "Review complete."}

    monkeypatch.setattr(service, "completion_fn", review)
    autosave(SimpleNamespace(f=f), name="two-governments.sav")
    outcome = service.tick()
    assert service.agents.runtime.idle(15)
    expected = {f"minister-{country}-{role}" for country in (0, 1) for role in ROLE_OF}
    service.tick()  # An idle research slot can wake the office before its review is queued.
    assert service.agents.runtime.idle(15)
    assert set(calls) == expected, (calls, outcome, service.errors, receipts)
    assert [row["country_id"] for row in posted] == [1], receipts
    assert service.agents.transcript(1, "economy")["items"][-1]["text"] == "Review complete."
    calls.clear()
    service.tick()
    assert service.agents.runtime.idle(15)
    assert not calls
    autosave(SimpleNamespace(f=f), name="two-governments-next.sav", advance_days=360)
    f.runtime.paused = False
    service.tick()
    assert service.agents.runtime.idle(15)
    assert set(calls) == expected
    assert len(posted) == 1


def test_only_ai_governed_reviews_two_autosaves_and_stops(ordinary, monkeypatch):
    from iag.platform.tests.test_managed_automatic_turn import autosave
    from iag.platform.tests.test_byoa_actions import simulator_broker
    simulator_broker(ordinary, monkeypatch)

    f = ordinary
    service = f.service
    f.call("empire_selection", {"manage_player": False, "player_country_id": 0})
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    f.call("empires/1/config", {"roles": {"economy": {"model": {
        "model": "ordinary-ai-economy", "base_url": "http://127.0.0.1:1"}}}})
    f.call("settings", {"autonomy_enabled": True, "autonomy": {"wake_months": {"economy": 1}}})
    calls = []

    def review(endpoint, messages, **kwargs):
        calls.append((endpoint.model_id, messages[-1]["content"]))
        return {"role": "assistant", "content": "Review complete."}

    monkeypatch.setattr(service, "completion_fn", review)
    for i in range(2):
        autosave(SimpleNamespace(f=f), name=f"autosave-{i}.sav", advance_days=i*30)
        outcome = service.tick()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            transcript = service.agents.transcript(1, "economy")
            if not transcript["running"] and not transcript["queued"]:
                break
            time.sleep(.02)
        assert len(calls) == i + 1, (outcome, transcript, service.errors)
        model, message = calls[-1]
        assert model == "ordinary-ai-economy"
        assert "scheduled_review" in message and f.runtime.date in message
        assert transcript["items"][-1]["text"] == "Review complete."
        assert not service.agents.transcript(0, "economy")["items"]
        service.tick()
        assert len(calls) == i + 1

    f.call("settings", {"autonomy": {"wake_months": {"economy": 0}}})
    autosave(SimpleNamespace(f=f), name="autosave-stop.sav", advance_days=30)
    service.tick()
    assert len(calls) == 2 and not service.agents.transcript(1, "economy")["running"]


def test_ordinary_active_grant_and_automatic_permission_are_scoped(ordinary):
    from iag.platform.tests.test_managed_automatic_turn import ManagedPauseTransport
    f = ordinary
    auto = f.service.automatic_turn
    auto.available = True
    auto.transport = ManagedPauseTransport(f.runtime)
    f.call("empire_selection", {"manage_player": False, "player_country_id": 0})
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    def controls():
        return next(row for row in f.call(ROUTE)["empires"] if row["country_id"] == 1).get("execution")
    initial = controls()
    assert set(initial["granted_actions"]) == set(DESKTOP_ROLES)
    f.call("bridge/execution-grants", {"session_id": f.service.session_id, "country_id": 1, "enabled": False})
    assert controls()["granted_actions"] == []
    assert not initial["automatic_pause"]["enabled"]
    assert "research_sampling" not in initial["automatic_pause"]
    grant = {"session_id": f.service.session_id, "country_id": 1, "enabled": True}
    f.call("bridge/execution-grants", {**grant, "action_type": "start_research"})
    assert controls()["granted_actions"] == ["start_research"]
    setting = {**grant, "campaign_id": initial["automatic_pause"]["campaign_id"]}
    f.call("bridge/automatic-pause", setting)
    assert auto.enabled_managed_countries() == (1,)
    assert not auto.settings(auto.scope(0))["enabled"]
    assert auto.context(1) is not None
    assert f.service.autonomous_domain_allowed(1, "start_research")[0]
    assert f.service.autonomous_domain_allowed(0, "start_research") == (False, "governance_required")
    f.call(ROUTE, request(f.call(ROUTE), "pause"))
    assert not auto.enabled_managed_countries() and controls() is None
    f.call("bridge/automatic-pause", setting, status=403)
    f.call(ROUTE, request(f.call(ROUTE), "resume"))
    assert auto.enabled_managed_countries() == (1,)
    f.call("bridge/automatic-pause", {**setting, "enabled": False})
    assert not auto.enabled_managed_countries()
    f.call("bridge/automatic-pause", setting)
    f.call(ROUTE, request(f.call(ROUTE), "release"))
    assert not auto.enabled_managed_countries()
    assert not auto.settings(auto.scope(1))["enabled"]
    assert not f.service._managed_actor_ready(1)
    assert not f.service.execution_config(1)["execution_authorized"]
    assert f.service._desktop_grants(1) == ["start_research"]  # saved preference survives release


def test_managed_settings_acknowledge_controls_without_private_windows(ordinary, monkeypatch):
    from iag.platform.tests.test_managed_automatic_turn import ManagedPauseTransport
    f = ordinary
    auto = f.service.automatic_turn
    auto.available = True
    auto.transport = ManagedPauseTransport(f.runtime)
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    status = auto.status

    def with_private_data(country, **kwargs):
        result = status(country, **kwargs)
        if country == 1:
            result.update(external_pause={"cause": {"kind": "event_popup", "event_key": "ai-internal"},
                                          "game_date": "2203.05.02"},
                          window={"phase": "completed", "roles": ["economy"], "batch_id": "ai-internal"},
                          research_sampling={"record": "ai-internal"})
        return result

    monkeypatch.setattr(auto, "status", with_private_data)
    target = {"session_id": f.service.session_id, "country_id": 1, "enabled": True}
    updated = f.call("bridge/execution-grants", {**target, "action_type": "start_research"})
    assert set(updated["granted_actions"]) == set(DESKTOP_ROLES)
    acknowledged = f.call("bridge/automatic-pause", {**target, "campaign_id": auto.scope(1)})
    assert acknowledged["enabled"]
    current = next(row["execution"] for row in f.call(ROUTE)["empires"] if row["country_id"] == 1)
    for pause in (updated["automatic_pause"], acknowledged, current["automatic_pause"]):
        assert "window" not in pause and "research_sampling" not in pause
        assert pause["phase"] == "completed"
        assert pause["external_pause"] == {"event_popup": True, "game_date": "2203.05.02"}
    assert set(updated) == set(current)
    assert "research_sampling" in f.service.desktop_execution(0)["automatic_pause"]


def test_ordinary_governor_revocation_and_actor_isolation(ordinary, monkeypatch):
    from iag.platform.tests.test_byoa_actions import issue, client, get_result, grant_external, action, simulator_broker
    f = ordinary
    posts = simulator_broker(f, monkeypatch)
    f.call("empire_selection", {"manage_player": False, "player_country_id": 0})
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    assert f.service.byoa.active_managed_countries() == (1,)
    token = issue(f, 1, register=True)
    f.call("bridge/execution-grants", {"session_id": f.service.session_id, "country_id": 1,
                                      "action_type": "start_research", "enabled": True})
    grant_external(f, 1)
    f.service._poll_session()
    with client(f.call.origin, token["bearer"]) as rpc:
        assert get_result(rpc, "observation", {"section": "research"})["country_id"] == 1
        assert get_result(rpc, "observation", {"country_id": 0}, status=403)["code"] == "country_outside_binding"
        assert get_result(rpc, "window")["open"]
        request_body = action(rpc)
        assert get_result(rpc, "submit_action", {**request_body, "country_id": 0}, status=403)["code"] == "action_actor_supplied"
        assert not posts
        assert get_result(rpc, "submit_action", request_body, status=202)["state"] == "accepted"
        assert [post["country_id"] for post in posts] == [1]
        f.call("byoa/tokens/" + token["token"]["token_id"], method="DELETE")
        assert get_result(rpc, "observation", {}, status=401)["code"] == "invalid_external_token"


def test_two_claimed_empires_answer_each_other_and_reload_private_correspondence(ordinary, monkeypatch):
    from iag.platform.tests.test_byoa_actions import simulator_broker
    from iag.platform.tests.test_managed_automatic_turn import ManagedPauseTransport
    f = ordinary
    service = f.service
    simulator_broker(f, monkeypatch)
    service.automatic_turn.transport = ManagedPauseTransport(f.runtime)
    for actor in (1, 2):
        f.call(ROUTE, request(f.call(ROUTE), "claim", actor))
        f.call(f"empires/{actor}/config", {"roles": {"diplomacy": {"model": {
            "model": f"envoy-{actor}", "base_url": "http://127.0.0.1:1"}}}})
    f.call("settings", {"autonomy_enabled": True, "autonomy": {"wake_months": {"diplomacy": 0}}})
    auto = service.automatic_turn
    auto.available = True
    for actor in (1, 2):
        f.call("bridge/execution-grants", {"session_id": service.session_id, "country_id": actor,
                                          "action_type": "start_research", "enabled": True})
        f.call("bridge/automatic-pause", {"session_id": service.session_id, "country_id": actor,
                                         "campaign_id": auto.scope(actor), "enabled": True})
    assert auto.enabled_managed_countries() == (1, 2)
    def view(country):
        return service.async_runtime.run(service.diplomacy().view_async(country))
    def act(model_id, payload):
        replies = []
        def answer(endpoint, messages, **kwargs):
            if any(t["function"]["name"] == "work_stack" for t in kwargs.get("tools") or ()):
                return {"content": "Review complete."}
            replies.append(endpoint.model_id)
            return {"content": json.dumps({
                "title": "Review", "objective": "Negotiate", "evidence_basis": [],
                "tasks": [{"node_id": "letter", "title": "Letter", "due": "immediate", "depends_on": [],
                           "action": {"action_type": "diplomacy_action",
                                      "arguments": {"action": "mail_send", "payload": payload}}}]})}
        service.completion_fn = answer
        previous = set(service.jobs)
        result = f.call("tick", {})
        assert not result.get("reason"), result
        end = time.monotonic() + 8
        while time.monotonic() < end:
            jobs = [j for key, j in list(service.jobs.items()) if key not in previous and j["kind"] == "ai_diplomacy"]
            if jobs and all(j["state"] == "completed" for j in jobs):
                break
            time.sleep(.05)
        assert replies == [model_id], (result, jobs, service.errors, service.gate.status())
    f.call("diplomacy/0", {"action": "mail_send", "recipients": ["1"], "content": "Open talks"})
    act("envoy-1", {"recipients": ["2"], "content": "Private agenda", "msg_type": "message"})
    assert "Private agenda" in json.dumps(view(2))
    act("envoy-2", {"recipients": ["1"], "content": "Proposal from two", "msg_type": "proposal",
        "payload": {"proposalType": "alliance", "terms": {"agenda": "Talk"},
                    "expiresAfter": {"year": 2232, "month": 1, "day": 1}}})
    pending = service.async_runtime.run(service.diplomacy().model_invocations(1))
    assert pending, view(1).keys()
    proposal = next(row["mail"] for row in service.diplomacy()._service.notes if row["mail"].get("content") == "Proposal from two")
    act("envoy-1", {"recipients": ["2"], "content": "Response from one", "msg_type": "response",
                    "reply_to": proposal["id"], "payload": {"decision": "accept"}})
    service.async_runtime.run(service.diplomacy().close())
    service._diplomacy = None
    service._sync_meeting_participants()
    for country in (1, 2):
        history = json.dumps(view(country))
        assert all(text in history for text in ("Private agenda", "Proposal from two", "Response from one"))
    assert "Private agenda" not in json.dumps(f.call("diplomacy/0"))


def test_desktop_preference_allows_only_persisted_read_without_private_writes(ordinary, tmp_path, monkeypatch):
    from iag.harness.storage import HarnessStore
    f = ordinary
    service = f.service
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    prefs = tmp_path / "bridge-preferences.json"
    service.desktop_preferences = prefs
    route = "developer/empires"
    f.call(route, status=400)
    prefs.write_text('{"developer":{"enabled":true}}', encoding="utf-8")
    f.call(route + "/0", status=400)
    f.call(route + "/2", status=400)
    f.call(route + "/1", {}, status=400)
    f.call("empires/1/chat", {"role": "economy", "message": "private"}, status=400)
    f.call("empires/1/plans", status=400)
    session = service.session_id
    for actor, text in ((1, "AI draft"), (0, "Player text")):
        key = service.agents.key(actor, "economy")
        service.agents._session(key).store.append("assistant", text)
    note = {"date": "2232.01.01", "reason": "Private plan"}
    service.store.put("agent_reminders/" + session, "1/economy", [note])
    service.store.put("agent_wake/" + session, "1/economy", "2231.12.01")
    before = service.store.db.total_changes, len(f.lanes.control_calls), len(f.runtime.binds)
    monkeypatch.setattr(service, "harness", lambda *_: pytest.fail("must not start an agent"))
    monkeypatch.setattr(HarnessStore, "_initialize", lambda *_: pytest.fail("must not initialize a database"))
    response = f.call(route)
    assert response["read_only"]
    row, = response["empires"]
    assert row["country_id"] == 1 and row["chat"]["economy"][0]["text"] == "AI draft"
    assert row["plans"]["economy"] == [note]
    assert row["state"]["last_review"]["economy"] == "2231.12.01"
    assert "Player text" not in json.dumps(response)
    assert before == (service.store.db.total_changes, len(f.lanes.control_calls), len(f.runtime.binds))
    prefs.write_text('{"developer":{"enabled":false}}', encoding="utf-8")
    f.call(route + "/1", status=400)
    prefs.write_text('{"developer":{"enabled":true}}', encoding="utf-8")
    f.runtime.guard.update(sticky_locked=True, write_allowed=False)
    f.call(route, status=403)


def test_only_confirmed_decisions_reach_stack_and_script_deadlines(ordinary):
    from iag.agent.tools import ToolCall
    from iag.platform.office_tasks import scope
    f = ordinary
    f.call("empires/0/config", {"roles": {"economy": {"model": {
        "model": "minister", "base_url": "http://127.0.0.1:1"}}}})
    agents = f.service.agents
    router = agents._router(0)
    def popup(ident, count):
        detail = {"expire_date": "2233.01.01"}
        if count is not None:
            detail["quotation"] = {"choices": [{"option": i} for i in range(count)]}
        return ("economy", f"event/{ident}/story", "select_event_option", json.dumps(detail))
    router.observe("game/events", [popup(59, None), popup(60, 1), popup(61, 2), popup(62, 2)],
                   "2232.12.01", notify=False)
    f.service.store.put(scope(f.service, 0, "event_orders"), "62", {"manual": True})
    tools = {t.name: t.handler for t in agents._tools(0, "economy")}
    def invoke(name, **args):
        return tools[name](args, ToolCall(agents.key(0, "economy"), "turn", name, name, lambda: False))
    assert [e["event_id"] for e in invoke("work_stack")["items"]] == ["event/61/story"]
    result = invoke("run_python", code="result = 42")
    assert result["event_update"]["decide_first"] == [{"id": "event/61/story", "expires": "2233.01.01"}]
    router.resolve("economy", "event/61/story")
    assert "event_update" not in invoke("run_python", code="result = 43")


def test_foreign_office_closes_mail_on_received_reply(ordinary, monkeypatch):
    from uuid import uuid4
    from iag.agent.tools import ToolCall
    from iag.platform.tests.test_byoa_actions import simulator_broker

    f = ordinary
    service = f.service
    simulator_broker(f, monkeypatch)
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    f.call("settings", {"autonomy_enabled": True})
    for country in (0, 1):
        f.call(f"empires/{country}/config", {"roles": {"diplomacy": {"model": {
            "model": f"minister-{country}", "base_url": "http://127.0.0.1:1"}}}})
    f.call("bridge/execution-grants", {"session_id": service.session_id, "country_id": 0,
                                       "action_type": "start_research", "enabled": True})
    agents = service.agents

    def invoke(country, name, role="diplomacy", **args):
        tool = next(t for t in agents._tools(country, role) if t.name == name)
        return tool.handler(args, ToolCall(agents.key(country, role), uuid4().hex, uuid4().hex, name, lambda: False))

    assert all(t.name != "mail_send" for t in agents._tools(0, "supreme_leader"))
    first = invoke(1, "mail_send", to_country_id=0, content="Can you hear us?")
    assert first["delivered"]
    agents.mail_work(0, service.observations.game_date)
    key = first["mail_id"]
    report = invoke(0, "work_stack", event_id="mail/" + key, result="Request permission to confirm.")
    assert report["external_reply_sent"] is False
    undecided = invoke(0, "work_stack", role="supreme_leader", event_id=report["awaiting_confirmation"],
                       result="Archived")
    assert undecided["status"] == "open" and "mail_disposition" in undecided["next"]
    assert key not in service.store.get("mail_reports/" + agents.history.scope, "0", {})
    invoke(0, "work_stack", role="supreme_leader", event_id=report["awaiting_confirmation"], result="Approved",
           mail_disposition="reply")
    bucket = agents._router(0).buckets["diplomacy"]
    assert [e.event_id for e in bucket.bucket if "Approved" in e.detail] == ["mail/" + key]
    assert "mail/" + key not in bucket.delivered
    assert not [e for e in service.store.events_after(service.session_id, (0,)) if e["kind"] == "diplomatic_mail_settled"]
    with pytest.raises(ValueError):
        invoke(0, "mail_send", reply_to=key, to_country_id=1, content="Ambiguous")
    reply = invoke(0, "mail_send", reply_to=key, content="Confirmed.")
    assert reply == invoke(0, "mail_send", reply_to=key, content="Confirmed.")
    assert not any(e.event_id == "mail/" + key for e in bucket.bucket)
    gm = service.diplomacy()._service
    assert len(gm.outbox) == 2
    assert gm.notes[-1]["mail"]["replyTo"] == key
    assert gm.notes[-1]["received_event_id"] == reply["received_event_id"]
    agents.mail_work(1, service.observations.game_date, planned=f"mail:{reply['mail_id']}:1")
    pending = service.async_runtime.run(service.diplomacy().pending_triggers(1))
    assert any(t["id"] == f"mail:{reply['mail_id']}:1" for t in pending)
    assert not service.async_runtime.run(service.diplomacy().model_invocations(1))
    before = len(gm.notes)
    note = "mail/" + reply["mail_id"]
    reported = invoke(1, "work_stack", event_id=note, result="Receipt acknowledged.")
    invoke(1, "work_stack", role="supreme_leader", event_id=reported["awaiting_confirmation"],
           result="File this acknowledgment.", mail_disposition="archive")
    agents.mail_work(1, service.observations.game_date)
    assert not any(e.event_id == note for e in agents._router(1).buckets["diplomacy"].bucket)
    assert len(gm.notes) == before
    assert not any(t["id"] == f"mail:{reply['mail_id']}:1"
                   for t in service.async_runtime.run(service.diplomacy().pending_triggers(1)))
    assert gm.identities["0"].control == "human"


def test_ordinary_claim_pause_resume_release_and_meeting_history(ordinary, monkeypatch):
    f = ordinary
    service = f.service
    from iag.platform.tests.test_byoa_actions import simulator_broker
    simulator_broker(f, monkeypatch)
    assert not f.call("bridge/overview")["diplomacy"]["available"]
    view = f.call(ROUTE)
    assert view["available"], view
    assert all(row["state"] == "released" and row["country_id"] != 0 for row in view["empires"])
    claim = request(view, "claim")
    assert f.call(ROUTE, claim)["state"] == "active"
    f.call(ROUTE, claim, status=403)
    assert [c for c in f.lanes.control_calls if c[1] != "status"] == [(1, "claim")]
    assert service._managed_actor_ready(1)
    assert service.execution_config(1)["execution_authorized"]
    assert f.call("bridge/overview")["diplomacy"]["counterparts"] == 1
    assert service.modules.status()["modules"][0]["loaded"], service.errors
    f.call("empire_selection", {"manage_player": True, "player_country_id": 0})
    f.call("empires/1/config", {"roles": {"diplomacy": {"model": {
        "model": "fixture-diplomacy", "base_url": "http://127.0.0.1:1"}}}})
    assert not service._diplomacy_dialogue_selected(1)
    f.call("settings", {"autonomy_enabled": True, "autonomy": {"wake_months": {"diplomacy": 0}}})
    assert service._diplomacy_dialogue_selected(1)
    assert service.execution_config(1)["execution_authorized"]
    assert f.call("diplomacy/0")["participant_country_ids"] == ["0", "1"]
    reply = {"recipients": ["0"], "msg_type": "message", "content": "AI note"}
    models = []

    def answer(endpoint, messages, **kwargs):
        if any(t["function"]["name"] == "work_stack" for t in kwargs.get("tools") or ()):
            return {"content": "Review complete."}
        models.append(endpoint.model_id)
        return {"content": json.dumps({
            "title": "Consider the note", "objective": "Send a reply", "evidence_basis": [],
            "tasks": [{"node_id": "reply", "title": "Respond", "due": "immediate", "depends_on": [],
                       "action": {"action_type": "diplomacy_action",
                                  "arguments": {"action": "mail_send", "payload": reply}}}],
        })}

    def respond(count):
        assert not f.call("tick", {}).get("reason")
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            jobs = [j for j in list(service.jobs.values()) if j["kind"] == "ai_diplomacy"]
            if len(jobs) == count and all(j["state"] in {"completed", "failed"} for j in jobs):
                assert all(j["state"] == "completed" for j in jobs), jobs
                return
            time.sleep(.05)
        raise AssertionError(jobs)

    service.completion_fn = answer
    message = {"action": "mail_send", "recipients": ["1"], "content": "Player note"}
    f.call("diplomacy/0", message)
    respond(1)
    proposal = f.call("diplomacy/0", {**message, "msg_type": "proposal", "content": "Council proposal",
        "payload": {"proposalType": "alliance", "terms": {"agenda": "Talk"},
                    "expiresAfter": {"year": 2232, "month": 1, "day": 1}}})
    assert not proposal["game_actions"]
    reply.update(content="AI response", msg_type="response", reply_to=proposal["mail_id"], payload={"decision": "accept"})
    respond(2)
    assert models == ["fixture-diplomacy"] * 2
    service.async_runtime.run(service._diplomacy.close())
    service._diplomacy = None
    archive = json.dumps(f.call("diplomacy/0"))
    assert all(text in archive for text in ("Player note", "AI note", "Council proposal", "AI response"))
    f.runtime.paused = False
    service._desktop_window = (time.monotonic(), False)
    assert f.call(ROUTE, request(f.call(ROUTE), "pause"))["state"] == "decision_paused"
    assert not f.call("bridge/overview")["diplomacy"]["available"]
    resume = request(f.call(ROUTE), "resume")
    assert f.call(ROUTE, resume)["state"] == "active"
    f.call(ROUTE, resume, status=403)  # this operation no longer matches the current state
    assert f.call(ROUTE, request(f.call(ROUTE), "release"))["state"] == "released"
    assert not service.empire_enabled(1) and not service.managed_reload_environment()
    assert not f.call("bridge/overview")["diplomacy"]["available"]
    assert [c for c in f.lanes.control_calls if c[1] != "status"] == [
        (1, op) for op in ("claim", "pause", "resume", "release")]
    assert not f.runtime.posts


def test_stale_or_ineligible_control_and_multiplayer_never_submit(ordinary):
    f = ordinary
    view = f.call(ROUTE)
    assert view["available"], view
    claim = request(view, "claim")
    for edit in ({"scope": "other"}, {"country_id": 0}, {"country_id": 999},
                 {"player_country_id": 1}, {"session_id": "other"}):
        f.call(ROUTE, {**claim, **edit}, status=403)
    for flag in (True, None):
        f.declaration["test_instance_only"] = flag
        assert f.call(ROUTE)["empires"] == []
        f.call(ROUTE, claim, status=400)
    f.declaration["test_instance_only"] = False
    f.runtime.guard.update(write_allowed=False, sticky_locked=True, reason="multiplayer_locked")
    locked = f.call(ROUTE)
    assert locked == {"available": False, "reason": "multiplayer_locked", "empires": []}
    f.call(ROUTE, claim, status=403)
    assert not f.lanes.control_calls


def test_ordinary_restored_claim_needs_explicit_adoption_then_resume(ordinary):
    f = ordinary
    service = f.service
    service.store.put("modules", "galaxy_meeting", {"enabled": False})
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    assert not f.call("bridge/overview")["diplomacy"]["available"]
    assert service.managed_reload_environment()["OGAS_MANAGED_EMPIRE_CLAIMS_FILE"]
    old = request(f.call(ROUTE), "release")
    f.lanes.rows[1].update(state="decision_paused", claim_sequence=2)
    f.call(ROUTE, old, status=403)
    assert not service._managed_actor_ready(1)
    view = f.call(ROUTE)
    assert next(row for row in view["empires"] if row["country_id"] == 1)["state"] == "reconcile"
    assert f.call(ROUTE, request(view, "claim"))["state"] == "decision_paused"
    assert not service._managed_actor_ready(1)
    assert f.call(ROUTE, request(f.call(ROUTE), "resume"))["state"] == "active"
    assert service.execution_config(1)["execution_authorized"]


def test_loader_only_receives_explicit_local_claims_file(monkeypatch):
    key = "OGAS_MANAGED_EMPIRE_CLAIMS_FILE"
    monkeypatch.setenv(key, "foreign")
    seen = []
    def run(argv, **kwargs):
        seen.append(kwargs["env"].get(key))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(launch_host.subprocess, "run", run)
    host = launch_host.SystemLaunchHost()
    host.run_loader(["loader"], timeout=1)
    host.run_loader(["loader"], timeout=1, claims_file="own")
    assert seen == [None, "own"] and os.environ[key] == "foreign"


@pytest.mark.parametrize("persisted", [False, True])
def test_restarted_single_player_cannot_claim_after_multiplayer_revocation(ordinary, persisted):
    from iag.harness import AgentHarness

    f = ordinary
    s = f.service
    claim = request(f.call(ROUTE), "claim")
    if persisted:
        from iag.harness.storage import HarnessStore
        store = HarnessStore(s.data_dir / "harness.sqlite3")
        with store.connect(immediate=True) as db:
            db.execute("INSERT INTO intents VALUES ('i', 'k', ?, '0', 'military', 'p', 'n', 'submitting', "
                       "'{}', NULL, NULL, 'now', 'now')", (s.session_id,))
        store.revoke_session_autonomy(s.session_id, reason="multiplayer_host_attempt")
    else:
        s._harness = s._harness or AgentHarness(s.data_dir / "harness.sqlite3")
        s._harness.revoke_autonomy("previous", "multiplayer_host_attempt")
    assert s._autonomy_revocation_reason() == "multiplayer_host_attempt"
    assert s._require_own_runtime()["write_allowed"] is True
    f.call(ROUTE, claim, status=403)
    assert not f.lanes.control_calls
    assert f.call(ROUTE) == {"available": False, "reason": "multiplayer_locked", "empires": []}


def test_revoked_managed_controls_only_release_the_acknowledged_ai(ordinary):
    from iag.harness import AgentHarness
    from iag.platform.session_policy import SessionWriteDenied
    from iag.platform.tests.test_managed_automatic_turn import ManagedPauseTransport

    f, s = ordinary, ordinary.service
    s.automatic_turn.available = True
    s.automatic_turn.transport = ManagedPauseTransport(f.runtime)
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    grant = dict(session_id=s.session_id, country_id=1, action_type="start_research", enabled=True)
    f.call("bridge/execution-grants", grant)
    original = f.call(ROUTE)
    setting = dict(session_id=s.session_id, country_id=1, campaign_id=s.automatic_turn.scope(1))
    s._harness = s._harness or AgentHarness(s.data_dir / "harness.sqlite3")
    s._harness.revoke_autonomy("previous", "multiplayer_host_attempt")
    for op in ("claim", "resume", "pause", "retry_restore"):
        f.call(ROUTE, request(original, op), status=403)
    for enabled in (True, False):
        f.call("bridge/automatic-pause", {**setting, "enabled": enabled}, status=403)
        f.call("bridge/execution-grants", {**grant, "enabled": enabled}, status=403)
    assert not s._managed_actor_ready(1)
    assert s._desktop_execution_reason(0) == "multiplayer_locked"
    assert s.automatic_turn.context(0, operator=True) is None
    assert s.automatic_turn.context(0, operator=True, read_only=True)
    f.call("launch/empire-designs", {"restore": True}, status=403)
    f.call("launch/empire-designs", {"key": "x", "spawn_enabled": True}, status=403)
    with pytest.raises(SessionWriteDenied, match="multiplayer_locked"):
        s.launch_game({"continue_last_save": True})
    f.call("bridge/automatic-pause", {**setting, "country_id": 0, "enabled": True}, status=403)
    f.call("bridge/execution-grants", {**grant, "country_id": 0}, status=403)
    with pytest.raises(SessionWriteDenied, match="multiplayer_locked"):
        s.submit({**grant, "country_id": 0, "role":"economy", "application_id":"economy_governance", "arguments":{}})
    for action in ("save", "pause", "resume", "speed", "run_until", "menu", "load", "new", "create", "edit", "delete"):
        f.call("launch/single-player", dict(action=action, authorize=action, confirm=True, id="c"*32), status=403)
    with pytest.raises(SessionWriteDenied, match="multiplayer_locked"):
        s.submit({**grant, "role":"economy", "application_id":"economy_governance", "arguments":{}})
    locked = f.call(ROUTE)
    assert locked["release_only"]
    assert [(r["country_id"],r["operations"]) for r in locked["empires"]] == [(1, ["release"])]
    assert f.call(ROUTE, request(locked, "release"))["state"] == "released"
    assert [c for c in f.lanes.control_calls if c[1] != "status"] == [(1, "claim"), (1, "release")]


def test_old_save_overrides_preload_autosave_until_next_write(ordinary):
    f, service = ordinary, ordinary.service
    original = service.observations.original
    day = service.observations.game_date
    advance(f, 30, name="newer.sav")
    service.observe()
    assert service.observations.game_date != day
    f.runtime.date = day
    service.follow_loaded_save(original)
    service.observe()
    assert service.observations.original == original
    assert service.observations.game_date == day
    next_save = advance(f, 1, name="after.sav")
    service.observe()
    assert service.observations.original == next_save
    assert service.observations.game_date == f.runtime.date


def test_missing_claim_on_loaded_world_offers_reclaim(ordinary):
    f = ordinary
    f.call(ROUTE, request(f.call(ROUTE), "claim"))
    old = request(f.call(ROUTE), "release")
    f.lanes.rows.clear()
    key = "managed_empires/" + f.service.session_id
    saved = f.service.store.get(key, "1")
    f.service.store.put(key, "1", {**saved, "world_generation": 1})
    view = f.call(ROUTE)
    row = next(r for r in view["empires"] if r["country_id"] == 1)
    assert (row["state"], row["operations"]) == ("expired", ["claim"])
    f.call(ROUTE, old, status=403)
    assert f.call(ROUTE, request(view, "claim"))["state"] == "active"


def test_first_claim_refused_by_the_game_is_not_shown_as_a_stale_claim(ordinary):
    from iag.stellaris.execution.native_runtime import NativeRuntimePrePostRejection
    f = ordinary

    def refuse(**_):
        raise NativeRuntimePrePostRejection("Managed control rejected: actor_control_ai_identity_mismatch")

    original = f.lanes.managed_empire_control
    f.lanes.managed_empire_control = refuse
    with pytest.raises(AssertionError, match="actor_control_ai_identity_mismatch"):
        f.call(ROUTE, request(f.call(ROUTE), "claim"))
    saved = f.service.store.get("managed_empires/" + f.service.session_id, "1")
    assert saved["desired"] is False and saved["pending_operation"] is None
    assert "actor_control_ai_identity_mismatch" in saved["error"]
    row = next(r for r in f.call(ROUTE)["empires"] if r["country_id"] == 1)
    assert row["state"] not in {"expired", "reconcile"} and "claim" in row["operations"]
    f.lanes.managed_empire_control = original
    assert f.call(ROUTE, request(f.call(ROUTE), "claim"))["state"] == "active"
