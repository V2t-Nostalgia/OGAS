"""One durable conversation and the loop that runs a turn of it."""

from __future__ import annotations
from iag.core.tool_timing import measure

import inspect
import hashlib
import json
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from iag.agent.events import EventLog, TURN_END
from iag.agent.tools import Tool, ToolCall, run_tool
from iag.core.context_window import build_context_messages
from iag.core.conversation_store import ConversationStore
from iag.infrastructure.llm.model_client import LLMPartialResponseError, chat_completion_message
from iag.infrastructure.llm.model_pool import ModelEndpoint
from iag.infrastructure.llm.providers import LLMConnectionError, LLMHTTPError, LLMTimeoutError

RETRY_DELAYS = (2.0, 8.0)
RESULT_PREVIEW = 20_000


@dataclass(frozen=True)
class ModelBinding:
    """The model a turn talks to. ``completion_fn`` has the model client's signature."""

    endpoint: ModelEndpoint
    request_options: dict[str, Any] = field(default_factory=dict)
    completion_fn: Callable[..., dict[str, Any]] = chat_completion_message


def _session_binding(binding, session_id):
    endpoint = binding.endpoint
    from iag.infrastructure.llm.model_client import uses_local_prompt_cache
    if not uses_local_prompt_cache(endpoint):
        return binding
    overrides = dict(binding.request_options.get("request_body_overrides") or {})
    overrides.setdefault("prompt_cache_key", "ogas-" + hashlib.sha256(session_id.encode()).hexdigest()[:32])
    return replace(binding, request_options={**binding.request_options, "request_body_overrides": overrides})


@dataclass
class TurnResult:
    turn_id: str
    state: str  # completed | failed | interrupted
    text: str = ""
    rounds: int = 0
    tool_calls: int = 0
    usage: dict[str, int] = field(default_factory=dict)
    error: str | None = None


def _accepts(function: Callable[..., Any], name: str) -> bool:
    try:
        parameters = inspect.signature(function).parameters.values()
    except (TypeError, ValueError):
        return False
    return any(p.name == name or p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters)


def _retryable(error: Exception) -> bool:
    if isinstance(error, (LLMConnectionError, LLMTimeoutError)):
        return True
    return isinstance(error, LLMHTTPError) and (error.status_code == 429 or error.status_code >= 500)


def _tool_calls(message: dict[str, Any]) -> list[dict[str, Any]]:
    calls = []
    for raw in message.get("tool_calls") or []:
        function = raw.get("function") or {}
        arguments = function.get("arguments")
        calls.append({"id": str(raw.get("id") or f"call_{uuid.uuid4().hex[:20]}"), "type": "function",
                      "function": {"name": str(function.get("name") or ""),
                                   "arguments": arguments if isinstance(arguments, str) else "{}"}})
    return calls


def _add_usage(total: dict[str, int], message: dict[str, Any]) -> None:
    usage = message.get("usage")
    if not isinstance(usage, dict):
        return
    for target, names in (("input_tokens", ("prompt_tokens", "input_tokens")),
                          ("output_tokens", ("completion_tokens", "output_tokens")),
                          ("cached_input_tokens", ("cached_input_tokens",))):
        value = next((usage[name] for name in names if type(usage.get(name)) is int), None)
        if value is not None:
            total[target] = total.get(target, 0) + value


