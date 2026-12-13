"""Department ownership, plan admission and governor windows through the desktop backend."""
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from apps.desktop.tests.acceptance.simulation import RESEARCH
from iag.platform.tests.test_automatic_turn import advance, establish, next_window, ready_fixture
from iag.platform.tests.test_desktop_execution import desktop_backend
from iag.platform.tests.test_launch import install
from iag.platform.tests.test_read_only_planning import wait_job


def external(f, *, mode, department=None, register=True):
    issued = f.call("byoa/tokens", {"country_id": 0, "profile": "empire_read", "mode": mode,
                                  "department": department, "label": "participant"}, status=201)
    token, registration = issued["token"], None
    if register:
        registration = f.call("byoa/registrations", {"country_id": 0, "department": department,
                                                    "token_id": token["token_id"]}, status=201)["registration"]

    def call(path, body=None, *, delegate=True, status=200):
        root = "/api/byoa/delegate/v1/" if delegate else "/api/byoa/v1/"
        request = Request(f.call.origin + root + path, data=json.dumps(body).encode() if body is not None else None,
                          headers={"Authorization": "Bearer " + issued["bearer"], "Content-Type": "application/json"})
        try:
            with urlopen(request, timeout=15) as response:
                code, payload = response.status, json.load(response)
        except HTTPError as error:
            with error:
                code, payload = error.code, json.load(error)
        assert code == status, (path, code, payload.get("code"))
        return payload

    return call, registration, issued


def saved_research_option(f):
    path = advance(f, 0, name="delegate-research.sav")
    with ZipFile(path) as archive:
        meta, text = archive.read("meta"), archive.read("gamestate").decode()
    # The simulator's before-save has an explicitly empty slot with one valid option.
    import re
    text, count = re.subn(r"(?ms)^   physics_queue=\n.*?^   \}\n", "", text, count=1)
    assert count == 1
    text = re.sub(r"tech_status=\s*\{", 'tech_status=\n  {\n    alternatives=\n    {\n      physics=\n      {\n        "' +
                  RESEARCH["technology_id"] + '"\n      }\n    }', text, count=1)
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", text)
    return path


def prepare_delegate(f, monkeypatch):
    _, native = establish(f, actions=("start_research",))
    saved_research_option(f)
    service = f.service
    monkeypatch.setattr(service, "rules", lambda: None)
    completed = []
    original = service.native_ports.prepare_action

    def validate(session, country, request):
        if request.action_type != "start_research":
            return original(session, country, request)
        assert f.runtime.paused
        assert all(request.arguments[k] == v for k, v in RESEARCH.items())
        offer = service.native_ports.adapters[request.application_id].service(session, country).query(request.action_type)
        completed.append(offer["instances"][0]["instance_id"])
        return request.model_copy(update={"arguments": {"instance_id": completed[-1]}})

    monkeypatch.setattr(service.native_ports, "prepare_action", validate)
    return native, completed


def wait_offer(call):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        if reviews := call("reviews")["reviews"]:
            return reviews[0]
        # Leave room in the production quota for the target, reply, and receipt.
        time.sleep(.35)
    raise AssertionError("Department review was not offered")


def draft(offer, instance, *, request_id="dep-1"):
    return {"request_id": request_id, "snapshot_id": offer["snapshot_id"], "outcome": "plan",
            "plan": {"title": "Economy review", "objective": "Start the observed Physics option",
                     "tasks": [{"node_id": "research", "title": "Select research", "due": "immediate",
                                "action": {"action_type": "start_research", "arguments": {"instance_id": instance}}}]}}


