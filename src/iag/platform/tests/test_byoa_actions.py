"""External authorization, offer binding, Broker execution and save settlement."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from types import SimpleNamespace
import time
from uuid import uuid4

import pytest

from apps.desktop.tests.acceptance.simulation import RESEARCH, SimulatedApplication, UUID_A
from iag.platform.tests.test_automatic_turn import advance, establish
from iag.platform.tests.test_byoa_mcp import client, get_result
from iag.platform.tests.test_desktop_execution import desktop_backend, grant
from iag.platform.tests.test_launch import install
from iag.platform.tests.test_managed_empires import Client
from iag.stellaris.execution.action_registry import ActionRisk, BackendId, builtin_action_registry
from iag.stellaris.execution.broker import (
    BackendExecutionResult, CandidateIdentity, ExecutionAuthority, ExecutionBroker, PreparedAction,
    SourceSnapshot, _native_registry_overlay,
)
from iag.stellaris.execution.execution_scope import session_scope
from iag.stellaris.execution.native_runtime import NativeRuntimeManifest


def simulator_broker(f, monkeypatch):
    """Keep production PlatformService, adapter and Broker; simulate the Runtime transport."""
    original_init = SimulatedApplication.__init__
    original_query = SimulatedApplication.query
    actor_posts = []

    def init(app, runtime, config, application, permissions):
        context = json.loads(Path(config["native_capability_session_path"]).read_text(encoding="utf8"))
        # The shared simulator predates distinct actor sessions. Give its constructor
        # an actor view, without replacing the live player's binds during pause polling.
        if context["country_id"] != 0 or len(runtime.binds) > 1:
            assert context["token"] in runtime.binds
            class ActorView:
                binds = [context["token"]]

                def __getattr__(self, name):
                    return getattr(runtime, name)

            original_init(app, ActorView(), config, application, permissions)
            app.client = app.runtime = runtime
        else:
            original_init(app, runtime, config, application, permissions)
        app.scope = session_scope(context, app.campaign_id)
        app.prepared = {}

    def query(app, action, **kwargs):
        target = kwargs.get("target")
        if target is not None and target != RESEARCH:
            return {"status": "unavailable", "instances": []}
        answer = original_query(app, action, **kwargs)
        for offer in answer["instances"]:
            candidate = app.offers.pop(offer["instance_id"]).model_copy(
                update={"actor_country_id": app.authority.actor_country_id})
            handle = offer["instance_id"] = uuid4().hex
            app.offers[handle] = candidate
            with app.store._connect() as db:
                app.store._put(db, candidate)
            authority = ExecutionAuthority(application_id=app.authority.application_id,
                actor_country_id=candidate.actor_country_id, execution_authorized=True,
                granted_action_types=tuple(app.actions), allowed_risk_classes=(ActionRisk.STATE_CHANGE,))
            manifest = NativeRuntimeManifest(schema_version="iag.native_tool_manifest.v1", platform="windows-x64",
                game_version="4.6.0", build_id=f.runtime.build_id, tools=(candidate.tool.model_copy(update={
                    "verification_state": "native_valid", "candidate_ids": (candidate.candidate_id,),
                }),))

            class RuntimeTransport:
                backend_id = BackendId.NATIVE_RUNTIME

                def __init__(self, candidate):
                    self.candidate = candidate
                    self.durable_store = app.store

                def manifest(self):
                    return manifest

                def supports(self, spec):
                    return spec.action_type == self.candidate.tool.action_type

                def execute(self, prepared):
                    country = prepared.authority.actor_country_id
                    assert country == self.candidate.actor_country_id and f.runtime.paused
                    assert f.runtime.guard["write_allowed"]
                    if app.store.reserve(prepared.request_id, self.candidate, country, self.candidate.target) is not None:
                        raise AssertionError("Native was entered twice")
                    actor_posts.append({"country_id": country, "request_id": prepared.request_id,
                                        "target": self.candidate.target})
                    f.runtime.posts.append(action)
                    if getattr(f.runtime, "lose_response", False):
                        raise OSError("simulated lost response after Post")
                    response = app.store.finish(prepared.request_id, self.candidate, {
                        "submitted": True, **app.windows_save_basis(self.candidate),
                    })
                    from iag.stellaris.execution.broker import NativeRuntimeBackend
                    normalized = NativeRuntimeBackend._normalize(response)
                    return BackendExecutionResult(backend_id=self.backend_id, status=normalized.status,
                                                  evidence=normalized.evidence, error=normalized.error)

            def validate(prepared):
                if not f.runtime.paused or prepared.authority.actor_country_id != candidate.actor_country_id:
                    raise ValueError("Simulated runtime rejected the actor or pause")

            broker = ExecutionBroker(registry=_native_registry_overlay(builtin_action_registry(), manifest),
                backends=(RuntimeTransport(candidate),), candidate_validator=validate,
                snapshot_validator=f.service.executor._validate_source,
                application_action_types={authority.application_id: frozenset(app.actions)})
            if app.scope.kind == "managed_empire":
                broker.execution_scope = app.scope
            target_model = broker.registry.get(action).validate_target(candidate.target)
            app.prepared[handle] = PreparedAction(request_id="play-" + handle, action_intent_id=handle,
                application_id=authority.application_id, action_type=action, target=target_model,
                candidate=CandidateIdentity.for_target(candidate.candidate_id, target_model),
                source_snapshot=SourceSnapshot(campaign_id=app.campaign_id, revision=f.service.observations.revision,
                    save_sha256=f.service.observations.snapshot.identity.sha256, game_date=f.runtime.date,
                    world_identity=app.scope.identity.world_identity), authority=authority)
            app.broker = broker
        return answer

    def offer(app, handle, request_id=None):
        prepared = app.prepared[handle]
        return prepared.model_copy(update={"request_id": request_id}) if request_id else prepared

    def execute(app, handle, *, request_id, execution_scope=None):
        assert execution_scope.source.kind == "external_token"
        assert execution_scope.model_copy(update={"source": app.scope.source}) == app.scope
        return app.broker.execute(offer(app, handle, request_id))

    monkeypatch.setattr(SimulatedApplication, "__init__", init)
    monkeypatch.setattr(SimulatedApplication, "query", query)
    monkeypatch.setattr(SimulatedApplication, "_offer_action", offer)
    monkeypatch.setattr(SimulatedApplication, "execute_instance", execute)
    return actor_posts


def issue(f, country=0, department=None, *, register=False, profile="submit_actions"):
    token = f.call("byoa/tokens", {"country_id": country, "profile": profile, "label": "Fixture governor",
                   "department": department, "mode": "department_delegate" if department else "empire_governor"},
                   status=201)
    if register:
        f.call("byoa/registrations", {"country_id": country, "token_id": token["token"]["token_id"]}, status=201)
    return token


def grant_external(f, country, allowed=True):
    return f.call("byoa/action-grants", {"country_id": country, "action_type": "start_research", "enabled": allowed},
                  status=201)


def action(rpc, request_id="research-1"):
    quote = get_result(rpc, "quote", {"action_type": "start_research", "target": RESEARCH})
    offered, = quote["instances"]
    return {"request_id": request_id, "action_type": "start_research", "instance_id": offered["instance_id"]}


def test_governor_submits_and_reads_save_confirmation(desktop_backend, monkeypatch):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    _, native = establish(f, actions=("start_research",))
    token = issue(f, register=True)
    observer = issue(f, profile="empire_read")
    grant_external(f, 0)
    with ThreadPoolExecutor(max_workers=1) as pool, client(f.call.origin, token["bearer"]) as rpc:
        running = pool.submit(f.service.tick)
        try:
            deadline = time.monotonic() + 9
            while not (window := get_result(rpc, "window"))["open"]:
                assert time.monotonic() < deadline and not running.done()
                time.sleep(.35)
            assert get_result(rpc, "observation", {"section": "research"})["country_id"] == 0
            body = action(rpc)
            receipt = get_result(rpc, "submit_action", body, status=202)
            assert receipt["state"] == "accepted" and not receipt["confirmed_by_save"]
            assert get_result(rpc, "submit_action", body, status=202) == receipt
            assert get_result(rpc, "submit_action", {**body, "instance_id": "another"}, status=409)["code"] == "request_id_conflict"
            assert len(posts) == 1 and posts[0]["country_id"] == 0
            advance(f, 0, name="settled.sav", research=True)
            observed = f.service.observe()
            receipt = get_result(rpc, "receipt", {"request_id": body["request_id"]})
            assert receipt["state"] == "verified" and receipt["confirmed_by_save"], (observed, receipt)
            events = get_result(rpc, "events")["events"]
            assert [row["state"] for row in events if row["type"] == "action_receipt"] == ["accepted", "verified"]
            with client(f.call.origin, observer["bearer"]) as other:
                assert not any(row["type"] == "action_receipt" for row in get_result(other, "events")["events"])
                assert get_result(other, "receipt", {"request_id": body["request_id"]},
                                  status=404)["code"] == "receipt_not_found"
            get_result(rpc, "window_complete", {"window_seq": window["window_seq"]})
        finally:
            f.service.byoa.participants.end_window("test_finished")
        assert running.result(timeout=10)["window"]["phase"] == "resumed"
        f.call("byoa/tokens/" + token["token"]["token_id"], method="DELETE")
        assert get_result(rpc, "receipt", {"request_id": body["request_id"]}, status=401)["code"] == "invalid_external_token"
        assert f.call("byoa/action-receipts/0/" + body["request_id"]) == receipt
        assert f.call("byoa/action-receipts/0") == {"receipts": [receipt]}
        assert f.call("byoa/action-receipts/1", status=403)["code"] == "country_outside_binding"
        assert f.call("byoa/action-receipts/1/" + body["request_id"], status=404)["code"] == "receipt_not_found"
    assert native.calls.count("pause") == 1 and len(posts) == 1


def test_denials_leave_post_count_unchanged(desktop_backend, monkeypatch):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    scope, _ = establish(f, actions=("start_research",), enabled=False)
    token = issue(f)
    military = issue(f, department="military")
    f.runtime.paused = True
    with client(f.call.origin, token["bearer"]) as rpc, client(f.call.origin, military["bearer"]) as other:
        body = action(rpc)
        assert get_result(rpc, "submit_action", body, status=403)["code"] == "action_not_authorized"
        grant_external(f, 0)
        assert get_result(other, "submit_action", body, status=403)["code"] == "outside_department_scope"
        assert get_result(rpc, "submit_action", {**body, "country_id": 2}, status=403)["code"] == "action_actor_supplied"
        f.runtime.paused = False
        assert get_result(rpc, "submit_action", body, status=409)["code"] == "game_not_paused"
        f.runtime.paused = True
        assert get_result(rpc, "submit_action", body, status=409)["code"] == "quote_expired"
        body = action(rpc)
        grant(f, scope, "start_research", False)
        assert get_result(rpc, "submit_action", body, status=403)["code"] == "action_not_authorized"
        assert not posts
        f.call("byoa/tokens/" + token["token"]["token_id"], method="DELETE")
        assert get_result(rpc, "submit_action", body, status=401)["code"] == "invalid_external_token"
    assert not posts


def test_manual_player_governor_completes_with_automatic_pause_hidden(desktop_backend, monkeypatch):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    _, native = establish(f, actions=("start_research",), enabled=False)
    f.service.automatic_turn.available = False
    token = issue(f, register=True)
    grant_external(f, 0)
    with client(f.call.origin, token["bearer"]) as rpc:
        f.runtime.paused = True
        f.service._poll_session()
        window = get_result(rpc, "window")
        assert window["source"] == "player" and window["participant_state"] == "waiting"
        assert window["deadline_at"] is None
        sequence = window["window_seq"]
        body = action(rpc)
        accepted = get_result(rpc, "submit_action", body, status=202)
        assert accepted["state"] == "accepted"
        done = get_result(rpc, "window_complete", {"window_seq": sequence})
        assert done["participant_state"] == "complete"
        f.service._poll_session()
        assert get_result(rpc, "window")["participant_state"] == "complete"
        assert get_result(rpc, "submit_action", body, status=202) == accepted
        assert get_result(rpc, "submit_action", {**body, "request_id": "after-completion"},
                          status=409)["code"] == "governor_window_not_open"
        f.runtime.paused = False
        f.service._poll_session()
        assert not get_result(rpc, "window")["open"]
        assert get_result(rpc, "window_complete", {"window_seq": sequence},
                          status=409)["code"] == "governor_window_not_open"
        f.runtime.paused = True
        f.service._poll_session()
        next_window = get_result(rpc, "window")
        assert next_window["participant_state"] == "waiting"
        assert next_window["window_seq"] != sequence
    assert len(posts) == 1 and "pause" not in native.calls and "resume" not in native.calls


def test_unknown_post_is_never_resent(desktop_backend, monkeypatch):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    establish(f, actions=("start_research",), enabled=False)
    token = issue(f)
    grant_external(f, 0)
    f.runtime.paused = f.runtime.lose_response = True
    with client(f.call.origin, token["bearer"]) as rpc:
        body = action(rpc)
        unknown = get_result(rpc, "submit_action", body, status=202)
        assert unknown["state"] == "indeterminate" and not unknown["automatic_retry_permitted"]
        assert get_result(rpc, "submit_action", body, status=202) == unknown
    assert len(posts) == 1


def managed_fixture(f, monkeypatch, country):
    """Simulate the Native claim handshake; use the production controller above it."""
    f.service._session_launch["test_instance"] = True
    context = f.service._windows_native_session

    class ManagedClient(Client):
        def describe_managed_empire_control(self):
            result = super().describe_managed_empire_control()
            return {**result, "build_id": context["build_id"], "sdk_fingerprint": context["sdk_fingerprint"]}

        def control(self):
            return {**super().control(), "world_ptr": context["world_identity"], "campaign_uuid": UUID_A}

    managed = ManagedClient()
    runtime = f.runtime
    setattr(runtime, "describe_managed_empire_control", managed.describe_managed_empire_control)
    setattr(runtime, "managed_empire_control", managed.managed_empire_control)
    standard_session = runtime.research_session
    managed_tokens = {}

    def research_session(*, operation, token, country_id, **kwargs):
        if country_id == 0:
            return standard_session(operation=operation, token=token, country_id=country_id, **kwargs)
        row = managed.rows[country_id]
        if operation == "bind":
            assert runtime.paused and row["state"] == "active"
            managed_tokens[country_id] = token
        assert managed_tokens[country_id] == token
        data = {**runtime.session_identity(), "country_id": country_id, "instance_id": context["instance_id"],
                "claim_sequence": row["claim_sequence"], "single_player": runtime.guard["write_allowed"],
                "authorized": runtime.paused and runtime.guard["write_allowed"] and row["state"] == "active"}
        return SimpleNamespace(outcome=SimpleNamespace(value="confirmed"), target_echo=json.dumps(data))

    monkeypatch.setattr(runtime, "research_session", research_session)
    f.call("empire_selection", {"manage_player": True, "player_country_id": 0, "ai_country_ids": [country]})
    runtime.paused = True
    return managed


def test_managed_governor_requires_current_handshake_and_posts_as_actor(desktop_backend, monkeypatch):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    scope, _ = establish(f, actions=("start_research",))
    country = 1
    managed = managed_fixture(f, monkeypatch, country)
    f.service.managed_empire_control({"session_id": f.service.session_id, "country_id": country, "operation": "claim"})
    token = issue(f, country, register=True)
    grant(f, {**scope, "country_id": country}, "start_research")
    grant_external(f, country)
    f.runtime.paused = False
    with ThreadPoolExecutor(max_workers=1) as pool, client(f.call.origin, token["bearer"]) as rpc:
        running = pool.submit(f.service.tick)
        try:
            deadline = time.monotonic() + 9
            while not (window := get_result(rpc, "window"))["open"]:
                assert time.monotonic() < deadline and not running.done()
                time.sleep(.35)
            assert get_result(rpc, "observation", {"section": "research"})["country_id"] == country
            assert get_result(rpc, "observation", {"section": "research", "country_id": 0},
                              status=403)["code"] == "country_outside_binding"
            body = action(rpc)
            managed.available = False
            assert get_result(rpc, "submit_action", body, status=403)["code"] == "managed_empire_control_unavailable"
            assert not posts
            managed.available = True
            assert get_result(rpc, "submit_action", body, status=202)["state"] == "accepted"
            assert len(posts) == 1 and posts[0]["country_id"] == country
            get_result(rpc, "window_complete", {"window_seq": window["window_seq"]})
        finally:
            managed.available = True
            f.service.byoa.participants.end_window("test_finished")
        assert running.result(timeout=10)["window"]["phase"] == "resumed"


@pytest.mark.parametrize(("failure", "code"), [("multiplayer", "multiplayer_locked"),
                                              ("unknown_build", "execution_unavailable")])
def test_multiplayer_and_unknown_build_block_before_post(desktop_backend, monkeypatch, failure, code):
    f = desktop_backend
    posts = simulator_broker(f, monkeypatch)
    establish(f, actions=("start_research",), enabled=False)
    token = issue(f)
    grant_external(f, 0)
    f.runtime.paused = True
    with client(f.call.origin, token["bearer"]) as rpc:
        body = action(rpc)
        if failure == "multiplayer":
            f.runtime.guard.update(write_allowed=False, sticky_locked=True)
        else:
            # Invalidate the exact-build composition as the release preflight does.
            f.service._session_launch["preflight"]["edition_selection"]["selected"] = None
        assert get_result(rpc, "submit_action", body, status=403)["code"] == code
    assert not posts