def _observation_preview(name: str, result: str) -> dict:
    """Keep complete observation records when the raw chat preview cuts through JSON."""
    if len(result) <= RESULT_PREVIEW or not (name.startswith("inspect_domain_") or name == "observe_empire"):
        return {}
    try:
        data = json.loads(result)
    except ValueError:
        return {}
    if not isinstance(data, dict):
        return {}
    preview = {k: data[k] for k in ("key", "game_date", "country_id", "owner_country_id") if k in data}
    remaining = RESULT_PREVIEW // 2
    # Keep priority records ahead of long contact lists. Never split a record.
    for key in ("colonies", "occupied_colonies", "rows", "shipyards", "envoys", "spy_networks", "federations", "resolutions", "contacts"):
        if not isinstance(data.get(key), list):
            continue
        for row in data[key]:
            if not isinstance(row, dict):
                continue
            if key == "colonies":
                if not row.get("occupied"):
                    continue
                row = {k: row.get(k) for k in ("colony_id", "planet_id", "owner_id", "controller_id", "occupied")}
            if key == "rows":
                details = row.get("details")
                if not isinstance(details, dict):
                    continue
                kind = row.get("kind")
                if kind == "system":
                    bodies = [b for b in details.get("bodies", ()) if b.get("terraforming")]
                    if not bodies:
                        continue
                    details = {"bodies": bodies}
                elif kind == "fleet_order":
                    if not (details.get("orders") or details.get("disabled_ships")):
                        continue
                    details = {k: details[k] for k in ("fleet_id", "orders", "disabled_ships") if k in details}
                elif kind not in ("shipyard_departure", "shipyard_build_queue", "special_project",
                                  "first_contact", "situation", "set_situation_approach"):
                    continue
                row = {**row, "details": {k: v for k, v in details.items() if k != "provenance"}}
            elif key == "contacts":
                row = {k: row[k] for k in ("country_id", "name", "closed_to_us", "closed_to_them") if k in row}
            size = len(json.dumps(row, ensure_ascii=False))
            if size <= remaining:
                preview.setdefault(key, []).append(row)
                remaining -= size
    return {"observation_preview": preview} if any(isinstance(x, list) for x in preview.values()) else {}


def _bounded(result: str, limit: int) -> str:
    if len(result) <= limit:
        return result
    half = limit // 2
    return f"{result[:half]}\n[... {len(result) - 2 * half} characters omitted ...]\n{result[-half:]}"


class Interrupted(Exception):
    """The player stopped the turn while the model was still writing."""


class _Stream:
    """Turns the model's text and reasoning deltas into item events."""

    def __init__(self, emit: Callable[..., Any], interrupted: Callable[[], bool]) -> None:
        self.emit = emit
        self.interrupted = interrupted
        self.open: dict[str, tuple[str, list[str]]] = {}
        self.closed: set[str] = set()
        self.started = False

    def _delta(self, item_type: str, other: str, delta: str) -> None:
        if self.interrupted():
            raise Interrupted  # leaves the provider's stream, which closes the connection
        if not delta:
            return
        if other in self.open:
            self.close(other)
        if item_type not in self.open:
            self.open[item_type] = (f"{item_type[0]}-{uuid.uuid4().hex[:12]}", [])
            self.emit("item.started", {"item_id": self.open[item_type][0], "item_type": item_type})
        item_id, parts = self.open[item_type]
        parts.append(delta)
        self.started = True
        self.emit("item.delta", {"item_id": item_id, "item_type": item_type, "delta": delta})

    def text(self, delta: str) -> None:
        self._delta("agent_message", "reasoning", delta)

    def reasoning(self, delta: str) -> None:
        self._delta("reasoning", "agent_message", delta)

    def streamed(self, item_type: str) -> str:
        return "".join(self.open[item_type][1]) if item_type in self.open else ""

    def close(self, item_type: str, message_id: int | None = None, text: str | None = None) -> None:
        item_id, parts = self.open.pop(item_type)
        self.closed.add(item_type)
        item = {"item_id": item_id, "item_type": item_type, "text": "".join(parts) if text is None else text}
        if message_id is not None:
            item["message_id"] = message_id
        self.emit("item.completed", {"item": item})

    def finish(self, message_id: int | None, content: str, reasoning: str) -> None:
        for item_type, final in (("reasoning", reasoning), ("agent_message", content)):
            if item_type not in self.open and final and item_type not in self.closed:
                self._delta(item_type, "", final)  # the provider sent it whole
            if item_type in self.open:
                self.close(item_type, message_id, final or None)


