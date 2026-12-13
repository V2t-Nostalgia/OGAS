"""Managed-empire automatic monthly/pending windows on the isolated desktop fixture.

These tests exercise the new managed flow offline: per-country default-off
settings, test-instance active-acknowledged claims only, the host pause
transport carrying full actor claim/generation identity, monthly only after a
completed autosave, no pause while a save is in progress, pending inbox
identity semantics and role selection. The pipe client and the model are
fakes controlled through events/futures; no real model is involved.
"""
import json
import threading
import time
from types import SimpleNamespace
from zipfile import ZIP_DEFLATED, ZipFile

import pytest

from apps.desktop.tests.acceptance.simulation import UUID_A, save
from iag.harness.calendar import GameDate
from iag.platform.automatic_turn import binding_identity
from iag.platform.tests.test_automatic_turn import advance
from iag.platform.tests.test_desktop_execution import desktop_backend, launch, signed_in
from iag.platform.tests.test_launch import install  # noqa: F401  (fixture re-export)
from iag.stellaris.execution.execution_scope import MANAGED_ACTIONS
from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome, NativeRuntimeResponse

MANAGED = 1


class ManagedLanes:
    """Fake managed-empire pipe lanes layered over the fixture runtime.

    Host-session operations still belong to the fixture ``SimulatedRuntime``;
    this class supplies only what it lacks: the managed capability handshake,
    claim control, read-only player events, pending enumeration and a
    multi-token research session (one token per actor).
    """

    def __init__(self, runtime, host):
        self.runtime = runtime
        self.host = host
        self.rows = {}
        self.sequence = 0
        self.control_calls = []
        self.events = []
        self.diplomatic_actions = []
        self.enumerate_calls = []
        self.research_calls = []

    def control(self):
        return {"world_ptr": self.host["world_identity"], "world_generation": 2, "campaign_uuid": UUID_A,
                "multiplayer_admission_open": True,
                "claimed": [dict(row) for row in self.rows.values()]}

    def describe_managed_empire_control(self):
        return {"schema": "ogas.managed_empire_control.v1", "build_id": self.runtime.build_id,
                "sdk_fingerprint": self.host["sdk_fingerprint"], "available": True, "hooks_installed": True,
                "shape_verified": True, "reload_restore": True, "test_instance_only": True,
                "event_auto_answer_covered": False, "supported_actions": sorted(MANAGED_ACTIONS),
                "world_generation": 2, "control": self.control(),
                "event_control": {"hook_installed": True, "shape_verified": True},
                "pending_diplomacy_control": {"enum_supported": True},
                "voting_control": {"federation_enum_supported": True, "galactic_community_enum_supported": True}}

    def managed_empire_control(self, *, context, country_id, operation):
        self.control_calls.append((country_id, operation))
        if operation == "claim" and country_id not in self.rows:
            self.sequence += 1
            self.rows[country_id] = {"country_id": country_id, "state": "active",
                                     "generation": 2, "claim_sequence": self.sequence}
        elif operation == "pause":
            self.rows[country_id]["state"] = "decision_paused"
        elif operation == "resume":
            self.rows[country_id]["state"] = "active"
        elif operation == "release":
            del self.rows[country_id]
        return self.control()

    def session_identity(self, **kwargs):
        return {"country_id": 0, "process_id": self.host["pid"], "world_identity": self.host["world_identity"],
                "game_date": self.host["game_date"], "world_generation": 2, "paused": self.runtime.paused}

    def research_session(self, *, operation, token, country_id, world_identity, instance_id, **kwargs):
        self.research_calls.append((country_id, operation))
        if operation == "bind" and token not in self.runtime.binds:
            if not self.runtime.guard["write_allowed"]:
                raise ValueError("The fixture runtime refuses a managed bind under multiplayer lock.")
            self.runtime.binds.append(token)
        if token not in self.runtime.binds:
            raise ValueError("The fixture session token differs.")
        data = {**self.session_identity(), "country_id": country_id, "instance_id": instance_id,
                "single_player": self.runtime.guard["write_allowed"],
                "authorized": self.runtime.guard["write_allowed"],
                "claim_sequence": (self.rows.get(country_id) or {}).get("claim_sequence", 0)}
        return SimpleNamespace(outcome=SimpleNamespace(value="confirmed"), target_echo=json.dumps(data))

    def player_events(self, *, request_id, country_id, world_identity, instance_id, token):
        return {"schema": "ogas.player_events.v1", "country_id": country_id,
                "events": [{"open_event_id": open_event_id, "options": []}
                           for open_event_id in self.events]}

    def _request(self, *, request_id, action, country_id, target_fields):
        self.enumerate_calls.append(action)
        if action == "inspect_pending_diplomatic_actions":
            payload = {"schema_version": "iag.pending_diplomatic_action_state.v1",
                       "country_id": country_id, "truncated": False,
                       "actions": [{"pending_action_id": pending_id, "action_tag": "fixture",
                                    "actor_country_id": 0, "recipient_country_id": country_id,
                                    "can_accept": True, "can_reject": True, "expire_date_raw": None}
                                   for pending_id in self.diplomatic_actions]}
        elif action == "inspect_federation_votes":
            payload = {"schema_version": "iag.federation_vote_state.v1",
                       "country_id": country_id, "votes": (), "truncated": False}
        elif action == "inspect_galactic_community_votes":
            payload = {"schema_version": "iag.galactic_community_vote_state.v1",
                       "country_id": country_id, "is_member": False, "is_council": False,
                       "member_count": 2, "vote_length": 720, "days_elapsed": 0, "cooldown": 0,
                       "abstain_is_default": True, "voting_resolution": None,
                       "proposed_resolutions": (), "truncated": False}
        else:
            raise AssertionError(action)
        return NativeRuntimeResponse(request_id=request_id, action=action, country_id=country_id,
                                     target_echo=json.dumps(payload), outcome=NativeRuntimeOutcome.CONFIRMED,
                                     detail="fixture", build_id=self.runtime.build_id)


