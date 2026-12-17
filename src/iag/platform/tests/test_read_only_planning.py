"""Save-based planning uses the real HTTP boundary and a local model fixture."""
from contextlib import contextmanager
import json
import threading
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from apps.platform_backend.__main__ import make_server
from iag.harness.context import normalize_observation
from iag.harness.contracts import AgentRole
from iag.harness.economic_query import QUERY as ECONOMY_QUERY
from iag.harness.military_state import DESCRIBE as MILITARY_DESCRIBE, MilitaryBinding
from iag.harness.planner import HimaPlanningService
from iag.harness.tests.test_planner_runtime import PlanningCompletion
from iag.harness.tools import LazyToolRegistry, ToolRegistryError
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_bridge import write_fixture
from iag.stellaris.execution.broker import ReadOnlyPlanningDenied


@contextmanager
def platform_api(service):
    server, token = make_server(service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def call(path, body=None, *, status=200, method=None):
        request = Request(
            f"http://127.0.0.1:{server.server_port}/api/platform/{path}",
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urlopen(request, timeout=90) as response:
                code, payload = response.status, json.load(response)
        except HTTPError as error:
            with error:
                code, payload = error.code, json.load(error)
        assert code == status, (path, code, payload.get("error"))
        return payload

    try:
        call.origin = f"http://127.0.0.1:{server.server_port}"
        yield call
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
        service.close()


def wait_job(call, reply):
    path = "jobs/" + reply["job"]["job_id"]
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        job = call(path)
        if job["state"] not in {"queued", "running"}:
            assert job["state"] == "completed", (job["state"], job.get("error"))
            return job["result"]
        time.sleep(0.05)
    pytest.fail(f"Timed out: {path}")


def inspect_and_confirm(call, save):
    inspected = wait_job(call, call("identity/inspect", {"save_path": str(save), "follow_latest": False}))
    country = inspected["player_candidates"][0]["country_id"]
    confirmed = call("identity/confirm", {"country_id": country})["identity"]
    assert confirmed["verified"]
    return inspected, confirmed, country


def enable_planning(call, country):
    call("empire_selection", {"manage_player": True, "player_country_id": country})
    call(f"empires/{country}/config", {"roles": {
        role: {"model": {"model": f"model-{role}", "base_url": "http://127.0.0.1:1"}}
        for role in ("supreme_leader", "economy", "military", "diplomacy")
    }})


def test_background_rules_progress_preserves_observations_and_unblocks_departments(tmp_path, monkeypatch):
    save = write_fixture(tmp_path / "save")
    entered, finish = threading.Event(), threading.Event()
    builds = []

    class Index:
        package = {"status": "ready", "files": 12}
        index_source = "built"

        def close(self):
            pass

    def build(**options):
        builds.append(options["enabled_mods"])
        options["progress"]("building", 3, 12, 7)
        entered.set()
        assert finish.wait(5)
        options["progress"]("indexing", 12, 12, None)
        return Index()

    monkeypatch.setattr("iag.rules.RuleService", build)
    service = PlatformService(tmp_path / "data", read_only_planning=True, prewarm_rules=True)
    monkeypatch.setattr(service, "_ensure_rule_native_validators", lambda index: None)
    with platform_api(service) as call:
        try:
            _, _, country = inspect_and_confirm(call, save)
            enable_planning(call, country)
            call("settings", {"game_root": str(tmp_path / "game"), "enabled_mods": []})
            assert entered.wait(2)
            status = call("status")["rules_index"]
            assert status["stage"] == "building" and status["processed_files"] == 3 and status["total_files"] == 12
            assert status["eta_seconds"] == 7
            assert call(f"empires/{country}/state")["game_date"] == "2231.04.12"
            blocked = wait_job(call, call(f"empires/{country}/chat", {"role": "economy", "message": "Review research."}))
            assert blocked["state"] == "rules_pending"
            finish.set()
            deadline = time.monotonic() + 5
            while (status := call("status")["rules_index"])["stage"] != "ready" and time.monotonic() < deadline:
                time.sleep(.02)
            assert status["source"] == "built"
            assert status["processed_files"] == status["total_files"] == 12
            assert not service._rules_waiting()
            entered.clear()
            call("settings", {"enabled_mods": ["next-playset.mod"]})
            assert entered.wait(2)
            assert builds == [[], ["next-playset.mod"]]
        finally:
            finish.set()


@pytest.fixture
def deny_transport(monkeypatch):
    from iag.platform.native_composition import ConfiguredNativeServices
    from iag.stellaris.execution import native_runtime

    def unexpected(*args, **kwargs):
        pytest.fail("A live Native path was reached")

    monkeypatch.setattr(ConfiguredNativeServices, "from_path", unexpected)
    monkeypatch.setattr(native_runtime, "NativeRuntimeClient", unexpected)


def test_save_chat_persists_suggestions_and_does_not_schedule(tmp_path, deny_transport):
    fixture_completion = PlanningCompletion()

    def completion(endpoint, messages, **kwargs):
        if "You review a Supreme Leader chat draft" in messages[0]["content"]:
            return {"content": '{"index":0,"action":"keep"}'}
        if "Write the answer to the player's actual message" in messages[0]["content"]:
            return {"content": json.dumps(
                {"text": "I can help plan around this save.", "kind": "proposal", "evidence_refs": []}
            )}
        reply = fixture_completion(endpoint, messages, **kwargs)
        content = json.loads(reply["content"])
        for task in content.get("tasks", []):
            task["title"] = "Check the layout"
            task["action"] = {"action_type": "conditional_review", "arguments": {"condition": "Verify a free slot"}}
        return {"content": json.dumps(content)}
    data = tmp_path / "data"
    service = PlatformService(data, read_only_planning=True, completion_fn=completion,
                              native_play_config=tmp_path / "must-not-open.json")
    save = write_fixture(tmp_path / "saves")
    with platform_api(service) as call:
        assert call("settings")["read_only_planning"] is True
        call("settings", {"read_only_planning": False}, status=400)
        session = call("status")["session"]
        assert session["read_only_planning"] and not session["write_allowed"]
        assert call("tick", {})["state"] == "observation_unavailable"
        _, _, country = inspect_and_confirm(call, save)
        chat = f"empires/{country}/chat"
        call(chat, {"message": "Not yet enabled"}, status=400)
        enable_planning(call, country)
        service.harness(country).tick(service.session_id, str(country), service.visible(country),
                                      scheduled_roles=frozenset({AgentRole.SUPREME}))
        for role in ("supreme_leader", "economy", "military", "diplomacy"):
            reply = wait_job(call, call(chat, {"role": role, "message": "Plan from this save."}))
            assert not reply["errors"], (role, reply["errors"])
            assert not reply["submitted"]
        book = call(f"empires/{country}/plans")
        assert book["leader_context"]["strategy_summary"]
        assert {p["role"] for p in book["plans"]} == {"economy", "military", "diplomacy"}
        assert all(p["status"] == "advisory" and all(
            t["state"] == "suggested" and t["action"]["application_id"] is None
            for t in p["plan"]["tasks"]) for p in book["plans"])
        assert book["schedule"] == book["intents"] == []
        assert call("execution")["executions"] == []
        assert call("tick", {})["jobs"] == []
        session_id = service.session_id
    assert not (data / "harness.sqlite3").exists()
    for mode in (True, False):
        reopened = PlatformService(data, read_only_planning=mode)
        try:
            saved = reopened.harness(country).inspect_empire(session_id, str(country))
            assert saved["plans"] == (book["plans"] if mode else [])
            assert saved["schedule"] == saved["intents"] == []
        finally:
            reopened.close()


def test_leader_chat_instructions_survive_a_question_and_reach_next_departments(tmp_path, deny_transport):
    requests = {}
    directives = {"把科研排到第一位。": "economy", "别动我的第 1 舰队。": "military"}
    fixture_completion = PlanningCompletion()

    def complete(endpoint, messages, **kwargs):
        system = messages[0]["content"]
        wire = "\n".join(str(row.get("content", "")) for row in messages)
        if "You review a Supreme Leader chat draft" in system:
            rows = [{"index": 0, "action": "keep"}, {"confirm_direction": any(
                f'"quote":"{question}"' in wire for question in directives)}]
            return {"content": "\n".join(json.dumps(row) for row in rows)}
        if "Write the answer to the player's actual message" in system:
            question = messages[-1]["content"].rsplit("Player message: ", 1)[1]
            if question in directives:
                rows = [{"text": f"收到，你的指示是「{question}」", "kind": "acknowledgment", "evidence_refs": ["S1"]},
                        {"direction": {"quote": question, "departments": [directives[question]]}}]
            else:
                rows = [{"text": "也谢谢你。", "kind": "social", "evidence_refs": []}]
            return {"content": "\n".join(json.dumps(row, ensure_ascii=False) for row in rows)}
        requests[endpoint.model] = wire
        drafted = json.loads(fixture_completion(endpoint, messages, **kwargs)["content"])
        for task in drafted.get("tasks", []):
            task["action"] = {"action_type": "conditional_review", "arguments": {"condition": "Review saved evidence"}}
        return {"content": json.dumps(drafted)}

    service = PlatformService(tmp_path / "data", read_only_planning=True, completion_fn=complete)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        call("settings", {"player_language": "zh-CN"})
        route = f"empires/{country}/chat"
        for question in (*directives, "谢谢。"):
            result = wait_job(call, call(route, {"role": "supreme_leader", "message": question}))
            assert not result["errors"] and result["model_calls"] == 2
            if question in directives:
                assert question in result["role_responses"][0]["message"]
        harness = service.harness(country)
        obs = service.visible(country)
        result = harness.tick(service.session_id, str(country), obs,
                              scheduled_roles=frozenset({AgentRole.SUPREME}))
        assert not result.errors
        book = call(f"empires/{country}/plans")
        assert book["leader_context"]["strategy_summary"]
        rows = book["leader_context"]["operator_directions"]
        assert [(row["text"], row["departments"], row["source"]) for row in rows] == [
            (question, [department], "player_chat") for question, department in directives.items()
        ]
        result = harness.tick(service.session_id, str(country), obs,
                              scheduled_roles=frozenset({AgentRole.ECONOMY, AgentRole.MILITARY}),
                              all_scheduled_departments=True)
        assert not result.errors
        for question, department in directives.items():
            wire = requests[f"model-{department}"]
            assert "Standing player instructions" in wire and question in wire
            assert all(other not in wire for other in directives if other != question)
        assert not result.submitted and not call("execution")["executions"]


@pytest.mark.parametrize(("language", "grounding_text", "review_text"), [
    ("zh-CN", "这项任务未落地，需要补充证据。", "建议等下一次观测再复查。"),
    ("en", "This task still needs evidence.", "The recommendation is to review this with the next observation."),
])
def test_read_only_chat_revises_once_and_labels_remaining_wrong_reference(
    tmp_path, deny_transport, language, grounding_text, review_text,
):
    calls = []

    def complete(endpoint, messages, **kwargs):
        calls.append(messages)
        return {"content": json.dumps({
            "title": "Layout review", "objective": "Check a colony", "strategy_summary": "Review from the save.",
            "tasks": [{
                "node_id": "unknown", "title": "Unknown colony",
                "action": {"action_type": "conditional_review", "arguments": {"condition": "Review the colony"}},
                "references": [{"kind": "colony", "value": 99999}],
            }, {
                "node_id": "good", "title": "Check available evidence",
                "action": {"action_type": "conditional_review", "arguments": {"condition": "Verify the slot"}},
            }],
        })}

    service = PlatformService(tmp_path / "data", read_only_planning=True, completion_fn=complete)
    service.save_settings({"player_language": language})
    save = write_fixture(tmp_path / "saves")
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, save)
        enable_planning(call, country)
        reply = wait_job(call, call(f"empires/{country}/chat", {"role": "economy", "message": "Check the colony"}))
        assert len(calls) == 2
        assert "colony 99999 is not an observed ID" in calls[-1][-1]["content"]
        response, = reply["role_responses"]
        assert grounding_text in response["message"] and review_text in response["message"]
        assert "99999" not in response["message"]
        assert response["ungrounded_tasks"][0]["node_id"] == "unknown"
        book = call(f"empires/{country}/plans")
        plan, = book["plans"]
        bad, valid = plan["plan"]["tasks"]
        assert bad["state"] == "ungrounded" and bad["grounding_errors"]
        assert valid["state"] == "suggested"
        assert not (book["schedule"] or book["intents"] or reply["submitted"])


def test_saved_department_queries_keep_scope_and_are_read_only(tmp_path, deny_transport):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    save = write_fixture(tmp_path / "saves")
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, save)
        enable_planning(call, country)
        config = service._harness_config(country).model_copy(update={
            "economic_observation_mode": "evidence_summary",
            "compact_semantic_evidence": True,
        })
        observation = normalize_observation(
            service.visible(country), session_id=service.session_id, country_id=str(country)
        )
        registry = LazyToolRegistry(service.tools)
        assert all(tool.read_only for tool in registry.catalog(service.session_id, str(country)))
        planner = HimaPlanningService(config, tool_registry=registry, read_only_planning=True)
        economy = planner._tool_session(observation, AgentRole.ECONOMY)
        assert ECONOMY_QUERY in economy.loaded
        assert not economy.capability_directory()["actions"]
        result = economy.handle(ECONOMY_QUERY, {
            "queries": [{"dataset": "colonies", "select": ["planet_id", "districts", "zones"]}],
        })
        assert result["success"]
        assert result["result"]["snapshot_id"] == observation.snapshot_id
        wire = economy.presentation.request([], economy.schemas())[1]
        query_schema = next(t["function"]["parameters"] for t in wire
                            if t["function"]["name"] == ECONOMY_QUERY)
        assert "snapshot_id" not in query_schema["properties"]
        assert query_schema["required"] == ["queries"]
        sand = economy.handle("run_readonly_query", {
            "tools": [ECONOMY_QUERY],
            "code": f"result = call_tool({ECONOMY_QUERY!r}, arguments)",
            "inputs": {"arguments": {"queries": [{"dataset": "colonies", "select": ["planet_id"]}]}},
        })
        assert sand["success"]
        with pytest.raises(ValueError, match="Snapshot mismatch"):
            economy.handle(ECONOMY_QUERY, {
                "snapshot_id": "another-save", "queries": [{"dataset": "colonies"}],
            })
        for name in ("rules_lookup", "rules_catalog", "rules_field", "rules_references"):
            assert any(t["name"] == name for t in economy.handle(
                "search_tools", {"query": name})["tools"])

        binding = MilitaryBinding(observation)
        military = planner._tool_session(observation, AgentRole.MILITARY, military_binding=binding)
        assert MILITARY_DESCRIBE in military.loaded
        result = military.handle(
            MILITARY_DESCRIBE, {"binding": binding.ref, "variable": "$GALAXY_SYSTEMS"}
        )
        assert result["success"]
        assert not military.capability_directory()["actions"]
        for name in (ECONOMY_QUERY, "rules_lookup", "rules_catalog", "rules_field", "rules_references"):
            with pytest.raises(ToolRegistryError):
                military.handle("load_tools", {"names": [name]})
        with pytest.raises(ToolRegistryError):
            economy.handle("load_tools", {"names": [MILITARY_DESCRIBE]})


