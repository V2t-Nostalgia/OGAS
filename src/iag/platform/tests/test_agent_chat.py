"""Talking to a minister over the real HTTP routes, with a scripted model and no game."""
import json
import time

from iag.platform.service import PlatformService
from iag.platform.tests.test_bridge import write_fixture
from iag.platform.tests.test_read_only_planning import enable_planning, inspect_and_confirm, platform_api


def until_turn_ends(call, country, cursor):
    events, deadline = [], time.monotonic() + 20
    while time.monotonic() < deadline:
        page = call(f"empires/{country}/agent/events?after={cursor['cursor']}&epoch={cursor['epoch']}&wait=5")
        assert not page["reset"]
        events += page["events"]
        cursor = page
        if any(event["type"].startswith("turn.") and event["type"] != "turn.started" for event in events):
            return events
    raise AssertionError("the turn did not end")


def test_a_minister_answers_without_a_game_reads_the_save_streams_and_remembers(tmp_path):
    requests = []

    def complete(endpoint, messages, *, request_options=None, tools=None,
                 visible_delta_callback=None, reasoning_delta_callback=None):
        requests.append({"messages": [dict(m) for m in messages],
                         "tools": [tool["function"]["name"] for tool in tools or []]})
        if len(requests) == 1:
            return {"role": "assistant", "content": "", "tool_calls": [{
                "id": "call-1", "type": "function",
                "function": {"name": "observe_empire", "arguments": json.dumps({"domain": "economy"})}}]}
        reply = "Minerals look fine." if len(requests) == 2 else "You asked about minerals."
        for piece in reply.split(" "):
            visible_delta_callback(piece + " ")
        return {"role": "assistant", "content": reply}

    service = PlatformService(tmp_path / "data", read_only_planning=True, completion_fn=complete)
    with platform_api(service) as call:
        _, _, country = inspect_and_confirm(call, write_fixture(tmp_path / "saves"))
        enable_planning(call, country)
        cursor = call(f"empires/{country}/agent/events?after=0")

        accepted = call(f"empires/{country}/chat", {"role": "economy", "message": "How are minerals?"})
        assert accepted["kind"] == "user" and accepted["input_id"]
        events = until_turn_ends(call, country, cursor)

        assert {event["role"] for event in events} == {"economy"}
        assert [event["delta"] for event in events if event["type"] == "item.delta"] == ["Minerals ", "look ", "fine. "]
        tool = next(e["item"] for e in events if e["type"] == "item.completed" and e["item"]["item_type"] == "tool_call")
        assert tool["name"] == "observe_empire" and tool["ok"] and json.loads(tool["result"])
        assert events[-1]["type"] == "turn.completed" and events[-1]["tool_calls"] == 1
        assert "observe_empire" in requests[0]["tools"]
        assert requests[0]["messages"][0]["content"].startswith("You are the Ministry of Economy")
        assert requests[0]["messages"][-1]["content"].endswith("How are minerals?")

        cursor = call(f"empires/{country}/agent/events?after=0")
        call(f"empires/{country}/chat", {"role": "economy", "message": "What did I just ask?"})
        until_turn_ends(call, country, cursor)
        assert [m["role"] for m in requests[2]["messages"]] == ["system", "user", "assistant", "tool", "assistant", "user"]

        transcript = call(f"empires/{country}/chat?role=economy")
        assert [(item["item_type"], item.get("text", item.get("name"))) for item in transcript["items"]] == [
            ("user_message", "How are minerals?"), ("tool_call", "observe_empire"),
            ("agent_message", "Minerals look fine."), ("user_message", "What did I just ask?"),
            ("agent_message", "You asked about minerals.")]
        assert transcript["running"] is None and transcript["queued"] == []
        # Another minister has a conversation of its own.
        assert call(f"empires/{country}/chat?role=military")["items"] == []


def test_event_choices_are_available_to_each_responsible_minister(monkeypatch, tmp_path):
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    try:
        action = "select_event_option"
        monkeypatch.setattr(service, "_actor_native_actions", lambda c: {action} if c in (0, 7) else set())
        for country in (0, 7):
            for role in ("economy", "military", "diplomacy"):
                assert set(service.agents._actions(country, role)) == {action}
            assert service.agents._actions(country, "supreme_leader") == {}
        assert service.agents._actions(8, "economy") == {}
    finally:
        service.close()