class ManagedClientProxy:
    """One pipe client: managed lanes first, everything else the fixture runtime."""

    def __init__(self, runtime, lanes):
        self._runtime = runtime
        self._lanes = lanes

    def __getattr__(self, name):
        lanes = object.__getattribute__(self, "_lanes")
        if hasattr(lanes, name):
            return getattr(lanes, name)
        return getattr(object.__getattribute__(self, "_runtime"), name)


class ManagedPauseTransport:
    """Pause-control transport accepting every bound actor token on the host pipe."""

    def __init__(self, runtime):
        self.runtime = runtime
        self.permitted = self.owned = False
        self.calls = []
        self.sessions = []
        self.saving = False

    def __call__(self, endpoint, session, operation):
        self.calls.append(operation)
        self.sessions.append((operation, dict(session)))
        runtime = self.runtime
        assert session["token"] in runtime.binds, "pause control used an unbound token"
        if not runtime.guard["write_allowed"]:
            return "rejected", "multiplayer_locked", {}
        if operation in {"grant", "revoke"}:
            self.permitted = operation == "grant"
        elif operation == "pause":
            assert self.permitted
            if runtime.paused:
                return "rejected", "already_paused_not_by_ogas", {}
            runtime.paused = self.owned = True
        elif operation == "resume":
            assert self.permitted and self.owned
            runtime.paused = self.owned = False
        state = {"schema": "ogas.pause_control.v1", "paused": runtime.paused, "game_date": runtime.date,
                 "permitted": self.permitted, "ogas_pause_owned": self.owned, "pause_locked": False,
                 "paused_by": "ogas" if self.owned else "other" if runtime.paused else "none"}
        if self.saving:
            state["save_in_progress"] = True
        return "confirmed", operation, state