class AgentSession:
    """A persistent conversation with one agent.

    ``system_prompt``, ``tools`` and ``model`` are read at every model request, so a changed
    prompt, tool set or model takes effect on the next request. ``turn_context`` may return
    text placed in front of a turn's input (current state the agent should see); the stored
    history stays append-only.
    """

    def __init__(
        self,
        session_id: str,
        *,
        store: ConversationStore,
        events: EventLog,
        system_prompt: Callable[[], str] | str,
        tools: Callable[[], Sequence[Tool]] | Sequence[Tool],
        model: Callable[[], ModelBinding] | ModelBinding,
        config: dict[str, Any] | None = None,
        turn_context: Callable[[], str] | None = None,
        yield_review: Callable[[], bool] | None = None,
        max_result_chars: int = 60_000,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.session_id = session_id
        self.store = store
        self.events = events
        self.config = config or {}
        self.max_result_chars = max_result_chars
        self._system_prompt = system_prompt if callable(system_prompt) else (lambda: system_prompt)
        self._tools = tools if callable(tools) else (lambda: tools)
        self._model = model if callable(model) else (lambda: model)
        self._turn_context = turn_context
        self._yield_review = yield_review
        self._sleep = sleep

    def run_turn(self, text: str, *, kind: str = "user", metadata: dict[str, Any] | None = None,
                 interrupted: Callable[[], bool] = lambda: False) -> TurnResult:
        """Append one input and let the agent work until it stops calling tools."""
        turn = TurnResult(uuid.uuid4().hex[:16], "completed")

        def emit(type: str, payload: dict[str, Any] | None = None) -> None:
            self.events.emit(self.session_id, type, payload, turn_id=turn.turn_id)

        emit("turn.started", {"kind": kind, "input_id": (metadata or {}).get("input_id")})
        try:
            context = self._turn_context() if self._turn_context else ""
            message_id = self.store.append(
                "user", f"{context}\n\n{text}" if context else text,
                kind="user_message" if kind == "user" else "wake",
                metadata={**(metadata or {}), "turn_id": turn.turn_id, "input_kind": kind, "display_text": text})
            emit("item.completed", {"item": {"item_id": f"m{message_id}", "item_type": "user_message",
                                             "message_id": message_id, "kind": kind, "text": text}})
            self._work(turn, emit, interrupted, kind=kind)
        except Exception as error:  # the turn ends with what went wrong; the session stays usable
            turn.state, turn.error = "failed", f"{type(error).__name__}: {error}"
        outcome = {"rounds": turn.rounds, "tool_calls": turn.tool_calls, "usage": turn.usage}
        if turn.error:
            outcome["error"] = turn.error
        emit(f"turn.{turn.state}", outcome)
        return turn

    def _work(self, turn: TurnResult, emit, interrupted, *, kind) -> None:
        while True:  # the agent works until it has nothing more to call; the player can interrupt
            if interrupted():
                turn.state = "interrupted"
                return
            binding = _session_binding(self._model(), self.session_id)
            tools = {tool.name: tool for tool in self._tools()}
            schemas = [tool.schema() for tool in tools.values()]

            def metrics(message, messages):
                def digest(row):
                    return hashlib.sha256(json.dumps(row, ensure_ascii=False, default=str).encode()).hexdigest()[:24]
                before = self.store.get_state("request_prefix", [])
                after = [digest(schemas), *map(digest, messages)]
                common = next((i for i, (a, b) in enumerate(zip(before, after)) if a != b), min(len(before), len(after)))
                self.store.set_state("request_prefix", after)
                usage = message.get("usage") or {}
                cached = usage.get("cached_input_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens"))
                return {
                    "prompt_tokens": usage.get("prompt_tokens", usage.get("input_tokens")),
                    "cached_input_tokens": cached,
                    "cache_status": ("unreported" if cached is None else "hit" if cached else
                                     "initial" if not before else "zero_on_append" if common == len(before)
                                     else "prefix_changed"),
                    "schema_hash": after[0], "previous_messages": max(0, len(before)-1),
                    "common_messages": max(0, common-1), "messages": len(messages),
                    "change": "initial" if not before else "tools" if not common else
                              "append" if common == len(before) else "history" if common > 1 else "system",
                    "injected": [{"id": m.get("tool_call_id"), "chars": len(str(m.get("content")))}
                                 for m in messages[max(0, common-1):] if m["role"] == "tool"],
                }

            def summarize(endpoint, history, **options):
                # Keep the ordinary request shape. Summary deltas are internal.
                streaming = _accepts(binding.completion_fn, "visible_delta_callback")
                if streaming:
                    options["visible_delta_callback"] = lambda piece: None
                if _accepts(binding.completion_fn, "reasoning_delta_callback"):
                    options["reasoning_delta_callback"] = lambda piece: None
                started = time.monotonic()
                result = binding.completion_fn(endpoint, history, **options)
                _add_usage(turn.usage, result)
                emit("context.summary_request", {
                    **metrics(result, history), "streaming": streaming,
                    "elapsed_ms": round((time.monotonic() - started) * 1000)})
                return result

            messages, stats = build_context_messages(
                self.store, self.config, endpoint=binding.endpoint,
                request_options=binding.request_options, system_prompt=self._system_prompt(),
                tool_schemas=schemas, completion_fn=summarize)
            if stats["compacted_now"]:
                emit("context.compacted", {key: stats[key] for key in (
                    "summary_through_message_id", "summary_estimated_tokens",
                    "estimated_input_tokens_before", "estimated_input_tokens_after")})
            message = self._ask(binding, messages, schemas, turn, emit, interrupted)
            if message is not None:
                emit("request.metrics", {
                    "round": turn.rounds + 1, **metrics(message, messages),
                    **{k: stats.get(k) for k in ("compacted_now", "omitted_segments", "omitted_messages",
                        "summary_through_message_id", "estimated_input_tokens_before", "estimated_input_tokens_after")}})
            turn.rounds += 1
            if message is None:
                turn.state = "interrupted"
                return
            if message["tool_calls"]:
                self._run_tools(tools, message["tool_calls"], turn, emit, interrupted)
            else:
                turn.text = message["content"]
            # A review can come due while the minister is writing the final report.
            if kind == "wake" and self._yield_review and not interrupted() and self._yield_review():
                emit("review.handoff", {"after_round": turn.rounds})
                return
            if not message["tool_calls"]:
                return

    def _ask(self, binding: ModelBinding, messages, schemas, turn: TurnResult, emit,
             interrupted) -> dict[str, Any] | None:
        """One model request: stream it, retry a failed connection, store the reply.
        Returns None when the player interrupted it; what was written so far is kept."""
        stream = _Stream(emit, interrupted)
        arguments: dict[str, Any] = {"request_options": binding.request_options, "tools": schemas or None}
        if _accepts(binding.completion_fn, "visible_delta_callback"):
            arguments["visible_delta_callback"] = stream.text
        if _accepts(binding.completion_fn, "reasoning_delta_callback"):
            arguments["reasoning_delta_callback"] = stream.reasoning
        attempt = 0
        while True:
            try:
                message = dict(binding.completion_fn(binding.endpoint, messages, **arguments))
                break
            except Exception as error:
                partial = stream.streamed("agent_message")
                if interrupted():
                    kept = self.store.append("assistant", partial, kind="assistant_message", metadata={
                        "turn_id": turn.turn_id, "partial": True}) if partial else None
                    stream.finish(kept, partial, "")
                    return None
                if not stream.started and attempt < len(RETRY_DELAYS) and _retryable(error) \
                        and not isinstance(error, LLMPartialResponseError):
                    emit("turn.retrying", {"error": f"{type(error).__name__}: {error}",
                                           "delay_seconds": RETRY_DELAYS[attempt]})
                    self._sleep(RETRY_DELAYS[attempt])
                    attempt += 1
                    continue
                kept = self.store.append("assistant", partial, kind="assistant_message", metadata={
                    "turn_id": turn.turn_id, "partial": True}) if partial else None
                stream.finish(kept, partial, "")
                raise
        _add_usage(turn.usage, message)
        content = str(message.get("content") or "")
        reasoning = str(message.get("reasoning_content") or "")
        calls = _tool_calls(message)
        metadata: dict[str, Any] = {"turn_id": turn.turn_id}
        if isinstance(message.get("usage"), dict):
            metadata["usage"] = message["usage"]
        if isinstance(message.get("anthropic_content"), list):
            metadata["anthropic_content"] = message["anthropic_content"]
        message_id = self.store.append(
            "assistant", content, reasoning_content=reasoning or None, tool_calls=calls or None,
            kind="tool_call" if calls else "assistant_message", metadata=metadata)
        stream.finish(message_id, content, reasoning)
        return {"content": content, "tool_calls": calls, "usage": message.get("usage")}

    def _run_tools(self, tools, calls, turn: TurnResult, emit, interrupted) -> None:
        for call in calls:
            name, arguments = call["function"]["name"], call["function"]["arguments"]
            emit("item.started", {"item_id": call["id"], "item_type": "tool_call",
                                  "name": name, "arguments": arguments})
            began = time.monotonic()
            if interrupted():  # every call still gets a result, so the history stays replayable
                result, ok = "The player interrupted this turn before the tool ran.", False
            else:
                with measure(call["id"], name) as timing:
                    result, ok = run_tool(tools, ToolCall(self.session_id, turn.turn_id, call["id"], name,
                                                          interrupted), arguments)
                emit("tool.timing", timing)
            preview = _observation_preview(name, result) if ok else {}
            result = _bounded(result, self.max_result_chars)
            seconds = round(time.monotonic() - began, 3)
            message_id = self.store.append(
                "tool", result, tool_call_id=call["id"], tool_name=name, kind="tool_result",
                metadata={"turn_id": turn.turn_id, "success": ok, "seconds": seconds, **preview})
            turn.tool_calls += 1
            emit("item.completed", {"item": {
                "item_id": call["id"], "item_type": "tool_call", "message_id": message_id, "name": name,
                "arguments": arguments, "ok": ok, "seconds": seconds,
                "result": result[:RESULT_PREVIEW], "result_chars": len(result), **preview}})

    def transcript(self, *, limit: int = 600) -> dict[str, Any]:
        """The stored conversation as timeline items, plus whatever is streaming right now."""
        rows = self.store.rows()[-limit:]
        results = {row["tool_call_id"]: row for row in rows if row["role"] == "tool"}
        items: list[dict[str, Any]] = []
        for row in rows:
            base = {"message_id": row["id"], "at": row["created_at"], "turn_id": row["metadata"].get("turn_id")}
            base.update({k: row["metadata"][k] for k in ("timeline", "checkpoint_id", "game_date") if k in row["metadata"]})
            if row["role"] == "user":
                items.append({**base, "item_id": f"m{row['id']}", "item_type": "user_message",
                              "kind": row["metadata"].get("input_kind", "user"),
                              "text": row["metadata"].get("display_text", row["content"])})
            elif row["role"] == "assistant":
                if row["reasoning_content"]:
                    items.append({**base, "item_id": f"r{row['id']}", "item_type": "reasoning",
                                  "text": row["reasoning_content"]})
                if row["content"]:
                    items.append({**base, "item_id": f"a{row['id']}", "item_type": "agent_message",
                                  "text": row["content"], "partial": bool(row["metadata"].get("partial"))})
                for call in row["tool_calls"]:
                    result = results.get(call["id"])
                    item = {**base, "item_id": call["id"], "item_type": "tool_call",
                            "name": call["function"]["name"], "arguments": call["function"]["arguments"]}
                    if result is not None:
                        item.update(ok=bool(result["metadata"].get("success")),
                                    seconds=result["metadata"].get("seconds"),
                                    result=result["content"][:RESULT_PREVIEW], result_chars=len(result["content"]))
                        if "observation_preview" in result["metadata"]:
                            item["observation_preview"] = result["metadata"]["observation_preview"]
                    items.append(item)
        return {"session_id": self.session_id, "items": items,
                "turns": self.events.history(self.session_id, (*TURN_END, "review.handoff")), "live": self.events.live(self.session_id)}
