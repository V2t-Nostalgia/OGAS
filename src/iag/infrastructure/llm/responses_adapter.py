"""Translate the shared transcript to stateless Responses function-call items."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from iag.infrastructure.llm.model_pool import ModelEndpoint


def responses_message_body(
    endpoint: ModelEndpoint,
    messages: list[dict[str, Any]],
    *,
    options: dict[str, Any],
    overrides: dict[str, Any],
    tools: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    for message in messages:
        role = message.get("role")
        # Replay opaque reasoning/function items exactly, without duplicating calls.
        if role == "assistant" and isinstance(message.get("responses_output"), list):
            items.extend(deepcopy(message["responses_output"]))
            continue
        if role == "tool":
            call_id = str(message.get("tool_call_id") or "")
            if not call_id:
                raise ValueError("Responses tool output requires a call ID.")
            items.append(
                {
                    "type": "function_call_output",
                    "call_id": call_id,
                    "output": str(message.get("content") or ""),
                }
            )
            continue
        if role not in {"system", "developer", "user", "assistant"}:
            raise ValueError(f"Unsupported Responses transcript role: {role!r}")
        if message.get("content") or role != "assistant":
            items.append(
                {"role": role, "content": deepcopy(message.get("content") or "")}
            )
        for call in message.get("tool_calls", ()):
            function = call.get("function", {})
            if not call.get("id") or not function.get("name"):
                raise ValueError("Responses function call requires a name and call ID.")
            items.append(
                {
                    "type": "function_call",
                    "call_id": call["id"],
                    "name": function["name"],
                    "arguments": function.get("arguments", "{}"),
                }
            )
    body: dict[str, Any] = {
        "model": endpoint.model,
        "input": items,
        "store": False,
        "include": ["reasoning.encrypted_content"],
        "max_output_tokens": endpoint.max_output_tokens,
        **deepcopy(overrides),
    }
    if options.get("reasoning_effort"):
        body["reasoning"] = {
            **body.get("reasoning", {}),
            "effort": options["reasoning_effort"],
        }
    if options.get("temperature") is not None and "temperature" not in body:
        body["temperature"] = float(options["temperature"])
    if tools:
        flattened = []
        for tool in tools:
            if tool.get("type") != "function" or not isinstance(
                tool.get("function"), dict
            ):
                raise ValueError("Only registered function tools are supported.")
            function = deepcopy(tool["function"])
            function.setdefault("strict", False)
            flattened.append({"type": "function", **function})
        body["tools"] = flattened
        body["tool_choice"] = "auto"
    return body


def responses_message_to_assistant(raw: dict[str, Any]) -> dict[str, Any]:
    if raw.get("status") in {"failed", "incomplete", "cancelled"}:
        raise RuntimeError(f"Responses request did not complete: {raw.get('status')}")
    output = raw.get("output", [])
    if not isinstance(output, list):
        raise TypeError("Responses output must be a list.")
    text: list[str] = []
    calls = []
    for item in output:
        if not isinstance(item, dict):
            raise TypeError("Malformed Responses output item.")
        if item.get("type") == "function_call":
            if (
                not item.get("call_id")
                or not item.get("name")
                or not isinstance(item.get("arguments"), str)
            ):
                raise RuntimeError("Responses returned an incomplete function call.")
            calls.append(
                {
                    "id": item["call_id"],
                    "type": "function",
                    "function": {"name": item["name"], "arguments": item["arguments"]},
                }
            )
        for content in item.get("content", ()):
            if content.get("type") == "output_text":
                text.append(str(content.get("text", "")))
    return {
        "role": "assistant",
        "content": "".join(text) or str(raw.get("output_text") or ""),
        "tool_calls": calls,
        "responses_output": deepcopy(output),
        "usage": deepcopy(raw.get("usage", {})),
    }
