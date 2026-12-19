"""What a player can expect from any agent harness, checked against a scripted model."""

from __future__ import annotations

import json
import threading
import time

import pytest

from iag.agent import AgentRuntime, AgentSession, EventLog, ModelBinding, Tool
from iag.core.conversation_store import ConversationStore
from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.infrastructure.llm.providers import LLMConnectionError


def endpoint(window=64_000):
    return ModelEndpoint(
        endpoint_id="scripted", model="scripted", model_transport="openai_sdk",
        provider="chat_completions_compatible", base_url="https://offline.example.test/v1",
        auth_mode="none", supports_reasoning=True, supports_tools=True,
        model_context_window_tokens=window, max_output_tokens=512, priority=0, enabled=True)


def call(name, **arguments):
    return {"id": f"call_{name}_{len(json.dumps(arguments))}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(arguments)}}


class Model:
    """Answers from a script and remembers every request it was sent."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests = []
        self.usage = True

    def __call__(self, endpoint, messages, *, request_options=None, tools=None,
                 visible_delta_callback=None, reasoning_delta_callback=None):
        self.requests.append({"messages": [dict(m) for m in messages], "tools": tools})
        reply = self.replies.pop(0)
        if callable(reply):
            reply = reply(messages)
        if isinstance(reply, Exception):
            raise reply
        for piece in reply.get("stream_reasoning", ()):
            reasoning_delta_callback(piece)
        for piece in reply.get("stream", ()):
            visible_delta_callback(piece)
        content = reply.get("content", "".join(reply.get("stream", ())))
        return {"role": "assistant", "content": content, "tool_calls": reply.get("tool_calls"),
                "reasoning_content": "".join(reply.get("stream_reasoning", ())) or reply.get("reasoning"),
                **({"usage": {"prompt_tokens": 100, "completion_tokens": 10, "cached_input_tokens": 60}}
                   if self.usage else {})}


def build(tmp_path, model, tools=(), *, window=64_000, session_id="s1", **options):
    events = EventLog(tmp_path / "events.sqlite3")
    store = ConversationStore(tmp_path / "conversations.sqlite3", conversation_id=session_id)
    session = AgentSession(
        session_id, store=store, events=events, system_prompt="You are a minister.",
        tools=list(tools), model=ModelBinding(endpoint(window), {}, model), sleep=lambda _: None, **options)
    return session, events, store


def types(events, seq=0):
    return [event["type"] for event in events.after(seq)["events"]]


LEDGER = Tool("read_ledger", "Read the treasury.", {"type": "object", "properties": {}},
              lambda arguments, call: {"minerals": 420})


def test_a_turn_runs_tools_until_the_model_answers_and_the_next_turn_inherits_everything(tmp_path):
    model = Model({"tool_calls": [call("read_ledger")]}, {"content": "We hold 420 minerals."},
                  {"content": "As I said, 420."})
    session, events, _ = build(tmp_path, model, [LEDGER])

    first = session.run_turn("How many minerals do we have?")
    assert (first.state, first.text, first.rounds, first.tool_calls) == ("completed", "We hold 420 minerals.", 2, 1)
    assert first.usage == {"input_tokens": 200, "output_tokens": 20, "cached_input_tokens": 120}

    metrics = [row for row in events.after(0)["events"] if row["type"] == "request.metrics"]
    assert [(m["prompt_tokens"], m["cached_input_tokens"]) for m in metrics] == [(100,60), (100,60)]
    session.run_turn("Say it again.")
    replayed = model.requests[2]["messages"]
    assert [m["role"] for m in replayed] == ["system", "user", "assistant", "tool", "assistant", "user"]
    assert replayed[2]["tool_calls"][0]["function"]["name"] == "read_ledger"
    assert json.loads(replayed[3]["content"]) == {"minerals": 420}
    assert replayed[4]["content"] == "We hold 420 minerals."
    # Append-only: the second turn's request starts with the whole first turn, unchanged.
    assert replayed[:4] == model.requests[1]["messages"]


def test_review_due_during_final_report_runs_next_without_another_tick(tmp_path):
    model = Model({"content": "Report filed."}, {"content": "Physics selected."})
    due = threading.Event()
    due.set()

    def handoff():
        if not due.is_set():
            return False
        due.clear()
        runtime.submit("s1", "Physics slot open", kind="wake")
        return True

    session, events, _ = build(tmp_path, model, yield_review=handoff)
    runtime = AgentRuntime(events, lambda _: session)
    try:
        runtime.submit("s1", "Quarterly review", kind="wake")
        assert runtime.idle(timeout=5)
        assert types(events).count("review.handoff") == 1
        assert types(events).count("turn.completed") == 2
        assert [m["content"] for m in model.requests[1]["messages"][-2:]] == [
            "Report filed.", "Physics slot open"]
    finally:
        runtime.close()


def test_player_and_interrupted_turns_do_not_trigger_review(tmp_path):
    model = Model({"content": "As requested."})
    session, events, _ = build(tmp_path, model, yield_review=lambda: True)
    assert session.run_turn("Report").text == "As requested."
    assert session.run_turn("Review", kind="wake", interrupted=lambda: True).state == "interrupted"
    assert "review.handoff" not in types(events)


def test_the_conversation_survives_a_restart(tmp_path):
    session, _, _ = build(tmp_path, Model({"content": "Noted: Sirius is the unity world."}))
    session.run_turn("Sirius specialises in unity.")

    model = Model({"content": "Bureaucratic centres on Sirius."})
    restarted, _, _ = build(tmp_path, model)
    restarted.run_turn("What did I tell you about Sirius?")
    assert [m["content"] for m in model.requests[0]["messages"][1:3]] == [
        "Sirius specialises in unity.", "Noted: Sirius is the unity world."]
    assert [item["text"] for item in restarted.transcript()["items"]] == [
        "Sirius specialises in unity.", "Noted: Sirius is the unity world.",
        "What did I tell you about Sirius?", "Bureaucratic centres on Sirius."]


def test_text_and_reasoning_arrive_piece_by_piece_before_the_reply_is_complete(tmp_path):
    seen_mid_stream = []

    def reply(messages):
        return {"stream_reasoning": ["Check ", "the ledger."], "stream": ["Mine", "rals: ", "420."]}

    session, events, _ = build(tmp_path, Model(reply))
    original = events.emit

    def spy(session_id, type, payload=None, **kw):
        if type == "item.delta":
            seen_mid_stream.append((payload["item_type"], payload["delta"], session.store.rows()[-1]["role"]))
        return original(session_id, type, payload, **kw)

    events.emit = spy
    session.run_turn("Minerals?")
    # Every delta was emitted while the last stored message was still the player's question.
    assert seen_mid_stream == [("reasoning", "Check ", "user"), ("reasoning", "the ledger.", "user"),
                               ("agent_message", "Mine", "user"), ("agent_message", "rals: ", "user"),
                               ("agent_message", "420.", "user")]
    assert types(events) == [
        "turn.started", "item.completed", "item.started", "item.delta", "item.delta", "item.completed",
        "item.started", "item.delta", "item.delta", "item.delta", "item.completed", "request.metrics", "turn.completed"]
    done = [e["item"] for e in events.after(0)["events"] if e["type"] == "item.completed"]
    assert [(i["item_type"], i["text"]) for i in done] == [
        ("user_message", "Minerals?"), ("reasoning", "Check the ledger."), ("agent_message", "Minerals: 420.")]
    assert [(i["item_type"], i["text"]) for i in session.transcript()["items"]] == [
        ("user_message", "Minerals?"), ("reasoning", "Check the ledger."), ("agent_message", "Minerals: 420.")]


def test_a_client_that_joins_mid_reply_gets_the_text_streamed_so_far(tmp_path):
    session, events, _ = build(tmp_path, Model())
    snapshots = []

    def reply(messages):
        return {"stream": ["Half a ", "sentence"]}

    original = events.emit

    def spy(session_id, type, payload=None, **kw):
        event = original(session_id, type, payload, **kw)
        if type == "item.delta":
            snapshots.append(session.transcript()["live"])
        return event

    events.emit = spy
    session._model().completion_fn.replies.append(reply)
    session.run_turn("Go on.")
    assert [item["text"] for item in snapshots[0]["items"]] == ["Half a "]
    assert snapshots[0]["turn_id"] and snapshots[0]["cursor"] > 0
    assert session.transcript()["live"]["items"] == [] and session.transcript()["live"]["turn_id"] is None


def test_long_observation_preserves_complete_orders_in_chat_only(tmp_path):
    name = "inspect_domain_fleet_orders"
    order = {"kind": "fleet_order", "identity": "0",
             "details": {"fleet_id": 0, "orders": [{"references": {"system": 123}}]}}
    payload = {"game_date": "2234.08.02", "rows": [
        {"kind": "fleet_order", "details": {"fleet_id": 5, "orders": [], "info": "x" * 20100}}, order]}
    model = Model({"tool_calls": [call(name)]}, {"content": "Done"})
    session, events, _ = build(tmp_path, model, [Tool(name, "", {"type": "object"}, lambda args, c: payload)])
    session.run_turn("Show orders")
    item, = [i for i in session.transcript()["items"] if i["item_type"] == "tool_call"]
    assert item["observation_preview"] == {"game_date": "2234.08.02", "rows": [order]}
    assert len(item["result"]) == 20000
    assert json.loads(model.requests[1]["messages"][-1]["content"]) == payload


def test_a_failing_tool_is_an_answer_the_model_reads_and_works_around(tmp_path):
    def broken(arguments, call):
        raise RuntimeError("the game is not connected")

    model = Model({"tool_calls": [call("move_fleet", fleet=3)]}, {"tool_calls": [call("no_such_tool")]},
                  {"content": "The game is offline, so the fleet stays put for now."})
    session, events, _ = build(tmp_path, model, [Tool("move_fleet", "Move.", {"type": "object"}, broken)])
    turn = session.run_turn("All fleets to Sol!")
    assert turn.state == "completed" and turn.tool_calls == 2
    assert json.loads(model.requests[1]["messages"][-1]["content"]) == {
        "error": "RuntimeError: the game is not connected"}
    assert "No tool is named 'no_such_tool'" in model.requests[2]["messages"][-1]["content"]
    tool_items = [i for i in session.transcript()["items"] if i["item_type"] == "tool_call"]
    assert [(i["name"], i["ok"]) for i in tool_items] == [("move_fleet", False), ("no_such_tool", False)]


def test_a_dropped_connection_is_retried_and_a_dead_model_fails_the_turn_not_the_session(tmp_path):
    model = Model(LLMConnectionError("reset"), {"content": "Back."},
                  LLMConnectionError("down"), LLMConnectionError("down"), LLMConnectionError("down"),
                  {"content": "Recovered."})
    session, events, _ = build(tmp_path, model)
    assert session.run_turn("One").text == "Back."
    assert "turn.retrying" in types(events)

    failed = session.run_turn("Two")
    assert (failed.state, failed.error) == ("failed", "LLMConnectionError: down")
    assert events.history("s1")[-1]["error"] == "LLMConnectionError: down"

    assert session.run_turn("Three").text == "Recovered."
    assert [m["content"] for m in model.requests[-1]["messages"][1:]] == ["One", "Back.", "Two", "Three"]


def test_an_interrupt_stops_the_turn_and_leaves_a_history_the_model_can_still_read(tmp_path):
    stop = threading.Event()

    def slow(arguments, call):
        stop.set()
        return "surveyed"

    model = Model({"tool_calls": [call("survey", system=1), call("survey", system=22)]}, {"content": "Resumed."})
    session, _, store = build(tmp_path, model, [Tool("survey", "Survey.", {"type": "object"}, slow)])
    turn = session.run_turn("Survey everything.", interrupted=stop.is_set)
    assert turn.state == "interrupted" and len(model.requests) == 1
    results = [row["content"] for row in store.rows() if row["role"] == "tool"]
    assert results == ["surveyed", "The player interrupted this turn before the tool ran."]

    session.run_turn("Continue.")
    assert [m["role"] for m in model.requests[1]["messages"]] == ["system", "user", "assistant", "tool", "tool", "user"]


def test_an_interrupt_while_the_model_is_writing_stops_it_there_and_keeps_what_it_wrote(tmp_path):
    written, requests = [], []

    def model(endpoint, messages, *, request_options=None, tools=None,
              visible_delta_callback=None, reasoning_delta_callback=None):
        requests.append([m["role"] for m in messages])
        if len(requests) == 1:
            for piece in ("The fleet ", "is at Sol ", "and will ", "never get here."):
                visible_delta_callback(piece)
                written.append(piece)
        return {"role": "assistant", "content": "Go on."}

    session, events, store = build(tmp_path, model)
    turn = session.run_turn("Where is the fleet?", interrupted=lambda: len(written) >= 2)
    assert turn.state == "interrupted" and written == ["The fleet ", "is at Sol "]
    kept = [row for row in store.rows() if row["role"] == "assistant"]
    assert [row["content"] for row in kept] == ["The fleet is at Sol "] and kept[0]["metadata"]["partial"] is True
    assert [e["type"] for e in events.history("s1", ("turn.interrupted", "turn.failed"))] == ["turn.interrupted"]

    session.run_turn("Continue.")
    assert requests[1] == ["system", "user", "assistant", "user"]


def test_at_ninety_percent_the_history_becomes_the_players_words_plus_a_summary_and_nothing_is_deleted(tmp_path):
    compactions = []

    def answer(messages):
        if messages[-1]["content"].startswith("CONTEXT CHECKPOINT"):
            compactions.append([dict(m) for m in messages])
            return {"stream": ["SUMMARY: the player wants research on Kandauri."],
                    "stream_reasoning": ["Private checkpoint"]}
        return {"content": "Understood. " + "x" * 600}

    model = Model(*[answer] * 200)
    model.usage = False  # no provider count: the size is estimated locally
    session, events, store = build(tmp_path, model, window=4096)
    for index in range(14):
        session.run_turn(f"Instruction {index}: " + "y" * 300)

    assert compactions, "the window filled up"
    requests = events.history("s1", ("context.summary_request",))
    assert len(requests) == len(compactions) and all(e["streaming"] for e in requests)
    assert requests[0]["change"] == "append"
    assert requests[0]["common_messages"] == requests[0]["previous_messages"]
    assert not any("SUMMARY:" in e.get("delta", "") or "Private checkpoint" in e.get("delta", "")
                   for e in events.history("s1", ("item.delta",)))
    first = next(i for i, r in enumerate(model.requests) if r["messages"][-1]["content"].startswith("CONTEXT CHECKPOINT"))
    before, compaction = model.requests[first - 1]["messages"], compactions[0]
    # Until then every message was sent verbatim, and the compaction request is that same
    # history plus one trailing instruction, so it reuses the cached prefix.
    assert compaction[:len(before)] == before and len(before) >= 9
    after = model.requests[first + 1]["messages"]
    kept = [m["content"].split(":")[0] for m in after[1:] if m["role"] == "user" and m["content"].startswith("Instruction")]
    assert kept == [f"Instruction {i}" for i in range(len(kept))], "the player's own words stay, in order"
    assert not any(m["role"] == "assistant" and m["content"].startswith("Understood") for m in after[:-1])
    summary = next(m for m in after if "SUMMARY: the player wants research on Kandauri." in m["content"])
    assert summary["role"] == "user" and after.index(summary) == len(kept)
    assert "context.compacted" in [e["type"] for e in events.history("s1", ("context.compacted",))]
    stored = [row["content"].split(":")[0] for row in store.rows() if row["role"] == "user"]
    assert stored == [f"Instruction {i}" for i in range(14)]


def runtime_for(tmp_path, models, tools=()):
    events = EventLog(tmp_path / "events.sqlite3")
    sessions = {}

    def session(session_id):
        if session_id not in sessions:
            sessions[session_id] = AgentSession(
                session_id, events=events, system_prompt=f"You are the {session_id} minister.",
                store=ConversationStore(tmp_path / "conversations.sqlite3", conversation_id=session_id),
                tools=list(tools), model=ModelBinding(endpoint(), {}, models[session_id]))
        return sessions[session_id]

    return AgentRuntime(events, session), events, session


def test_close_interrupts_active_turn_and_preserves_unstarted_inputs(tmp_path):
    started = threading.Event()
    finished = threading.Event()
    events = EventLog(tmp_path / "events.sqlite3")

    class Session:
        def run_turn(self, text, *, interrupted, **kwargs):
            assert text == "first"
            started.set()
            while not interrupted():
                time.sleep(0.005)
            finished.set()

    runtime = AgentRuntime(events, lambda _: Session())
    runtime.submit("economy", "first")
    assert started.wait(5)
    runtime.submit("economy", "second")
    runtime.close()
    assert finished.is_set()
    restored, _, session = runtime_for(tmp_path, {"economy": Model({"content": "OK"})})
    assert restored.resume() == 1
    assert restored.idle()
    assert session("economy").transcript()["items"][0]["text"] == "second"


def test_two_sessions_work_at_the_same_time_and_inputs_to_a_busy_session_run_in_order(tmp_path):
    economy_started, release = threading.Event(), threading.Event()

    def slow(messages):
        economy_started.set()
        assert release.wait(10)
        return {"content": "Economy review done."}

    models = {"economy": Model(slow, {"content": "Second economy answer."}),
              "military": Model({"content": "Fleets are home."})}
    runtime, events, session = runtime_for(tmp_path, models)

    runtime.submit("economy", "Run the yearly review.", kind="wake")
    assert economy_started.wait(10)
    runtime.submit("economy", "Also, how are minerals?")
    runtime.submit("military", "Where are the fleets?")

    deadline = time.monotonic() + 10
    while [i["text"] for i in session("military").transcript()["items"]][-1:] != ["Fleets are home."]:
        assert time.monotonic() < deadline, "the military session answered while economy was still working"
        time.sleep(0.01)
    state = runtime.state("economy")
    assert state["running"] and [q["text"] for q in state["queued"]] == ["Also, how are minerals?"]

    release.set()
    assert runtime.idle(10)
    assert [(i["item_type"], i.get("kind"), i["text"]) for i in session("economy").transcript()["items"]] == [
        ("user_message", "wake", "Run the yearly review."), ("agent_message", None, "Economy review done."),
        ("user_message", "user", "Also, how are minerals?"), ("agent_message", None, "Second economy answer.")]
    assert runtime.state("economy") == {"running": None, "queued": []}


def test_inputs_accepted_before_a_crash_run_after_the_restart_and_interrupt_reaches_the_running_turn(tmp_path):
    runtime, events, _ = runtime_for(tmp_path, {})
    # Accepted, written to disk, never started: the process "dies" before a worker picks it up.
    runtime._enqueue = lambda entry: None
    runtime.submit("economy", "Build a research lab on Earth.")

    in_tool = threading.Event()

    def wait_for_interrupt(arguments, call):
        in_tool.set()
        while not call.interrupted():
            time.sleep(0.005)
        return "stopped early"

    models = {"economy": Model({"tool_calls": [call("build")]}, {"content": "unreachable"})}
    restarted, events, session = runtime_for(
        tmp_path, models, [Tool("build", "Build.", {"type": "object"}, wait_for_interrupt)])
    assert restarted.resume() == 1
    assert in_tool.wait(10)
    assert restarted.interrupt("economy")
    assert restarted.idle(10)
    assert events.history("economy")[-1]["type"] == "turn.interrupted"
    assert session("economy").transcript()["items"][0]["text"] == "Build a research lab on Earth."
    assert restarted.state("economy") == {"running": None, "queued": []} and not restarted.interrupt("economy")


def test_send_now_runs_a_waiting_input_next_and_stops_the_running_turn(tmp_path):
    in_tool = threading.Event()

    def patrol(arguments, call):
        in_tool.set()
        while not call.interrupted():
            time.sleep(0.005)
        return "stopped early"

    models = {"military": Model({"tool_calls": [call("patrol")]},
                                {"content": "Moving the First Fleet."}, {"content": "Noted."})}
    runtime, events, session = runtime_for(tmp_path, models, [Tool("patrol", "Patrol.", {"type": "object"}, patrol)])
    runtime.submit("military", "Patrol the border.", kind="wake")
    assert in_tool.wait(10)
    runtime.submit("military", "A note for later.")
    urgent = runtime.submit("military", "Move the First Fleet to Alpha Centauri.")

    assert runtime.send_now("military", urgent["input_id"])
    assert runtime.idle(10)
    asked = [i["text"] for i in session("military").transcript()["items"] if i["item_type"] == "user_message"]
    assert asked == ["Patrol the border.", "Move the First Fleet to Alpha Centauri.", "A note for later."]
    ends = [e["type"] for e in events.history("military", ("turn.interrupted", "turn.completed"))]
    assert ends == ["turn.interrupted", "turn.completed", "turn.completed"]
    assert events.history("military", ("turn.started",))[1]["input_id"] == urgent["input_id"]
    assert not runtime.send_now("military", urgent["input_id"])