def test_delegate_persists_and_uses_existing_scheduler_broker_and_save(desktop_backend, monkeypatch):
    f = desktop_backend
    native, compiled = prepare_delegate(f, monkeypatch)
    economy, registration, _ = external(f, mode="department_delegate", department="economy")
    unregistered, _, _ = external(f, mode="department_delegate", department="military", register=False)
    assert f.service.tick()["state"] == "automatic_planning"
    offer = wait_offer(economy)
    assert offer["department"] == "economy"
    assert unregistered("reviews") == {"reviews": []}
    base = "reviews/" + offer["review_id"]
    assert unregistered(base, status=404)["code"] == "review_not_found"
    assert economy(base + "/targets?action_type=move_fleet", status=403)["code"] == "action_outside_department"
    target, = economy(base + "/targets?action_type=start_research")["instances"]
    assert target["parameters"]["technology_id"] == RESEARCH["technology_id"]
    body = draft(offer, target["instance_id"])
    bad = json.loads(json.dumps(body))
    bad["plan"]["tasks"][0]["action"]["action_type"] = "move_fleet"
    assert economy(base + "/result", bad, status=403)["code"] == "action_outside_department"
    bad = {**body, "evidence_refs": [{"kind": "colony", "value": 2140000000}]}
    assert economy(base + "/result", bad, status=422)["code"] == "ungrounded_evidence"
    receipt = economy(base + "/result", body)
    assert receipt["state"] in {"received", "planned"}
    assert economy(base + "/result", body)["request_id"] == "dep-1"
    assert economy(base + "/result", {**body, "outcome": "no_change", "plan": None}, status=409
                   )["code"] == "request_id_conflict"
    result = next_window(f.service)
    assert result["window"]["submitted"] == len(compiled) == len(f.runtime.posts) == 1
    assert native.calls.count("pause") == 1
    assert economy("receipts/dep-1", delegate=False)["receipts"][0]["state"] == "accepted"
    advance(f, 1, research=True)
    f.service.tick(run_models=False)
    external_receipt = economy("receipts/dep-1", delegate=False)
    assert external_receipt["receipts"][0]["state"] == "verified"
    assert external_receipt["receipts"][0]["receipt"]["verified"]
    assert f.call("byoa/registrations/" + registration["registration_id"], method="DELETE")["state"] == "revoked"


def test_external_review_and_tool_catalog_use_only_external_contract(desktop_backend, monkeypatch):
    from iag.platform.byoa_mcp import tool_catalog

    f = desktop_backend
    prepare_delegate(f, monkeypatch)
    config = f.service.empire_config(0)
    config["roles"]["economy"]["system_prompt"] = "Retain a mineral reserve."
    f.call("empires/0/config", {"roles": config["roles"]})
    economy, _, _ = external(f, mode="department_delegate", department="economy")
    assert f.service.tick()["state"] == "automatic_planning"
    offer = wait_offer(economy)
    try:
        assert offer["player_message"] == ""
        assert offer["trigger"] == "periodic"
        assert "Retain a mineral reserve." in offer["player_directive"]
        assert "Economy alone owns all technology routes" in offer["department_instructions"]
        catalog = economy("tools", delegate=False)
        assert "review_result" in {tool["name"] for tool in catalog["tools"]}
        external_text = json.dumps([offer, catalog, tool_catalog()]).casefold()
        for internal in ("prepare_plan_task", "inspect_saved_targets", "finalize_plan", "search_tools",
                         "publish each independent task", "harness"):
            assert internal not in external_text
    finally:
        economy(f"reviews/{offer['review_id']}/result", {
            "request_id": "r9-no-change", "snapshot_id": offer["snapshot_id"], "outcome": "no_change",
        })


def test_absent_delegate_no_internal_fallback_and_revocation_restores_model(desktop_backend, monkeypatch):
    f = desktop_backend
    native, compiled, entered, release = ready_fixture(f, monkeypatch, actions=("start_research",))
    call, registration, _ = external(f, mode="department_delegate", department="economy")
    turn = f.service.automatic_turn
    key = turn.scope(0)
    assert f.service.tick()["state"] == "automatic_planning"
    offer = wait_offer(call)
    batch = turn.batch
    batch.deadline = time.monotonic() - 1
    f.service.byoa.participants.notify()
    batch.futures[0].result(timeout=5)
    assert call("reviews/" + offer["review_id"])["state"] == "absent"
    assert not entered[0].is_set()
    assert not compiled and not f.runtime.posts and "pause" not in native.calls
    assert call("reviews/" + offer["review_id"] + "/result", {
        "request_id": "too-late", "snapshot_id": offer["snapshot_id"], "outcome": "no_change",
    }, status=409)["code"] == "review_not_open"
    f.call("byoa/registrations/" + registration["registration_id"], method="DELETE")
    turn.step(run_models=False)
    f.service.store.put("automatic_turn", key, {})
    harness = f.service.harness(0)
    harness.store.set_state(f.service.session_id, "0", harness.CADENCE_KEY, None)
    assert f.service.tick()["state"] == "automatic_planning"
    try:
        assert entered[0].wait(4)
    finally:
        release[0].set()


