"""Independent empire composition and operator-only observation regressions."""
import json
import threading
import urllib.error
import urllib.request
from copy import deepcopy
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from apps.platform_backend.__main__ import make_server
from iag.harness.contracts import AgentRole, StructuredPlan
from iag.harness.native import NativeHarnessAdapter
from iag.harness.tests._fixtures import observation
from iag.platform.service import PlatformService
from iag.platform.native_composition import ConfiguredNativeServices
from iag.platform.tests._guard_fixture import install_guard_provider
from iag.platform.tests.test_supervised_readiness import config as native_config
from iag.stellaris.execution.native_candidates import CandidateSnapshot
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.native_relation_graph import NativeNode
from iag.stellaris.execution.tests.test_native_capabilities import receipt
from iag.stellaris.execution.tests import test_native_play as native_fixtures


@pytest.fixture
def platform(tmp_path):
    service = PlatformService(tmp_path, developer_mode=True)
    for country in (1, 2):
        service.register_empire({"country_id": country, "name": f"Empire {country}"})
    install_guard_provider(service)
    try:
        yield service
    finally:
        service.close()


def model_config(country):
    return {"roles": {"economy": {"model": {
        "model": f"model-{country}", "base_url": "http://127.0.0.1:1",
        "api_key": f"SECRET-{country}"}, "system_prompt": f"ONLY-EMPIRE-{country}"}}}


def test_same_galaxy_binds_all_empire_guards_to_one_endpoint(tmp_path):
    payload = native_config(tmp_path)
    second = deepcopy(payload["bindings"][0])
    second["country_id"] = 1
    payload["bindings"].append(second)
    (tmp_path / "native-play.json").write_text(json.dumps(payload), encoding="utf-8")
    service = PlatformService(tmp_path)
    try:
        service.save_settings({"session_id": "play"})
        assert service.settings()["native_endpoint"] == "tcp://127.0.0.1:1"
        assert service.executor.settings()["native_endpoint"] == "tcp://127.0.0.1:1"
        assert service.native_composition.cache == {}
        service.store.put("settings", "global", {"session_id": "play", "native_endpoint": "tcp://127.0.0.1:2"})
        assert service.settings()["native_endpoint"] == "tcp://127.0.0.1:1"
        with pytest.raises(ValueError, match="same Runtime"):
            service.save_settings({"native_endpoint": "tcp://127.0.0.1:2"})
        assert service.settings()["native_endpoint"] == "tcp://127.0.0.1:1"
    finally:
        service.close()
    payload["bindings"][1]["config"]["native_runtime_endpoint"] = "tcp://127.0.0.1:2"
    with pytest.raises(ValueError, match="same Native Runtime"):
        ConfiguredNativeServices(payload)


def test_developer_reads_do_not_initialize_or_bind(platform):
    before = platform.store.db.total_changes
    with patch.object(platform, "harness", side_effect=AssertionError("No initialization")), \
         patch.object(platform.executor, "native_status", side_effect=AssertionError("No Native probe")):
        result = platform.inspect_developer_empires()
    assert result["schema"] == "ogas.platform.developer_empires.v1"
    assert all(row["runtime"] is None for row in result["empires"])
    assert not (platform.data_dir / "harness.sqlite3").exists()
    assert platform.store.db.total_changes == before
    platform.developer_mode = False
    with pytest.raises(PermissionError, match="disabled"):
        platform.inspect_developer_empires()
    with pytest.raises(ValueError, match="Unknown setting"):
        platform.save_settings({"developer_mode": True})


def test_config_credentials_and_observation_are_empire_scoped(platform):
    for country in (1, 2):
        platform.save_empire_config(country, model_config(country))
        harness = platform.harness(country)
        harness.store.set_state("default", str(country), harness.LEADER_CONTEXT_KEY,
                                {"strategy": f"PRIVATE-{country}"})
    assert platform.harness(1) is platform.harness(2)
    result = platform.inspect_developer_empires(1)
    encoded = json.dumps(result)
    assert "PRIVATE-1" in encoded and "PRIVATE-2" not in encoded
    assert "SECRET-" not in encoded and "ONLY-EMPIRE-" not in encoded
    assert "base_url" not in encoded
    assert result["empires"][0]["configuration"]["roles"]["economy"]["has_api_key"]
    assert platform._harness._config("default", "1").economy.endpoint.api_key.get_secret_value() == "SECRET-1"
    assert platform._harness._config("default", "2").economy.endpoint.api_key.get_secret_value() == "SECRET-2"
    assert platform._harness._config("default", "1").experts == []
    with pytest.raises(ValueError):
        platform.tools.invoke(session_id="default", country_id="1",
                              name="inspect_developer_empires", arguments={})


