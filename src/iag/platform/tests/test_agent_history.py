"""Exercise the actual save observer, Chat store, model context and task queues."""
import json
import shutil
import threading
import zipfile

import pytest

from iag.agent.tools import ToolCall
from iag.platform.agents import ROLE_OF
from iag.platform.service import PlatformService
from iag.platform.tests.test_bridge import write_fixture
from iag.platform.tests.test_read_only_planning import enable_planning, inspect_and_confirm, platform_api


def save(service, name):
    source = service.observations.original
    path = source.with_name(name + ".sav")
    with zipfile.ZipFile(source) as old, zipfile.ZipFile(path, "w") as new:
        for member in old.namelist():
            new.writestr(member, old.read(member))
        new.comment = name.encode()
    service.save_settings({"save_path": "", "save_directory": str(path.parent)})
    assert service.observe()
    assert service.observations.original == path
    return path


def test_two_governments_same_day_forks_and_restart(tmp_path):
    requests = []
    def reply(endpoint, messages, **kwargs):
        requests.append(json.dumps(messages))
        return {"role": "assistant", "content": "OK"}

    profile = tmp_path / "data"
    service = PlatformService(profile, read_only_planning=True, completion_fn=reply)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        agents = service.agents
        session = service.session_id
        service.store.put("empires/" + session, "13", {"country_id": 13, "name": "Other", "enabled": True})
        def chats():
            for owner in (country, 13):
                for role in ROLE_OF:
                    yield agents._session(agents.key(owner, role)).store

        for chat in chats():
            chat.append("user", "root " + chat.conversation_id)
        base = save(service, "base")
        origin = agents.history.head["checkpoint_id"]
        point = service.store.get("agent_checkpoint/" + session, origin)
        assert len(point["cursors"]) == 8 and point["parent"]
        for chat in chats():
            chat.append("assistant", "sibling A")
            chat.set_state("summary", "sibling A")
        a = save(service, "a")
        for chat in chats():
            chat.append("user", "discarded")
        previous = agents.transcript(country, "economy")
        service.follow_loaded_save(base)
        assert agents.history.head["checkpoint_id"] == origin
        assert agents.tail(country, 0, epoch=previous["live"]["epoch"])["reset"]
        for chat in chats():
            assert len(chat.rows()) == 1 and chat.rows()[0]["content"].startswith("root ")
            assert chat.get_state("summary") is None
            chat.append("assistant", "sibling B")
        b = save(service, "b")
        b_point = agents.history.head["checkpoint_id"]
        assert service.store.get("agent_checkpoint/" + session, b_point)["parent"] == origin
        assert [cut for _, cut in agents.history.mail_ancestors()] == [point["written_ns"]]
        agents.send(country, "economy", "on B")
        assert agents.runtime.idle(15), agents.transcript(country, "economy")["turns"]
        assert requests, agents.transcript(country, "economy")["turns"]
        assert "sibling B" in requests[-1] and "sibling A" not in requests[-1] and "discarded" not in requests[-1]
        items = agents.transcript(country, "economy")["items"]
        assert items[-1]["game_date"] == point["game_date"] and items[-1]["checkpoint_id"] == b_point
        assert items[-1]["timeline"] != items[0]["timeline"]
        service.follow_loaded_save(a)
        for chat in chats():
            assert [m["content"] for m in chat.rows()][1:] == ["sibling A"]
        a_scope = agents.history.scope
        assert a_scope != session
        assert agents.transcript(country, "economy")["session_id"] != previous["session_id"]

    with platform_api(PlatformService(profile, read_only_planning=True)) as call:
        # HTTP routes use the same branch even after the old autosave directory is scanned again.
        wait = call("tick", {"run_models": False})
        assert wait["game_date"] == point["game_date"]
        assert call(f"empires/{country}/chat?role=economy")["items"][-1]["text"] == "sibling A"

    service = PlatformService(profile, read_only_planning=True)
    with platform_api(service):
        service.observe()
        assert service.agent_history.scope == a_scope
        copy = b.with_name("copy.sav")
        shutil.copyfile(b, copy)
        service.follow_loaded_save(copy)
        assert service.agent_history.head["checkpoint_id"] == b_point
        assert service.agents.transcript(country, "economy")["items"][-1]["text"] == "sibling B"


def test_loaded_save_cuts_off_late_model_and_standing_orders(tmp_path):
    started = threading.Event()
    finish = threading.Event()
    def reply(endpoint, messages, **kwargs):
        started.set()
        assert finish.wait(10)
        return {"role": "assistant", "content": "late", "tool_calls": [
            {"type":"function", "id":"old", "function":{"name":"wake_me",
             "arguments":json.dumps({"in_months": 1, "reason":"future reminder"})}}]}

    service = PlatformService(tmp_path / "profile", read_only_planning=True, completion_fn=reply)
    with platform_api(service) as call:
        base = write_fixture(tmp_path / "saves")
        _, _, country = inspect_and_confirm(call, base)
        enable_planning(call, country)
        a = service.agents
        old = a.history.scope
        role = "economy"
        key = a.key(country, role)
        tool = next(t for t in a._tools(country, role) if t.name == "wake_me")
        task = ToolCall(key, "turn", "call", "wake_me", lambda: False)
        tool.handler({"in_months": 1, "reason":"old"}, task)
        service.store.put(f"fronts/{old}/0/{country}", "plans", {"future": {}})
        service.store.put("agent_wake/" + old, f"{country}/clock", "2250.01.01")
        old_db = service._harness_path("harness.sqlite3")
        a.send(country, role, "abandoned")
        assert started.wait(12), a.transcript(country, role)["turns"]
        service.store.put(f"routines/{old}/0/{country}", role, {"future": {}})
        worker = a.runtime._workers[key]
        a.send(country, role, "queued")
        try:
            service.follow_loaded_save(base)
            with pytest.raises(InterruptedError):
                tool.handler({"in_months": 1, "reason":"old"}, task)
        finally:
            finish.set()
            worker.thread.join(5)
        assert not a.transcript(country, role)["items"]
        assert not a.transcript(country, role)["queued"]
        assert service._harness_path("harness.sqlite3") != old_db
        assert not service.store.items("agent_reminders/" + a.history.scope)
        assert not service.store.items("agent_wake/" + a.history.scope)
        assert not service.fronts.status(country)
        assert not service.store.items(f"routines/{old}/{a.history.timeline}/{country}")
        assert len(service.store.items("agent_reminders/" + old)) == 1