@pytest.fixture
def managed_backend(desktop_backend, monkeypatch):
    """Launched desktop fixture upgraded to a test instance with one claimed managed AI empire."""
    f = desktop_backend
    launch(f)
    scope = signed_in(f)
    service = f.service
    advance(f, 0, name="pacing-initial.sav")
    f.runtime.paused = True
    f.call("tick", {"run_models": False})
    assert f.runtime.binds, "the host session must be bound before managed lanes are tested"
    f.runtime.paused = False

    service._session_launch = {**service._session_launch, "test_instance": True}
    service._windows_native_session["world_generation"] = 2
    for binding in service._windows_native_bindings():
        if binding.country_id == 0:
            from pathlib import Path
            Path(binding.config["native_capability_session_path"]).write_text(
                json.dumps(service._windows_native_session), encoding="utf-8")
    lanes = ManagedLanes(f.runtime, dict(service._windows_native_session))
    proxy = ManagedClientProxy(f.runtime, lanes)
    monkeypatch.setattr(service.executor, "native_client", lambda: proxy)

    automatic = service.automatic_turn
    automatic.available = True
    transport = ManagedPauseTransport(f.runtime)
    automatic.transport = transport

    controller = service._managed_controller()
    controller.change(MANAGED, "claim", galaxy_uuid=UUID_A)
    service.select_empires({"manage_player": True, "player_country_id": 0, "ai_country_ids": [MANAGED]})
    for action in ("start_research",):
        service.save_desktop_execution({"session_id": service.session_id, "country_id": MANAGED,
                                        "action_type": action, "enabled": True})
    f.call("settings", {"autonomy_enabled": True})
    f.call("empires/" + str(MANAGED) + "/config", {"roles": {
        role: {"model": {"model": "fixture-managed-" + role, "base_url": "http://127.0.0.1:1"}}
        for role in ("economy", "military", "diplomacy")}})
    assert service._managed_actor_ready(MANAGED) is True
    return SimpleNamespace(f=f, service=service, scope=scope, transport=transport,
                           lanes=lanes, proxy=proxy)


def enable_managed_automatic(mr, enabled=True, **extra):
    automatic = mr.service.automatic_turn
    key = automatic.scope(MANAGED)
    update = {"enabled": enabled, "minimum_game_days": 1, **extra}
    mr.service.store.put("automatic_turn_settings", key, {**automatic.settings(key), **update})
    return key


def autosave(mr, *, name="autosave.sav", advance_days=0):
    f = mr.f
    if advance_days:
        f.runtime.date = str(GameDate.parse(f.runtime.date).add_days(advance_days))
    path = save(f.root, name, f.runtime.date)
    with ZipFile(path) as archive:
        meta = archive.read("meta")
        text = archive.read("gamestate").decode()
    text = text.replace(f'galaxy={{ name="{UUID_A}" template="medium" }}',
                        f'galaxy=\n{{\n name="{UUID_A}"\n template="medium"\n}}')
    with ZipFile(path, "w", ZIP_DEFLATED) as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", text)
    return path