def test_inspection_remains_responsive_while_empire_model_is_busy(platform):
    harness = platform.harness(1)
    acquired, release = threading.Event(), threading.Event()

    def busy():
        with harness._empire_lock("default", "1"):
            acquired.set()
            assert release.wait(10)

    with ThreadPoolExecutor(max_workers=2) as pool:
        worker = pool.submit(busy)
        assert acquired.wait(5)
        try:
            result = pool.submit(platform.inspect_developer_empires, 1).result(timeout=5)
            assert result["empires"][0]["runtime"]["runtime_busy"]
        finally:
            release.set()
            worker.result(timeout=5)


def test_inspection_reads_one_committed_readonly_snapshot(platform):
    harness = platform.harness(1)
    store = harness.store
    store.set_state("default", "1", "marker", "before")
    with store.read_snapshot():
        assert store.get_state("default", "1", "marker") == "before"
        with ThreadPoolExecutor(max_workers=1) as pool:
            pool.submit(store.set_state, "default", "1", "marker", "after").result(timeout=5)
        assert store.get_state("default", "1", "marker") == "before"
        with pytest.raises(Exception, match="read.?only"):
            store.set_state("default", "1", "marker", "must-not-write")
    assert store.get_state("default", "1", "marker") == "after"


def test_models_use_independent_endpoints_prompts_and_history(platform):
    seen = []

    def complete(endpoint, messages, **kwargs):
        text = json.dumps(messages)
        seen.append((endpoint.model, text))
        return {"content": json.dumps({"title": "Observe", "objective": "Wait",
                                      "strategy_summary": endpoint.model, "tasks": []})}

    platform.completion_fn = complete
    for country in (1, 2):
        platform.save_empire_config(country, model_config(country))
        harness = platform.harness(country)
        harness._set_compressed_history("default", str(country), f"HISTORY-{country}",
            role=AgentRole.ECONOMY, observation=observation(session_id="default", country_id=str(country)))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(platform._harness.tick, "default", str(country),
                    observation(session_id="default", country_id=str(country)),
                    event={"event_id": "same-event", "event_chain_id": "same-chain", "kind": "player_message",
                           "payload": {"role": "economy", "message": "Review"}})
                   for country in (1, 2)]
        for future in futures:
            assert not future.result(timeout=15).errors
    assert {model for model, _ in seen} == {"model-1", "model-2"}
    for model, text in seen:
        country = model[-1]
        other = "2" if country == "1" else "1"
        assert f"ONLY-EMPIRE-{country}" in text
        assert f"HISTORY-{country}" in text
        assert f"ONLY-EMPIRE-{other}" not in text and f"HISTORY-{other}" not in text
        assert "inspect_developer_empires" not in text
    for country in ("1", "2"):
        state = platform._harness.inspect_empire("default", country)
        assert state["baseline"]["country_id"] == country
        assert f"model-{country}" in state["compressed_history"]


def test_shared_plan_ids_schedule_and_submit_independently(platform):
    plan = StructuredPlan.model_validate({"plan_id": "same-plan", "title": "Formation",
        "objective": "Independent fleet operation", "role": "military", "tasks": [{
            "node_id": "same-node", "title": "Form", "due": "immediate",
            "action": {"action_type": "military_create_operation", "arguments": {
                "name": "Formation", "start_system_id": 1, "endpoint_system_id": 2,
                "required_power": 1}}}]})
    for country in (1, 2):
        platform.save_empire_config(country, {"execution_authorized": True,
                                              "allowed_actions": ["military_create_operation"]})
        platform.harness(country).plan_book.persist("default", str(country), plan, current_date="2200.01.01")
    with patch.object(platform, "military_action", return_value={"ok": True}) as dispatch:
        for country in (1, 2):
            result = platform.harness(country).tick("default", str(country),
                observation(session_id="default", country_id=str(country)), run_models=False)
            assert len(result.submitted) == 1 and result.submitted[0]["accepted"]
        assert [call.args[0] for call in dispatch.call_args_list] == [1, 2]
        first = platform._harness.store.intents("default", "1")[0]
        second = platform._harness.store.intents("default", "2")[0]
        assert first["idempotency_key"] != second["idempotency_key"]
        assert platform.store.executions("default", 1)[0]["country_id"] == 1
        assert platform.store.executions("default", 2)[0]["country_id"] == 2
        for country in (1, 2):
            platform.harness(country).tick("default", str(country),
                observation(session_id="default", country_id=str(country)), run_models=False)
        assert dispatch.call_count == 2