@pytest.mark.parametrize("port, method, args", [
    ("service", "connect_game", ()),
    ("service", "session_producer", ()),
    ("service", "_prepare_native_control", ()),
    ("service", "prepare_harness_action", ("default", 0, None)),
    ("service", "validate_native_rule_candidate", (None,)),
    ("service", "dispatch_allowed", ("default", 0, {})),
    ("service", "submit", (None,)),
    ("service", "verify", (None, None)),
    ("service", "reconcile", (None,)),
    ("service", "diplomacy", ()),
    ("executor", "native_client", ()),
    ("executor", "native_status", ()),
    ("executor", "connect", ()),
    ("executor", "validate_native_action", ()),
    ("executor", "submit", (None,)),
    ("executor", "submit_prepared", (None,)),
    ("executor", "verify", (None, None)),
    ("broker", "execute", (None,)),
    ("broker", "execute_sequence", (None,)),
])
def test_live_service_boundaries(tmp_path, deny_transport, port, method, args):
    service = PlatformService(tmp_path, read_only_planning=True)
    try:
        target = {"service": service, "executor": service.executor, "broker": service.executor.broker}[port]
        with pytest.raises(ReadOnlyPlanningDenied):
            getattr(target, method)(*args)
        assert service.store.executions(service.session_id) == []
    finally:
        service.close()


