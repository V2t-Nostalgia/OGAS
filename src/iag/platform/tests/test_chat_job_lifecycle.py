"""Real chat HTTP route; controlled offline completions, never a Native session."""
import json
import os
from pathlib import Path
import threading
import time
from concurrent.futures import Future

import pytest

from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_bridge import write_fixture
from iag.platform.tests.test_read_only_planning import (
    enable_planning, inspect_and_confirm, platform_api, wait_job,
)


def final_plan():
    return {"tool_calls": [{"id": "offline-final", "type": "function", "function": {
        "name": "finalize_plan", "arguments": json.dumps({"tasks": []})}}]}


def terminal(call, job):
    until = time.monotonic() + 10
    while time.monotonic() < until:
        value = call("jobs/" + job["job_id"])
        if value["state"] in {"completed", "failed", "cancelled"}:
            return value
        threading.Event().wait(0.01)
    pytest.fail("chat job did not reach its controlled terminal state")


def evidence(name, payload):
    if os.environ.get("OGAS_CHAT_JOB_EVIDENCE_DIR"):
        path = Path(os.environ["OGAS_CHAT_JOB_EVIDENCE_DIR"])
        path.mkdir(parents=True, exist_ok=True)
        (path / (name + ".json")).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def test_two_actual_chat_requests_keep_ids_fifo_and_replies(tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []

    def complete(endpoint, messages, **kwargs):
        calls.append(endpoint.model)
        if len(calls) == 1:
            entered.set()
            assert release.wait(10), "test did not release its blocked completion"
        return final_plan()

    service = PlatformService(tmp_path / "data", read_only_planning=True, completion_fn=complete)
    with platform_api(service) as call:
        try:
            _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
            enable_planning(call, country)
            path = f"empires/{country}/chat"
            lock = service._empire_locks.setdefault(country, threading.Lock())
            with lock:
                first = call(path, {"role": "military", "message": "现有舰队前进到盖尔多", "client_message_id": "client-a"})
                assert call("jobs/" + first["job"]["job_id"])["state"] == "queued"
                assert not entered.is_set()
            assert entered.wait(5)
            second = call(path, {"role": "military", "message": "现有舰队前进到盖尔多", "client_message_id": "client-b"})
            reading = call(path)
            assert [row["client_message_id"] for row in reading["messages"]] == ["client-a", "client-b"]
            assert [row["state"] for row in reading["jobs"]] == ["running", "queued"]
            one, two = first["job"], second["job"]
            blocked = {"first": call("jobs/" + one["job_id"]), "second": call("jobs/" + two["job_id"])}
            assert one["user_message_id"] != two["user_message_id"]
            assert first["user_message"]["id"] == one["user_message_id"]
            assert second["user_message"]["id"] == two["user_message_id"]
            assert call("jobs/" + one["job_id"])["state"] == "running"
            assert call("jobs/" + two["job_id"])["state"] == "queued"
            assert len(calls) == 1
            release.set()
            wait_job(call, first)
            wait_job(call, second)
            jobs = [call("jobs/" + job["job_id"]) for job in (one, two)]
            history = call(path)["messages"]
            assert [m["speaker"] for m in history] == ["user", "user", "assistant", "assistant"]
            assert [j["reply_message_id"] for j in jobs] == [history[2]["id"], history[3]["id"]]
            assert all(j["role"] == "military" and j["reply_message"]["reply_to"] == j["user_message_id"] for j in jobs)
            links = service.store.items("chat_jobs/" + service.session_id)
            assert all(links[j["job_id"]]["reply_message_id"] == j["reply_message_id"] for j in jobs)
            evidence("fifo-chat-requests", {"blocked": blocked, "completed": jobs, "history": history,
                     "durable_associations": links, "native_executions": []})
            assert not service.store.executions(service.session_id, country)
        finally:
            release.set()


def test_failed_chat_has_own_role_reply_and_next_request_still_runs(tmp_path):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        # The actual route and job runner stay real; only the department future fails.
        def run(country_id, event, **kwargs):
            if event["payload"]["message"] == "first":
                raise RuntimeError("offline model failure")
            return {"errors": [], "role_responses": [{"role": "military", "message": "Second reply"}]}
        service._run_empire = run
        path = f"empires/{country}/chat"
        first = call(path, {"role": "military", "message": "first"})
        second = call(path, {"role": "military", "message": "second"})
        wait_job(call, second)
        failed = call("jobs/" + first["job"]["job_id"])
        assert failed["state"] == "failed" and failed["error"] == "offline model failure"
        assert failed["reply_message"]["role"] == "military"
        assert failed["reply_message"]["reply_to"] == first["user_message"]["id"]
        assert failed["reply_message_id"] != call("jobs/" + second["job"]["job_id"])["reply_message_id"]
        evidence("failed-chat", {"failed": failed, "next": call("jobs/" + second["job"]["job_id"]),
                                "history": call(path)["messages"]})
        assert not service.store.executions(service.session_id, country)


def test_fast_inline_job_has_message_association_before_callback(tmp_path):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        original = service.pool
        class InlinePool:
            def submit(self, fn):
                f = Future()
                try:
                    f.set_result(fn())
                except Exception as error:
                    f.set_exception(error)
                return f
            def shutdown(self, **kwargs):
                original.shutdown(**kwargs)
        service.pool = InlinePool()
        service._run_empire = lambda *a, **kw: {"role_responses": [{"role": "military", "message": "Ready"}]}
        result = call(f"empires/{country}/chat", {"role": "military", "message": "status"})
        job = result["job"]
        assert job["state"] == "completed"
        assert job["reply_message"]["job_id"] == job["job_id"]
        replies = [r for r in service.store.events_after(service.session_id, (country,)) if r["kind"] == "department_reply"]
        assert replies[-1]["payload"]["job_id"] == job["job_id"]
        assert replies[-1]["payload"]["user_message_id"] == result["user_message"]["id"]
        evidence("fast-inline-completion", {"response": result, "reply_events": replies})


def test_model_result_errors_are_failed_not_a_successful_empty_reply(tmp_path):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        service._run_empire = lambda *a, **kw: {"errors": ["offline_completion_failed"], "role_responses": []}
        result = call(f"empires/{country}/chat", {"role": "military", "message": "status"})
        job = terminal(call, result["job"])
        assert job["state"] == "failed"
        assert job["reply_message_id"] and job["result"]["errors"] == ["offline_completion_failed"]


def test_denied_chat_never_queues_a_model_or_a_submit(tmp_path):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        # Exercise the existing write/autonomy gate without contacting Native.
        service._operator_read_only = False
        service._desktop_native = True
        def denied():
            raise SessionWriteDenied("game_not_paused")
        service._require_current_autonomy = denied
        service._run_empire = lambda *a, **kw: pytest.fail("denied chat ran a department")
        response = call(f"empires/{country}/chat", {"role": "military", "message": "move"}, status=403)
        assert response["error"] == "game_not_paused"
        assert not [j for j in service.jobs.values() if j["kind"] == "chat"]
        assert not service.store.messages(service.session_id, country)
        assert not service.store.executions(service.session_id, country)
        service._desktop_native = False
        service._operator_read_only = True


def test_cancelled_queued_chat_has_own_terminal_notice_without_running(tmp_path):
    entered, release = threading.Event(), threading.Event()
    calls = []
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    with platform_api(service) as call:
        try:
            _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
            enable_planning(call, country)
            def run(country_id, event, **kwargs):
                calls.append(event["payload"]["message"])
                entered.set()
                assert release.wait(10)
                return {"role_responses": [{"role": "military", "message": "First reply"}]}
            service._run_empire = run
            path = f"empires/{country}/chat"
            first = call(path, {"role": "military", "message": "first"})
            assert entered.wait(5)
            second = call(path, {"role": "military", "message": "second"})
            job = service.jobs[second["job"]["job_id"]]
            job.update(state="cancelled", error="autonomy_disabled")
            release.set()
            terminal(call, first["job"])
            # Complete the first turn's Future callbacks before inspecting cancellation metadata.
            until = time.monotonic() + 5
            while not job.get("reply_message_id") and time.monotonic() < until:
                threading.Event().wait(0.01)
            assert calls == ["first"]
            assert job["state"] == "cancelled" and job["reply_message_id"]
            assert job["reply_message"]["reply_to"] == second["user_message"]["id"]
            assert not service.store.executions(service.session_id, country)
        finally:
            release.set()


def test_persisted_unfinished_chat_reports_unknown_after_restart_without_replay(tmp_path):
    data = tmp_path / "data"
    service = PlatformService(data, read_only_planning=True)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        msg = service.store.message(service.session_id, country, "economy", "user", "prior message")
        service.store.put("chat_jobs/" + service.session_id, "prior-job", {
            "job_id": "prior-job", "country_id": country, "role": "economy",
            "state": "queued", "user_message_id": msg["id"], "client_message_id": "prior-client",
        })
    service = PlatformService(data, read_only_planning=True)
    service._run_empire = lambda *a, **kw: pytest.fail("interrupted job was replayed")
    with platform_api(service) as call:
        history = call(f"empires/{country}/chat")
        assert history["messages"][-1]["job_id"] == "prior-job"
        assert history["jobs"][0]["state"] == "failed"
        assert history["jobs"][0]["_messages"]["error"]["key"] == "chat.delivery.interrupted"
        assert not service.jobs
        assert not service.store.executions(service.session_id, country)