def test_two_empire_native_offers_use_existing_broker_without_cross_scope_replay(tmp_path):
    native = native_fixtures.NativePlayTests()
    native.setUp()
    services = {("play", "0", "etc"): native.service,
                ("play", "1", "etc"): NativePlayService(native.provider,
                    native.authority.model_copy(update={"actor_country_id": 1}), campaign_id="play")}
    adapter = NativeHarnessAdapter(services, application_id="etc", domain="economy")
    platform = PlatformService(tmp_path, native_adapters=[adapter])
    flags, posts = {0: False, 1: False}, []

    def snapshot(command, actor, operator, frame):
        root = NativeNode("CCountry", actor)
        return CandidateSnapshot(replace(native.graph, actor=root, objects={root: "b" * 64}))

    def post(*args, **kwargs):
        assert {call.args[0].authority.actor_country_id for call in control.call_args_list} == {0, 1}
        country = kwargs["execution_country_id"]
        before = native.op.status()
        flags[country] = not flags[country]
        posts.append(country)
        candidate = native.store.get(args[1])
        value = receipt(candidate)
        value["response"]["payload"]["country_id"] = country
        value.update(before=before, after=native.op.status(), effect_query=args[6](before, native.op.status()))
        return value

    try:
        platform.save_settings({"session_id": "play"})
        install_guard_provider(platform)
        with patch.object(native.provider, "candidate_snapshot", side_effect=snapshot), \
             patch.object(NativePlayService, "control_native_ai", autospec=True,
                          return_value={"active": True, "synthetic": True}) as control, \
             patch.object(native.world, "country_ai_needs_stations", side_effect=lambda country: flags[country]), \
             patch.object(native.op, "submit_typed", side_effect=post), \
             native.provider.using_operator(native.op):
            offers = {}
            for country in (0, 1):
                platform.register_empire({"country_id": country})
                platform.save_empire_config(country, {"execution_authorized": True,
                    "allowed_actions": [native.cap.tool.action_type]})
                offered = services[("play", str(country), "etc")].available_instances(native.cap.tool.action_type)
                assert offered["status"] == "native_valid", offered
                offers[country] = offered["instances"][0]["instance_id"]
            assert offers[0] != offers[1]
            for country in (0, 1):
                plan = StructuredPlan.model_validate({"plan_id": "same-native-plan", "title": "Toggle",
                    "objective": "Scoped Native execution", "role": "economy", "tasks": [{
                        "node_id": "same-node", "title": "Toggle", "due": "immediate", "action": {
                            "action_type": native.cap.tool.action_type, "application_id": "etc",
                            "arguments": {"instance_id": offers[country]}}}]})
                harness = platform.harness(country)
                harness.plan_book.persist("play", str(country), plan, current_date="2200.01.01")
                result = harness.tick("play", str(country),
                    observation(session_id="play", country_id=str(country)), run_models=False)
                assert result.submitted[0]["accepted"], result
            assert posts == [0, 1] and flags == {0: True, 1: True}
            for country in (0, 1):
                platform.harness(country).tick("play", str(country),
                    observation(session_id="play", country_id=str(country)), run_models=False)
            other = services[("play", "1", "etc")].execute_instance(offers[0], request_id="wrong-empire")
            assert other.status == "rejected"
            assert posts == [0, 1]
    finally:
        platform.close()
        native.doCleanups()