def test_delegate_manual_review_and_military_cannot_take_research(desktop_backend, monkeypatch):
    f = desktop_backend
    class EmptyInstallParser:
        identity = "empty-delegate-fixture"

        def parse(self, *_args, **_kwargs):
            raise AssertionError("This ownership fixture has no game script files")

        def close(self):
            pass

    # This test's installation contains no game definitions. Keep the real empty
    # RuleService, without a network-dependent dotnet project build. Parser
    # integration is covered separately; the assertions below exercise admission.
    monkeypatch.setattr("iag.rules.service.make_parser", lambda _: EmptyInstallParser())
    establish(f, actions=("move_fleet",), enabled=False)
    military, _, _ = external(f, mode="department_delegate", department="military")
    f.runtime.paused = True
    f.service._poll_session()
    # Index fixture rules before timing the asynchronous review exchange. Rule
    # indexing has its own tests and can outlast wait_offer on a loaded host.
    f.service.rules()
    job = f.call("empires/0/chat", {"role": "military", "message": "Assess the fleet and wait."})
    offer = wait_offer(military)
    assert offer["player_message"] == "Assess the fleet and wait."
    review = "reviews/" + offer["review_id"]
    assert military(review + "/targets?action_type=start_research", status=403)["code"] == "action_outside_department"
    started = draft(offer, "not-a-real-handle", request_id="wrong-department")
    assert military(review + "/result", started, status=403)["code"] == "action_outside_department"
    reply = {"request_id": "military-wait", "snapshot_id": offer["snapshot_id"], "outcome": "no_change"}
    assert military(review + "/result", reply)["request_id"] == "military-wait"
    wait_job(f.call, job)
    assert military(review)["state"] == "no_change"
    assert not f.runtime.posts and f.completion.calls == 0


@pytest.mark.parametrize("finish", ["complete", "complete_first", "timeout", "disconnect"])
def test_governor_window_wait_is_independent_of_department_worker(desktop_backend, monkeypatch, finish):
    f = desktop_backend
    _, native = establish(f, actions=("start_research",))
    view, registration, issued = external(f, mode="empire_governor")
    service = f.service
    turn = service.automatic_turn
    key = turn.scope(0)
    prefs = turn.settings(key)
    service.store.put("automatic_turn_settings", key, {**prefs, "timeout_seconds": 2 if finish == "timeout" else 8})
    dispatch_started, dispatch_release = threading.Event(), threading.Event()

    def department_dispatch(*args):
        dispatch_started.set()
        if finish == "complete_first":
            assert dispatch_release.wait(6)
        return {"department_finished": True}

    monkeypatch.setattr(service, "_dispatch_automatic_review", department_dispatch)
    with ThreadPoolExecutor(max_workers=1) as executor:
        running = executor.submit(service.tick)
        try:
            assert dispatch_started.wait(5)
            status = view("window", delegate=False)
            assert status["participant_state"] == "waiting" and status["open"] and not running.done()
            if finish in {"complete", "complete_first"}:
                assert view("observation", delegate=False)["country_id"] == 0
                quote = view("quote", {"action_type": "start_research", "target": RESEARCH}, delegate=False)
                assert quote["status"] == "native_valid" and len(quote["instances"]) == 1
                assert view("actions", {"request_id": "no-action", "action_type": "start_research", "instance_id": "x"},
                            delegate=False, status=403)["code"] == "submit_actions_profile_required"
                sequence = status["window_seq"]
                assert view(f"windows/{sequence}/complete", {}, delegate=False)["participant_state"] == "complete"
                if finish == "complete_first":
                    assert view("window", delegate=False)["participant_state"] == "complete" and not running.done()
                    assert view(f"windows/{sequence}/complete", {}, delegate=False)["participant_state"] == "complete"
            elif finish == "disconnect":
                f.call("byoa/tokens/" + issued["token"]["token_id"], method="DELETE")
        finally:
            dispatch_release.set()
        result = running.result(timeout=10)
    assert result["window"]["phase"] == "resumed"
    assert native.calls.count("pause") == native.calls.count("resume") == 1
    assert not f.runtime.posts
    if finish in {"timeout", "disconnect"}:
        expected = "timed_out" if finish == "timeout" else "token_unavailable"
        row, = f.call("byoa/registrations")["registrations"]
        assert (row["state"], row["reason"]) == ("paused", expected)
    else:
        assert view("window", delegate=False)["participant_state"] == "ready"