def test_http_and_model_writes_are_denied_before_queueing(tmp_path, deny_transport):
    service = PlatformService(tmp_path, read_only_planning=True)
    service.register_empire({"country_id": 0, "name": "First"})
    with platform_api(service) as call:
        writes = [("connect", {})]
        writes.extend(("military/0", {"operation": name}) for name in (
            "create_group", "create_operation", "edit_operation", "release_task", "release_control",
        ))
        writes.extend(("diplomacy/0", {"action": name}) for name in ("mail_send", "mail_submit", "mail_retry"))
        for path, body in writes:
            denied = call(path, body, status=403)
            assert (denied["type"], denied["code"]) == ("ReadOnlyPlanningDenied", "read_only_planning")
        assert call("status")["jobs"] == []
        capabilities = call("capabilities")
        assert capabilities["tools"] == []
        assert capabilities["backend_ids"] == []
        session = service.session_id
        tools = service.tools.catalog(session_id=session, country_id=0)
        assert all(t["read_only"] for t in tools)
        for name in ("military_create_operation", "diplomacy_action", "inspect_diplomacy_actions",
                     "automation__current_instances", "rules_validate_candidate"):
            assert name not in {t["name"] for t in tools}
            with pytest.raises(ReadOnlyPlanningDenied):
                service.tools.invoke(session_id=session, country_id=0, name=name, arguments={})
        with pytest.raises(ReadOnlyPlanningDenied):
            service.queue_job("governance", 0, pytest.fail)


def test_default_mode_does_not_admit_save_only_chat(tmp_path, monkeypatch):
    service = PlatformService(tmp_path)
    service.register_empire({"country_id": 0, "name": "First"})
    monkeypatch.setattr(service.executor, "native_status", lambda: {})
    try:
        assert service.settings()["read_only_planning"] is False
        with pytest.raises(SessionWriteDenied):
            service.chat(0, {"message": "Plan from a save."})
    finally:
        service.close()