def test_busy_empire_does_not_lose_new_observation_planning(platform):
    platform.observations.snapshot = SimpleNamespace(identity=SimpleNamespace(sha256="new"))
    platform.observations.timeline = 3
    platform.store.put("model_observation/default", "1", {"snapshot_id": "old", "timeline": 3})
    platform.store.put("model_observation/default", "2", {"snapshot_id": "new", "timeline": 3})
    platform.jobs["busy"] = {"job_id": "busy", "session_id": "default", "country_id": 1,
                             "state": "running", "kind": "governance"}
    queued = []

    def queue(kind, country, callback):
        queued.append((country, callback))
        return {"country_id": country}

    with patch.object(platform.observations, "update", return_value=False), \
         patch.object(platform.bridge, "_mark_observed"), \
         patch.object(platform, "_poll_session"), \
         patch.object(platform, "_current_autonomy_allowed", return_value=True), \
         patch.object(platform, "empire_enabled", return_value=True), \
         patch.object(platform, "_sync_diplomacy_date", return_value=False), \
         patch.object(platform, "_run_diplomacy_game_actions"), \
         patch.object(platform, "queue_job", side_effect=queue), \
         patch.object(platform, "_run_empire") as run:
        platform.tick()
        assert [country for country, _ in queued] == [2]
        platform.jobs["busy"]["state"] = "completed"
        queued.clear()
        platform.tick()
        for country, callback in queued:
            callback()
            assert run.call_args.kwargs["run_models"] is (country == 1)
    platform.observations.snapshot = None


def test_model_observation_marker_comes_from_processed_snapshot(platform):
    harness = platform.harness(1)
    view = observation(session_id="default", country_id="1").state
    with patch.object(platform, "visible", return_value=view), \
         patch.object(platform, "political_context", return_value={}), \
         patch.object(harness, "tick", return_value={}), \
         patch.object(platform, "_current_autonomy_allowed", return_value=True):
        platform._run_empire(1, process_diplomacy=False)
    assert platform.store.get("model_observation/default", "1") == {
        "snapshot_id": view["snapshot_id"], "timeline": view["timeline"]}
    assert platform.store.get("model_observation/default", "2") is None


def test_chat_does_not_consume_other_departments_observation(platform):
    harness = platform.harness(1)
    view = observation(session_id="default", country_id="1").state
    with patch.object(platform, "visible", return_value=view), \
         patch.object(platform, "political_context", return_value={}), \
         patch.object(harness, "tick", return_value={}), \
         patch.object(platform, "_current_autonomy_allowed", return_value=True):
        platform._run_empire(1, event={"kind": "player_message"}, process_diplomacy=False)
    assert platform.store.get("model_observation/default", "1") is None


def test_process_lock_blocks_all_empire_grants_and_cannot_be_reset_by_country(platform):
    value = install_guard_provider(platform)
    value["multiplayer_guard"].update(process_id=9876541, process_start_ticks="9876541")
    for country in (1, 2):
        platform.save_empire_config(country, {"execution_authorized": True,
                                              "allowed_actions": ["military_create_operation"]})
        assert platform.autonomous_domain_allowed(country, "military_create_operation")[0]
    value["multiplayer_guard"].update(sticky_locked=True, write_allowed=False, reason="multiplayer_observed")
    assert not platform.autonomous_domain_allowed(1, "military_create_operation")[0]
    value["multiplayer_guard"].update(sticky_locked=False, write_allowed=True)
    platform.save_empire_config(2, {"execution_authorized": True})
    assert not platform.autonomous_domain_allowed(2, "military_create_operation")[0]
    assert not platform.autonomous_domain_allowed(1, "military_create_operation")[0]


def test_authenticated_routes_are_readonly_and_not_private_route_bypasses(platform):
    platform.bridge.player_country_id = lambda: 0
    server, token = make_server(platform, token="operator-test")
    worker = threading.Thread(target=server.serve_forever, daemon=True)
    worker.start()

    def request(path, body=None, authorization=token):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}/api/platform/" + path,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Authorization": "Bearer " + authorization, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.load(response)

    try:
        with pytest.raises(urllib.error.HTTPError) as denied:
            request("developer/empires", authorization="wrong")
        assert denied.value.code == 401
        assert request("developer/empires/1")["empires"][0]["country_id"] == 1
        with pytest.raises(urllib.error.HTTPError):
            request("developer/empires/1", {})
        with pytest.raises(urllib.error.HTTPError):
            request("empires/1/plans")
        result = request("empires/1/config", model_config(1))
        assert "SECRET-" not in json.dumps(result)
        assert result["roles"]["economy"]["model"]["model"] == "model-1"
        platform.developer_mode = False
        with pytest.raises(urllib.error.HTTPError):
            request("developer/empires")
    finally:
        server.shutdown()
        worker.join(timeout=5)
        server.server_close()
