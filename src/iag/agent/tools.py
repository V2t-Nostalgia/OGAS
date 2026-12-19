"""Tools a model can call. A failed tool is an answer the model reads, not an exception."""

from __future__ import annotations
from iag.core.tool_timing import timed

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class ToolCall:
    """What a handler may know about the call it serves."""

    session_id: str
    turn_id: str
    call_id: str
    name: str
    interrupted: Callable[[], bool]


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    handler: Callable[[dict[str, Any], ToolCall], Any]
    prepare_from_batch: bool = False

    def schema(self) -> dict[str, Any]:
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


@timed("serialize")
def render_result(value: Any) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)


def run_tool(tools: Mapping[str, Tool], call: ToolCall, arguments_json: str) -> tuple[str, bool]:
    """Run one call and return (result text, succeeded)."""
    tool = tools.get(call.name)
    if tool is None:
        return render_result({"error": f"No tool is named {call.name!r}.",
                              "available_tools": sorted(tools)}), False
    try:
        arguments = json.loads(arguments_json) if arguments_json.strip() else {}
    except json.JSONDecodeError as error:
        return render_result({"error": f"The arguments are not valid JSON: {error}."}), False
    if not isinstance(arguments, dict):
        return render_result({"error": "The arguments must be a JSON object."}), False
    try:
        return render_result(tool.handler(arguments, call)), True
    except Exception as error:  # the model reads the failure and decides what to do next
        return render_result({"error": f"{type(error).__name__}: {error}"}), False