def test_multiple_saves_between_polls_and_exact_native_receipt(tmp_path):
    from iag.platform.single_player import _record_result

    s = PlatformService(tmp_path / "profile", read_only_planning=True)
    with platform_api(s) as call:
        base = write_fixture(tmp_path / "saves")
        _, _, country = inspect_and_confirm(call, base)
        enable_planning(call, country)
        s.save_settings({"save_directory": str(base.parent), "save_path": ""})
        a = s.agents
        chat = a._session(a.key(country, "military")).store
        head = s.agent_history.head["checkpoint_id"]
        chat.append("user", "before")
        first = write_fixture(tmp_path / "saves", date="2231.04.13")
        chat.append("user", "between")
        second = write_fixture(tmp_path / "saves", date="2231.04.14")
        chat.append("user", "after")
        assert s.observe()
        points = s.store.items("agent_checkpoint/" + s.session_id)
        assert len(points) == 3
        last = points[a.history.head["checkpoint_id"]]
        earlier = points[last["parent"]]
        assert earlier["parent"] == head
        assert earlier["cursors"][chat.conversation_id] < last["cursors"][chat.conversation_id]
        third = write_fixture(tmp_path / "saves", date="2231.04.15")
        _record_result(s, third.parent, {"id": "manual", "action": "save"},
                       {"outcome": "confirmed", "result": {"path": third.name}})
        assert a.history.head["game_date"] == "2231.04.15"
        assert not s.observe()
        assert len(s.store.items("agent_checkpoint/" + s.session_id)) == 4
        s.follow_loaded_save(second)
        assert [r["text"] for r in a.transcript(country, "military")["items"]] == ["before", "between"]
        s.follow_loaded_save(first)
        assert [r["text"] for r in a.transcript(country, "military")["items"]] == ["before"]
        s.observations.game_date = "2231.04.01"
        a._session(a.key(country, "military")).store.append("user", "floor")
        assert a.transcript(country, "military")["items"][-1]["game_date"] == "2231.04.13"


def test_unidentified_same_date_world_replacement_has_no_ancestors(tmp_path):
    from iag.platform.tests.test_shared_live_reading import Reader

    s = PlatformService(tmp_path / "profile", read_only_planning=True)
    with platform_api(s) as call:
        base = write_fixture(tmp_path / "saves", date="2200.01.01")
        _, _, country = inspect_and_confirm(call, base)
        enable_planning(call, country)
        a = s.agents
        reader = Reader()
        raw = reader.read_world
        def read(*args, **kwargs):
            snap = raw(*args, **kwargs)
            snap.world_identity, snap.world_generation = 101, reader.generation
            return snap
        reader.read_world = read
        reader.generation = 2
        s.observations.attach_live_reader(reader)
        s.observations.renew_live()
        a._session(a.key(country, "military")).store.append("user", "discarded")
        reader.generation += 1
        s.observations.renew_live()
        s.sync_agent_history()
        assert a.history.timeline == 1
        assert a.history.head.get("checkpoint_id") is None
        assert not a.transcript(country, "military")["items"]


def test_running_python_job_cannot_schedule_work_on_loaded_branch(tmp_path, monkeypatch):
    service = PlatformService(tmp_path / "profile", read_only_planning=True)
    entered, release = threading.Event(), threading.Event()
    def read(**kwargs):
        entered.set()
        assert release.wait(12)
        return {}

    with platform_api(service) as call:
        base = write_fixture(tmp_path / "saves")
        _, _, country = inspect_and_confirm(call, base)
        enable_planning(call, country)
        a = service.agents
        old = a.history.scope
        role = "economy"
        monkeypatch.setattr(service.tools, "invoke", read)
        tool = next(t for t in a._tools(country, role) if t.name == "run_python")
        task = ToolCall(a.key(country, role), "turn", "call", "run_python", lambda: False)
        result = tool.handler({"background": True,
            "code": "observe_empire(domain='system')\nwake_me(in_months=1, reason='stale')"}, task)
        program = a._jobs[(old, country, role)].jobs[result["job_id"]]
        try:
            assert entered.wait(8), program.status()
            service.follow_loaded_save(base)
        finally:
            release.set()
        assert program.done.wait(5)
        assert program.state == "cancelled"
        assert not a._jobs
        assert not service.store.items("agent_reminders/" + old)
        assert not service.store.items("agent_reminders/" + a.history.scope)
