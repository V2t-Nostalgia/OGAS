"""Cold parser builds must not hold a department's planning worker."""
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from iag.platform.tests.test_automatic_turn import establish
from iag.platform.tests.test_byoa_participants import external, wait_offer
from iag.platform.tests.test_desktop_execution import desktop_backend
from iag.platform.tests.test_launch import install
from iag.platform.tests.test_read_only_planning import wait_job
from iag.platform.service import PlatformService


@pytest.fixture
def slow_parser_build(tmp_path, monkeypatch):
    from iag.rules import parser

    project = tmp_path / "parser" / "SlowBridge.csproj"
    project.parent.mkdir()
    project.write_text("<Project />", encoding="utf-8")
    entered, release = threading.Event(), threading.Event()
    calls = []
    original = subprocess.run

    def build(command, **kwargs):
        if command[:2] != ["dotnet", "build"]:
            return original(command, **kwargs)
        calls.append(command)
        entered.set()
        assert release.wait(20), "Test did not release the parser build"
        raise subprocess.TimeoutExpired(command, kwargs["timeout"])

    monkeypatch.setattr(parser, "default_cwtools_bridge", lambda: project)
    monkeypatch.setattr(parser.subprocess, "run", build)
    try:
        yield entered, release, calls
    finally:
        release.set()


def test_manual_delegate_does_not_wait_for_parser_build(desktop_backend, slow_parser_build):
    f = desktop_backend
    entered, release, calls = slow_parser_build
    establish(f, actions=("move_fleet",), enabled=False)
    military, _, _ = external(f, mode="department_delegate", department="military")
    f.runtime.paused = True
    f.service._poll_session()
    job = f.call("empires/0/chat", {"role": "military", "message": "Assess the fleet and wait."})
    try:
        assert entered.wait(3)
        try:
            offer = wait_offer(military)
        except AssertionError:
            state = f.call("jobs/" + job["job"]["job_id"])["state"]
            print({"chat_state": state, "native_posts": len(f.runtime.posts), "model_calls": f.completion.calls})
            raise
        review = "reviews/" + offer["review_id"]
        assert military(review + "/targets?action_type=start_research", status=403)["code"] == "action_outside_department"
        military(review + "/result", {"request_id": "cold-parser-wait", "snapshot_id": offer["snapshot_id"],
                                      "outcome": "no_change"})
        result = wait_job(f.call, job)
        assert result["rules_context"]["stage"] in {"queued", "scanning"}
        finished = f.call("jobs/" + job["job"]["job_id"])
        reply = finished["reply_message"]["text"]
        assert "submitted no changes" in reply
        assert "still being prepared" in reply
        assert "Send the assignment again" in reply
        assert "external_delegate_no_change" not in reply
        assert f.service._windows_department_snapshot(0) is None
        assert not release.is_set(), "The review must finish while the parser is still blocked"
        assert military(review)["state"] == "no_change"
        assert len(calls) == 1
        assert not f.runtime.posts and f.completion.calls == 0
    finally:
        release.set()


def test_prewarm_failure_finishes_chat_with_rules_unavailable(desktop_backend, slow_parser_build):
    f = desktop_backend
    entered, release, calls = slow_parser_build
    establish(f, actions=("move_fleet",), enabled=False)
    f.service.save_settings({"player_language": "zh-CN"})
    f.service._prewarm_rules = True
    f.runtime.paused = True
    f.service._poll_session()
    f.service.warm_rules()
    try:
        assert entered.wait(3)
        pending = wait_job(f.call, f.call("empires/0/chat", {"role": "military", "message": "Assess the fleet."}))
        assert pending == {"state": "rules_pending", "reason": "scanning"}
        release.set()
        deadline = time.monotonic() + 3
        while (status := f.call("status")["rules_index"])["stage"] != "failed" and time.monotonic() < deadline:
            time.sleep(.02)
        assert status["error_code"] == "rules_parser_build_timeout"
        assert "CWTools build timed out" in status["error"]
        failed = wait_job(f.call, f.call("empires/0/chat", {"role": "military", "message": "Assess again."}))
        assert failed == {"state": "rules_pending", "reason": "failed"}
        assert "规则资料暂不可用" in f.service._chat_response_text(failed, "military")
        assert len(calls) == 1
        assert not f.runtime.posts and f.completion.calls == 0
    finally:
        release.set()


def test_start_prewarms_once_and_planning_reuses_ready_service(tmp_path, monkeypatch):
    entered, release = threading.Event(), threading.Event()
    builds = []
    index = SimpleNamespace(close=lambda: None)
    service = PlatformService(tmp_path / "backend", read_only_planning=True)
    service.save_settings({"game_root": str(tmp_path / "game")})
    service._prewarm_rules = True

    def build(generation, settings, playset):
        builds.append(generation)
        entered.set()
        assert release.wait(5)
        service._rules = index
        return index

    monkeypatch.setattr(service, "_build_rules", build)
    monkeypatch.setattr(service, "tick", lambda: None)
    try:
        service.start()
        assert entered.wait(3)
        assert service._ready_rules() is None
        assert service._ready_rules() is None
        release.set()
        deadline = time.monotonic() + 3
        while service._rules is None and time.monotonic() < deadline:
            time.sleep(.01)
        assert service._ready_rules() is index
        assert service.rules() is index
        assert builds == [service._rules_generation]
    finally:
        release.set()
        service.close()