def tick_window(service, *, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = service.tick()
        if result.get("window") is not None:
            return result
        time.sleep(.02)
    raise AssertionError("no managed automatic window opened")


def test_binding_identity_extends_only_for_managed_actor():
    host = {"pid": 1, "start_ticks": "2", "world_identity": 20, "instance_id": 30, "token": "t"}
    legacy = ("pipe", 1, "2", 20, 30, "t")
    assert binding_identity("pipe", host) == legacy
    managed = {**host, "decision_actor_identity": [MANAGED, 2, 3]}
    assert binding_identity("pipe", managed) == legacy + (MANAGED, 2, 3)


def test_managed_settings_default_off_and_only_acknowledged_active_claims_count(managed_backend):
    mr = managed_backend
    service = mr.service
    automatic = service.automatic_turn
    key = automatic.scope(MANAGED)
    assert automatic.settings(key)["enabled"] is False
    assert automatic.enabled_managed_countries() == ()

    enable_managed_automatic(mr)
    assert automatic.enabled_managed_countries() == (MANAGED,)

    # A test claim cannot substitute for an acknowledged ordinary desktop selection.
    launch_row = service._session_launch
    service._session_launch = {**launch_row, "test_instance": False}
    try:
        assert automatic.enabled_managed_countries() == ()
    finally:
        service._session_launch = launch_row
    assert automatic.enabled_managed_countries() == (MANAGED,)

    # A released (not active) claim row cannot count even while desired.
    row = dict(service.store.get("managed_empires/" + service.session_id, str(MANAGED)))
    service.store.put("managed_empires/" + service.session_id, str(MANAGED),
                      {**row, "state": "released"})
    try:
        assert automatic.enabled_managed_countries() == ()
    finally:
        service.store.put("managed_empires/" + service.session_id, str(MANAGED), row)
    # An empire dropped from governance cannot count either.
    service.select_empires({"manage_player": True, "player_country_id": 0, "ai_country_ids": []})
    try:
        assert automatic.enabled_managed_countries() == ()
    finally:
        service.select_empires({"manage_player": True, "player_country_id": 0, "ai_country_ids": [MANAGED]})
    assert automatic.enabled_managed_countries() == ()  # reselection does not resume a paused claim
    service.managed_empire_control({"session_id": service.session_id, "country_id": MANAGED, "operation": "resume"})
    assert automatic.enabled_managed_countries() == (MANAGED,)


def test_managed_context_carries_actor_identity_on_host_transport(managed_backend):
    mr = managed_backend
    automatic = mr.service.automatic_turn
    endpoint, session = automatic.context(MANAGED)
    assert endpoint == mr.service._session_launch["pipe"]
    assert session["country_id"] == 0, "pause control stays on the host session"
    assert session["token"] == mr.service._windows_native_session["token"]
    actor_country, generation, claim_sequence = session["decision_actor_identity"]
    assert actor_country == MANAGED
    assert generation == 2 and claim_sequence >= 1

    player = automatic.context(0)
    assert player is not None and "decision_actor_identity" not in player[1]
    assert binding_identity(endpoint, player[1]) != binding_identity(endpoint, session)

    # Without an active claim there is no managed context at all.
    mr.lanes.rows[MANAGED]["state"] = "decision_paused"
    try:
        assert automatic.context(MANAGED) is None
    finally:
        mr.lanes.rows[MANAGED]["state"] = "active"


def test_managed_context_checks_reported_player_against_host_not_actor(managed_backend):
    mr = managed_backend
    automatic = mr.service.automatic_turn
    mr.f.runtime.guard.update(session_server_type="local_single_player",
        session_machine_count=0, live_player_count=1, live_country_human_count=1,
        live_verified=True, live_player_country_id=0)
    assert automatic.context(MANAGED) is not None
    mr.f.runtime.guard["live_player_country_id"] = MANAGED
    assert automatic.context(MANAGED) is None
    assert automatic.context(0) is None


def test_no_pause_while_monthly_save_in_progress(managed_backend):
    mr = managed_backend
    service = mr.service
    transport = mr.transport
    key = enable_managed_automatic(mr)
    autosave(mr)
    transport.saving = True
    mr.f.runtime.paused = True  # month-start stop while the autosave is still being written
    result = service.tick(run_models=False)
    assert result["state"] == "automatic_waiting_for_save"
    assert "pause" not in transport.calls, "no pause write may happen during a save"
    assert not mr.service.automatic_turn.measure(key).get("pause_date")
    transport.saving = False
    mr.f.runtime.paused = False


def test_managed_pending_identity_trigger_semantics(managed_backend):
    mr = managed_backend
    service = mr.service
    controller = service.automatic_turn
    key = enable_managed_automatic(mr)

    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert monthly is False and new_pending == set() and pending == set()

    # An inbox entry for a lane that is not granted never becomes a pending identity.
    mr.lanes.diplomatic_actions = [41]
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert new_pending == set() and pending == set()

    service.save_desktop_execution({"session_id": service.session_id, "country_id": MANAGED,
                                    "action_type": "respond_to_diplomatic_action", "enabled": True})
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert new_pending == {"respond_to_diplomatic_action/41"}
    assert pending == new_pending and "diplomacy" in roles

    # Once the window records the seen ids, the unchanged inbox cannot retrigger.
    service.store.put("automatic_turn", key,
                      {**controller.measure(key), "managed_pending_seen": sorted(pending)})
    monthly, new_pending2, pending2, roles2 = controller._managed_trigger(MANAGED)
    assert new_pending2 == set() and pending2 == pending

    # Removal of the pending identity is not a trigger either.
    mr.lanes.diplomatic_actions = []
    monthly, new_pending3, pending3, roles3 = controller._managed_trigger(MANAGED)
    assert new_pending3 == set() and pending3 == set() and "diplomacy" not in roles3

    # A genuinely new pending identity triggers again.
    mr.lanes.diplomatic_actions = [42]
    monthly, new_pending4, pending4, roles4 = controller._managed_trigger(MANAGED)
    assert new_pending4 == {"respond_to_diplomatic_action/42"}


def test_monthly_trigger_only_after_completed_autosave_and_once_per_month(managed_backend):
    mr = managed_backend
    service = mr.service
    controller = service.automatic_turn
    key = enable_managed_automatic(mr)
    assert controller._managed_trigger(MANAGED)[0] is False

    autosave(mr)
    service._poll_session()
    service.observe()
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert monthly is True
    date = GameDate.parse(service.observations.game_date)
    month = f"{date.year:04}.{date.month:02}"

    # The recorded review month suppresses a repeated trigger in the same month.
    service.store.put("automatic_turn", key, {**controller.measure(key), "managed_review_month": month})
    assert controller._managed_trigger(MANAGED)[0] is False

    # Next month with a fresh autosave retriggers.
    autosave(mr, advance_days=40)
    service._poll_session()
    service.observe()
    monthly2 = controller._managed_trigger(MANAGED)[0]
    next_month = f"{GameDate.parse(service.observations.game_date).year:04}.{GameDate.parse(service.observations.game_date).month:02}"
    assert next_month != month
    assert monthly2 is True


def test_managed_roles_monthly_economy_pending_diplomacy_and_grant_filtering(managed_backend):
    mr = managed_backend
    service = mr.service
    controller = service.automatic_turn
    enable_managed_automatic(mr)
    autosave(mr)
    service._poll_session()
    service.observe()

    # Pending inbox empty: only the monthly economy review is available.
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert monthly is True and not roles

    mr.lanes.diplomatic_actions = [7]
    service.save_desktop_execution({"session_id": service.session_id, "country_id": MANAGED,
                                    "action_type": "respond_to_diplomatic_action", "enabled": True})
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert "diplomacy" in roles

    # Revoking the lane removes both the identities and the role.
    service.save_desktop_execution({"session_id": service.session_id, "country_id": MANAGED,
                                    "action_type": "respond_to_diplomatic_action", "enabled": False})
    monthly, new_pending, pending, roles = controller._managed_trigger(MANAGED)
    assert new_pending == set() and "diplomacy" not in roles


def _blocking_review_controller(service, monkeypatch):
    """Replace model completion with event-controlled stubs; return the controls."""
    entered, release = threading.Event(), threading.Event()
    calls = []

    def completion(endpoint, messages, **_):
        calls.append(endpoint.model_id)
        text = "\n".join(str(row.get("content", "")) for row in messages)
        if "Form a concise department brief" in text:
            return {"content": json.dumps({"domain": "economy", "brief": "Review",
                                           "priorities": [], "constraints": []})}
        entered.set()
        assert release.wait(15), "test did not release the model"
        # An empty-task plan: the review finalizes without any ready decisions.
        return {"content": json.dumps({"title": "Empty", "objective": "No action", "tasks": []})}

    monkeypatch.setattr(service, "completion_fn", completion)
    return entered, release, calls


def test_managed_window_pauses_reviews_and_resumes_once(managed_backend, monkeypatch):
    mr = managed_backend
    service = mr.service
    controller = service.automatic_turn
    key = enable_managed_automatic(mr, timeout_seconds=120)
    transport = mr.transport
    entered, release, calls = _blocking_review_controller(service, monkeypatch)
    monkeypatch.setattr(service, "rules", lambda: None)

    autosave(mr)
    mr.f.runtime.paused = False

    results = {}

    def run():
        results["window"] = tick_window(service)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        assert entered.wait(10), "the economy review never started inside the window"
        # The game must be paused by OGAS while the model is still working.
        assert mr.f.runtime.paused is True and transport.owned is True
        pause_sessions = [session for operation, session in transport.sessions if operation == "pause"]
        assert len(pause_sessions) == 1
        assert pause_sessions[0]["decision_actor_identity"][0] == MANAGED
    finally:
        release.set()
    worker.join(timeout=20)
    assert not worker.is_alive()
    window = results["window"]["window"]
    assert window["review"]["kind"] == "managed_monthly"
    assert window["review"]["monthly"] is True
    assert window["reason"] == "game_resumed_by_ogas"
    assert window["roles"] == ["economy"]
    assert window["phase"] == "resumed"
    measured = controller.measure(key)
    assert measured.get("managed_review_month") == window["review"]["month"]
    assert transport.calls.count("pause") == 1
    assert transport.calls.count("resume") == 1

    # Same month, no new pending: a further tick must not open a second window.
    transport.calls.clear()
    followup = service.tick(run_models=False)
    assert followup.get("window") is None
    assert "pause" not in transport.calls


def test_attempted_schedule_keys_are_never_dispatched_twice(managed_backend, monkeypatch):
    """A slow/unfinished model future cannot cause a repeated dispatch of the same key."""
    import concurrent.futures

    mr = managed_backend
    service = mr.service
    controller = service.automatic_turn
    key = enable_managed_automatic(mr, timeout_seconds=120)
    transport = mr.transport
    monkeypatch.setattr(service, "rules", lambda: None)

    gate = threading.Event()
    futures_seen = []

    def fake_start_reviews(batch, roles, *, permit=None):
        future = concurrent.futures.Future()
        batch.futures.append(future)
        futures_seen.append((future, permit))

    ready_items = [{"schedule_key": "key-1", "role": "economy",
                    "action": {"action_type": "start_research", "arguments": {}}}]
    dispatched = []

    monkeypatch.setattr(service, "_start_automatic_reviews", fake_start_reviews)
    monkeypatch.setattr(service, "_automatic_ready", lambda batch: list(ready_items))

    def capture_dispatch(batch, ready):
        assert mr.f.runtime.paused is True, "shared dispatch must run inside the pause window"
        dispatched.append([item["schedule_key"] for item in ready])
        return {"errors": []}

    monkeypatch.setattr(service, "_dispatch_automatic_review", capture_dispatch)

    autosave(mr)
    mr.f.runtime.paused = False

    results = {}

    def run():
        results["window"] = tick_window(service, seconds=12)

    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    try:
        deadline = time.monotonic() + 10
        while not futures_seen and time.monotonic() < deadline:
            time.sleep(.02)
        assert futures_seen, "reviews never started"
        future, permit = futures_seen[0]
        assert permit is not None and permit.open()
        # While the child future is unfinished the window stays open and the
        # same schedule key may only be dispatched once, no matter how long
        # the review loop iterates.
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            time.sleep(.1)
        assert dispatched == [["key-1"]]
        gate.set()
        future.set_result(None)
    finally:
        gate.set()
        for future, _ in futures_seen:
            if not future.done():
                future.set_result(None)
    worker.join(timeout=20)
    assert not worker.is_alive()
    window = results["window"]["window"]
    assert window["phase"] == "resumed"
    # Exactly one dispatch of the one ready schedule key for the whole window.
    assert dispatched == [["key-1"]]
    # The permit given to the review runner is the window's real DecisionWindow.
    _, permit = futures_seen[0]
    assert permit is not None and not permit.open()  # closed with the window
