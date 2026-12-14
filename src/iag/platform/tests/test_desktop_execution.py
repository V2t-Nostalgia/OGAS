"""An authenticated fixture backend, synthetic saves and a simulated Windows runtime."""
from __future__ import annotations

import hashlib
import json
import time
from types import SimpleNamespace

import pytest

from iag.platform import launch_host, native_composition, service as platform_module
from iag.platform.tests._edition_fixture import seal_edition
from apps.desktop.tests.acceptance.simulation import (
    BOUND, OTHER, RESEARCH, BUILD, MOVE, TARGETS, Model, SimulatedApplication, SimulatedRuntime, save,
)
from iag.platform.tests.test_campaign_binding import runtime_payload
from iag.platform.tests.test_launch import (
    SUCCESS, FakeHost, answer, install, platform,
)
from iag.platform.tests.test_read_only_planning import platform_api, wait_job
from iag.stellaris.execution import native_runtime
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS


@pytest.fixture
def desktop_backend(install, tmp_path, monkeypatch):
    world, paths = install
    package, = paths.runtime_dir.iterdir()
    manifest = json.loads((package / "native_pe_manifest.json").read_text(encoding="utf-8"))
    manifest["game_version"] = "4.6.0"
    (package / "native_pe_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    seal_edition(package)
    runtime = SimulatedRuntime("sha256:" + manifest["binary"]["sha256"])
    runtime.pause_control_status = lambda **_: {
        "schema": "ogas.pause_control.v1", "paused": runtime.paused, "open_events": None,
    }
    completion = Model()
    monkeypatch.setattr(platform_module, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(launch_host, "wait_for_pipe", lambda _pipe: True)
    monkeypatch.setattr(native_runtime, "NativeRuntimeClient", lambda *_args, **_kw: runtime)
    monkeypatch.setattr(native_composition, "build_native_play_service",
                        lambda *args: SimulatedApplication(runtime, *args))
    from iag.applications import native_discovery
    monkeypatch.setattr(native_discovery, "query_native_actions",
                        lambda service, action_type, **kw: service.query(action_type, **kw))
    service = platform(tmp_path, install, FakeHost(world, loader=answer(0, **SUCCESS)),
                       windows_desktop=True, completion_fn=completion, guard_probe=lambda _: runtime.guard)
    service._campaign_probe = lambda _: runtime_payload(service, save_dir=runtime.campaign, date=runtime.date)
    service.save_settings({"autonomy_enabled": False})
    root = tmp_path / "saves" / BOUND
    with platform_api(service) as call:
        yield SimpleNamespace(call=call, service=service, root=root, runtime=runtime,
                              completion=completion, paths=paths)


def revoke_all(f, session_id, country=0):
    f.service.store.put("desktop_grants/" + session_id, str(country), [])
    f.service.store.put("player_event_categories/" + session_id, str(country), [])


def signed_in(f, *, revoked=True):
    path = save(f.root, "manual.sav")
    result = wait_job(f.call, f.call("identity/inspect", {"save_path": str(path), "follow_latest": True}))
    assert f.call("identity/confirm", {"country_id": 0})["identity"]["verified"]
    f.call("empire_selection", {"manage_player": True, "player_country_id": 0})
    if revoked:
        # These tests grant one action at a time, so they start from a page the player turned off.
        revoke_all(f, result["session_id"])
    f.call("empires/0/config", {"roles": {
        role: {"model": {"model": f"fixture-{role}", "base_url": "http://127.0.0.1:1"}}
        for role in ("economy", "military")}})
    return {"session_id": result["session_id"], "country_id": 0}


def launch(f):
    selection = f.call("launch/preflight")["edition_selection"]
    assert selection["selected"]["status"] == "adaptation_baseline"
    assert selection["selected"]["game_version"] == "4.6.0"
    playset = f.call("playsets", {"name": "Fixture unmodded", "mods": [], "make_current": True})
    result = wait_job(f.call, f.call("launch", {"playset_id": playset["playset_id"]}))
    assert result["status"] == "launched", result


def grant(f, scope, action, enabled=True, *, status=200):
    return f.call("bridge/execution-grants", {**scope, "action_type": action, "enabled": enabled}, status=status)


def chat(f, role):
    return wait_job(f.call, f.call("empires/0/chat", {"role": role, "message": "Review and act on the fixture."}))


def states(f):
    return {row["action_type"]: row for row in f.call("bridge/executions")["executions"]}


def test_test_instance_pack_cannot_extend_release_grants(desktop_backend):
    f = desktop_backend
    package, = f.paths.runtime_dir.iterdir()
    seal_edition(package, actions=("start_research", "market_buy_resource", "build_mining_station"))
    launch(f)
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    execution = f.call("status")["session"]["desktop_execution"]
    assert {row["action_type"] for row in execution["actions"] if row["supported"]} == {"start_research"}
    assert grant(f, scope, "market_buy_resource", status=403)["error"] == "edition_action_unavailable"
    assert not f.runtime.posts

    # The acceptance backend gets the same checked package through its private entry point.
    f.service._desktop_qualification = True
    assert f.call("status")["session"]["desktop_execution"]["granted_actions"] == []
    assert grant(f, scope, "market_buy_resource")["granted_actions"] == ["market_buy_resource"]
    assert grant(f, scope, None, False)["granted_actions"] == []
    assert not f.runtime.posts


def test_windows_fleet_quotes_use_player_revealed_hyperlanes():
    ships = [{"fleet_id": 3, "movement": {"current_system_id": 7}}]
    visible = {"game_date": "2201.04.01", "snapshot_id": "same-save",
               "domains": {"military": {"fleets": ships, "systems": [{"system_id": 7, "hyperlane_neighbors": []}]}}}
    sections = {"country": {0: "\n\tterra_incognita={\n\t\tsystems={ 7 25 }\n\t}\n"},
                "galactic_object": {7: "", 25: "", 107: ""}}
    raw = [{"system_id": 7, "hyperlane_neighbors": [25, 107], "planet_ids": [10]},
           {"system_id": 25, "hyperlane_neighbors": [7], "planet_ids": [99]}]
    snapshot = SimpleNamespace(identity=SimpleNamespace(sha256="same-save"),
                               index=SimpleNamespace(numeric_map=sections.__getitem__),
                               fleet_profile=lambda **_: {"systems": raw})
    backend = SimpleNamespace(session_id="owned", _campaign_binding={"state": "bound"},
                              observations=SimpleNamespace(snapshot=snapshot),
                              require_scope=lambda *_: None, visible=lambda _: visible)

    quote = platform_module.PlatformService._windows_fleet_observation(backend, 0)

    assert quote["save_sha256"] == "same-save"
    assert quote["profiles"] == {"fleets": ships, "systems": [{"system_id": 7, "hyperlane_neighbors": [25]}]}


def test_desktop_status_explains_different_save_and_loaded_rules(desktop_backend, monkeypatch):
    f = desktop_backend
    signed_in(f)
    f.call("tick", {"run_models": False})
    monkeypatch.setattr(platform_module, "read_save_meta", lambda _: {"version": "Corona Borealis v4.6.0"})
    rules = SimpleNamespace(package=SimpleNamespace(game_version="4.6.1"))
    with monkeypatch.context() as patch:
        patch.setattr(f.service, "_rules", rules)
        assert f.service.desktop_execution(0)["saved_rules_version_mismatch"] == {"save": "4.6.0", "rules": "4.6.1"}
        rules.package.game_version = "4.6.0"
        assert f.service.desktop_execution(0)["saved_rules_version_mismatch"] is None


def test_desktop_launch_to_autosave_with_model_queries_and_revoke(desktop_backend):
    f = desktop_backend
    launch(f)  # Launch from the login screen before even a save exists.
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    default = f.call("status")["session"]["desktop_execution"]
    assert default["paused"] is False and default["granted_actions"] == [] and default["reason"] is None
    assert default["schema"] == "ogas.authorization_catalog.v1"
    assert {group["department"] for group in default["groups"]} == {"economy", "military", "diplomacy"}
    assert {row["action_type"] for row in default["actions"]} == {
        action for action, entry in PRODUCT_ACTIONS.items() if entry.builds and entry.category_catalog is None
    }
    assert all(not row["default_enabled"] for row in default["actions"])
    assert [row["id"] for row in default["presets"]] == ["conservative", "standard", "all"]
    assert all(not row["applied"] for row in default["presets"])
    for action in TARGETS:
        assert action in grant(f, scope, action)["granted_actions"]
    assert f.call("empires/0/chat", {"role": "economy", "message": "Wait for pause."},
                  status=403)["error"] == "game_not_paused"
    assert not f.runtime.posts and f.completion.calls == 0
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    assert f.call("status")["session"]["desktop_execution"]["paused"] is True
    economy, military = chat(f, "economy"), chat(f, "military")
    assert economy["errors"] == military["errors"] == []
    assert economy["query_results"][0]["instances"][0]["building"] == BUILD["building_id"]
    assert military["query_results"][0]["instances"][0]["parameters"] == MOVE
    assert set(f.runtime.posts) == set(TARGETS)
    assert {row["raw_state"] for row in states(f).values()} == {"provisional_pending_save"}

    f.runtime.paused, f.runtime.date = False, "2231.05.01"
    auto = save(f.root, "autosave.sav", f.runtime.date, research=True, build=True, after=time.time() + 1)
    f.call("tick", {"run_models": False})
    rows = states(f)
    for action, expected in (("start_research", "confirmed_by_save"),
                             ("build_building", "confirmed_by_save"), ("move_fleet", "effect_refuted_by_save")):
        row = rows[action]
        assert row["raw_state"] == expected, row
        assert row["save_evidence"]["save_sha256"] == hashlib.sha256(auto.read_bytes()).hexdigest()
        assert row["save_evidence"]["save_name"] == "autosave.sav"
    assert len(f.runtime.posts) == 3

    f.runtime.paused = True
    tick = f.call("tick", {"run_models": False})
    for job in tick["jobs"]:
        wait_job(f.call, {"job": job})
    intents = f.call("empires/0/plans")["intents"]
    assert {i["request"]["action_type"]: i["state"] for i in intents} == {
        "start_research": "verified", "build_building": "verified", "move_fleet": "failed"}

    # A native rejection is distinct from a save disagreement.
    f.runtime.reject.add("move_fleet")
    assert not chat(f, "military")["errors"]
    receipts = f.call("bridge/executions")["executions"]
    assert any(r["raw_state"] == "rejected_before_post"
               and "Native IsValid" in r["error"] for r in receipts)
    # Global revoke is immediate in the API and existing plans cannot reach Post.
    assert grant(f, scope, None, False)["granted_actions"] == []
    f.runtime.reject.clear()
    assert chat(f, "military")["deferred"]
    assert len(f.runtime.posts) == 3


@pytest.mark.parametrize("case, reason", [("no_adapter", "adapter_required"),
    ("multiplayer", "multiplayer_locked"), ("mismatch", "campaign_identity_required")])
def test_desktop_refusals_do_not_reach_native_post(desktop_backend, case, reason):
    f = desktop_backend
    if case == "no_adapter":
        f.paths.game_exe.write_bytes(b"different synthetic build")
        playset = f.call("playsets", {"name": "Fixture", "mods": [], "make_current": True})
        result = wait_job(f.call, f.call("launch", {"playset_id": playset["playset_id"]}))
        assert result["status"] == "not_launched"
    else:
        launch(f)
    scope = signed_in(f)
    if case != "no_adapter":
        f.call("tick", {"run_models": False})
        grant(f, scope, "move_fleet")
        if case == "mismatch":
            f.runtime.campaign = OTHER
        else:
            f.runtime.guard.update(sticky_locked=True, write_allowed=False, reason="fixture_multiplayer")
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    assert f.call("status")["session"]["desktop_execution"]["reason"] == reason
    assert reason in grant(f, scope, "build_building", status=403)["error"]
    assert grant(f, scope, None, enabled=False)["granted_actions"] == []
    assert not f.runtime.posts and not f.runtime.binds


def test_scheduler_runs_granted_department_on_first_pause(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    assert f.call("tick", {})["jobs"] == []
    # The previous free-form authorization cannot enable Windows desktop Posts.
    f.call("empires/0/config", {"execution_authorized": True, "allowed_actions": ["*"]})
    assert f.call("status")["session"]["desktop_execution"]["granted_actions"] == []
    assert grant(f, scope, "start_research")["granted_actions"] == ["start_research"]
    f.call("settings", {"autonomy_enabled": True})
    assert f.call("tick", {})["reason"] == "game_not_paused"
    assert f.completion.calls == 0
    f.runtime.paused = True
    (job,) = f.call("tick", {})["jobs"]
    result = wait_job(f.call, {"job": job})
    assert not result["errors"]
    assert result["planned_roles"] == ["economy"]
    assert f.runtime.posts == ["start_research"]
    assert result["deferred"][0]["action_type"] == "build_building"
    assert grant(f, scope, None, False)["granted_actions"] == []
    assert f.call("tick", {})["jobs"] == []
    assert f.runtime.posts == ["start_research"]


def test_resuming_during_a_department_turn_waits_for_pause(desktop_backend, monkeypatch):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    grant(f, scope, "start_research")
    f.runtime.paused = True
    for job in f.call("tick", {"run_models": False})["jobs"]:
        wait_job(f.call, {"job": job})
    harness = f.service.harness(0)
    original = harness.tick

    def resume_before_harness_check(*args, **kwargs):
        f.runtime.paused = False
        return original(*args, **kwargs)

    monkeypatch.setattr(harness, "tick", resume_before_harness_check)
    payload = f.call("empires/0/chat", {"role": "economy", "message": "Review paused research."})
    path = "jobs/" + payload["job"]["job_id"]
    deadline = time.monotonic() + 10
    while (job := f.call(path))["state"] in {"queued", "running"}:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    assert job["state"] == "cancelled"
    assert job["error"] == "game_not_paused"
    assert job["_messages"]["error"]["key"] == "dept.state.waiting_pause"
    departments = f.call("bridge/overview")["departments"]
    assert {row["state"] for row in departments if row["configured"]} == {"waiting_pause"}
    assert not any(event["kind"] == "job_failed" for event in f.call("events")["events"])
    assert not f.runtime.posts

    f.runtime.guard.update(sticky_locked=True, write_allowed=False, reason="fixture_multiplayer")
    f.call("tick", {})
    departments = f.call("bridge/overview")["departments"]
    assert {row["state"] for row in departments if row["configured"]} == {"write_locked"}
    assert not f.runtime.posts


def test_grant_slow_reads_leave_platform_and_writer_locks_available(desktop_backend):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    service = f.service
    active, release = Event(), Event()
    original = service._guard_probe

    def slow_guard(pipe):
        active.set()
        assert release.wait(5)
        return original(pipe)

    service._guard_probe = slow_guard
    with ThreadPoolExecutor(max_workers=1) as pool:
        result = pool.submit(grant, f, scope, "start_research")
        try:
            assert active.wait(5)
            for lock in (service._lock, service.native_ports.lock):
                assert lock.acquire(timeout=1)
                lock.release()
            assert service.bridge.identity()["verified"]
        finally:
            release.set()
        assert result.result(timeout=5)["granted_actions"] == ["start_research"]
    assert not f.runtime.posts


def test_switch_save_then_grant_six_in_succession_without_blocking_poll(desktop_backend):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    f = desktop_backend
    package, = f.paths.runtime_dir.iterdir()
    seal_edition(package, actions=("start_research", "build_building", "move_fleet",
                                   "hire_official", "merge_fleets", "auto_research"))
    f.service._desktop_qualification = True
    launch(f)
    signed_in(f)
    f.call("tick", {"run_models": False})
    new_path = save(f.root, "after-switch.sav", build=True)
    inspected = wait_job(f.call, f.call("identity/inspect", {"save_path": str(new_path), "follow_latest": True}))
    f.call("identity/confirm", {"country_id": 0})
    f.call("empire_selection", {"manage_player": True, "player_country_id": 0})
    scope = {"session_id": inspected["session_id"], "country_id": 0}
    f.call("tick", {"run_models": False})
    service = f.service
    actions = [a["action_type"] for a in service.desktop_execution(0)["actions"]
               if a["supported"] and a["action_type"] != "select_event_option"][:6]
    assert len(actions) == 6
    probe = service._guard_probe
    entered, release = Event(), Event()
    def delayed(pipe):
        entered.set()
        assert release.wait(5)
        return probe(pipe)
    service._guard_probe = delayed
    with ThreadPoolExecutor(max_workers=1) as pool:
        for index, action in enumerate(actions):
            entered.clear()
            release.clear()
            result = pool.submit(grant, f, scope, action)
            try:
                assert entered.wait(5)
                for lock in (service._lock, service.native_ports.lock):
                    assert lock.acquire(timeout=1)
                    lock.release()
                assert service.bridge.identity()["verified"]
            finally:
                release.set()
            assert result.result(timeout=5)["granted_actions"] == sorted(actions[:index + 1])
    assert not f.runtime.posts


def test_changed_launch_during_grant_probe_cannot_install_old_evidence(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    service = f.service
    original = service._guard_probe

    def rebind(pipe):
        service._session_launch = dict(service._session_launch, launch_id="new-launch")
        return original(pipe)

    service._guard_probe = rebind
    assert grant(f, scope, "start_research", status=403)["error"] == "campaign_identity_required"
    assert service._desktop_grants(0) == []
    assert not f.runtime.posts


def test_grant_is_scoped_to_the_adapter_and_confirmed_player(desktop_backend):
    f = desktop_backend
    package, = f.paths.runtime_dir.iterdir()
    seal_edition(package, actions=("start_research",))
    launch(f)
    scope = signed_in(f)
    f.call("tick", {"run_models": False})
    assert grant(f, scope, "move_fleet", status=403)["error"] == "edition_action_unavailable"
    assert grant(f, {**scope, "session_id": "previous"}, "start_research", status=403)["error"] == "campaign_identity_required"
    assert grant(f, {**scope, "country_id": 1}, "start_research", status=403)["error"] == "campaign_identity_required"
    assert grant(f, scope, "start_research")["granted_actions"] == ["start_research"]
    assert not f.runtime.posts and not f.runtime.binds


def test_own_empire_starts_with_every_offered_action_and_saves_the_page_at_once(desktop_backend):
    f = desktop_backend
    launch(f)
    scope = signed_in(f, revoked=False)
    f.call("tick", {"run_models": False})
    execution = f.call("status")["session"]["desktop_execution"]
    offered = sorted(row["action_type"] for row in execution["actions"] if row["supported"])
    assert offered and execution["granted_actions"] == offered
    assert all(row["granted"] for row in execution["player_event_categories"])
    # Irreversible event choices are never part of a default or of "enable everything".
    assert execution["player_event_irreversible"]["granted"] is False

    probes = []
    original = f.service._guard_probe
    f.service._guard_probe = lambda pipe: probes.append(pipe) or original(pipe)
    kept = offered[:1]
    saved = f.call("bridge/execution-grants", {**scope, "grants": {"actions": kept, "event_categories": []}})
    assert saved["granted_actions"] == kept
    assert not any(row["granted"] for row in saved["player_event_categories"])
    assert probes == []  # Turning things off needs no fresh game evidence.

    restored = f.call("bridge/execution-grants", {**scope, "grants": {"actions": offered}})
    assert restored["granted_actions"] == offered
    assert len(probes) == 1  # One evidence read for the whole page, however many actions changed.
    assert f.call("bridge/execution-grants", {**scope, "grants": {"actions": ["not_an_action"]}},
                  status=400)["error"]
    unsupported = next(action for action, entry in PRODUCT_ACTIONS.items()
                       if entry.builds and entry.category_catalog is None and action not in offered
                       and entry.route != "windows_player_events")
    assert f.call("bridge/execution-grants", {**scope, "grants": {"actions": [unsupported]}},
                  status=403)["error"] == "edition_action_unavailable"
    assert f.call("status")["session"]["desktop_execution"]["granted_actions"] == offered
    assert not f.runtime.posts


def test_busy_runtime_pipe_does_not_revoke_fresh_session_evidence(desktop_backend):
    from iag.stellaris.execution.native_runtime import NativeRuntimeBusy

    f = desktop_backend
    launch(f)
    signed_in(f)
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    service = f.service
    assert service.gate._native_authority()
    epoch, original = service.gate.epoch, service._guard_probe

    def busy(pipe):
        raise NativeRuntimeBusy("runtime pipe is serving another request")

    service._guard_probe = busy
    service._poll_session()
    # Nothing was learned, so the evidence and every grant bound to this epoch stay as they were.
    assert service.gate._native_authority() and service.gate.epoch == epoch
    assert f.call("status")["session"]["reason"] != "Current native authority unavailable"

    def gone(pipe):
        raise RuntimeError("runtime pipe is not listening")

    service._guard_probe = gone
    service._poll_session()
    assert not service.gate._native_authority() and service.gate.epoch != epoch
    service._guard_probe = original


def test_session_evidence_is_refreshed_while_a_scheduler_tick_is_slow(desktop_backend, monkeypatch):
    from threading import Event

    from iag.platform import service as service_module

    f = desktop_backend
    launch(f)
    signed_in(f)
    f.call("tick", {"run_models": False})
    service = f.service
    in_tick, leave_tick, polls = Event(), Event(), []
    original = service._poll_session
    monkeypatch.setattr(service_module, "SESSION_HEARTBEAT_SECONDS", 0.05)
    monkeypatch.setattr(service, "warm_rules", lambda: None)
    monkeypatch.setattr(service, "tick", lambda **_: (in_tick.set(), leave_tick.wait(10)))
    monkeypatch.setattr(service, "_poll_session", lambda: polls.append(1) or original())
    service.start()
    try:
        assert in_tick.wait(5)
        deadline = time.monotonic() + 5
        while len(polls) < 3 and time.monotonic() < deadline:
            time.sleep(0.02)
        # The tick is still stuck reading a save; the session evidence kept its own clock.
        assert len(polls) >= 3 and not leave_tick.is_set()
        assert service.gate.native_guard_age() < 1
    finally:
        leave_tick.set()
        service._stop.set()
