"""Model-trigger glue for a scheduler or HIMA harness."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Any


async def run_model_triggers(
    adapter,
    country_id: str | int,
    invoke_model: Callable[[dict[str, Any]], dict[str, Any] | Awaitable[dict[str, Any]]],
) -> dict[str, Any]:
    """Run pending diplomacy triggers through one model callback.

    The callback belongs to the scheduler or HIMA harness. This function only
    shapes the request, validates ``{"actions": [...]}``, and returns each frozen
    trigger's actions to the authoritative diplomacy service.
    """
    invocations = await adapter.model_invocations(country_id)
    results: dict[str, Any] = {}
    for invocation in invocations:
        if not invocation.get("system_prompt"):
            raise ValueError(
                f"country {country_id} has no effective policy for trigger {invocation['trigger_id']}"
            )
        output = invoke_model(invocation)
        if hasattr(output, "__await__"):
            output = await output
        if not isinstance(output, dict):
            raise TypeError("diplomacy model callback must return an object")
        actions = output.get("actions")
        if not isinstance(actions, list):
            raise TypeError("diplomacy model output requires an actions list")
        results[invocation["trigger_id"]] = await adapter.finish_trigger(
            invocation["trigger_id"], country_id, actions
        )
    return {"completed": len(results), "results": results}


def invocation_messages(invocation: dict[str, Any]) -> list[dict[str, str]]:
    """Translate a diplomacy invocation into role-model chat messages."""
    policy = invocation.get("system_prompt")
    if not policy:
        raise ValueError("diplomacy invocation has no effective policy")
    context = json.dumps(
        {
            "trigger_id": invocation["trigger_id"],
            "kind": invocation["kind"],
            "context": invocation["context"],
            "output_contract": invocation["output_contract"],
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return [
        {"role": "system", "content": policy},
        {
            "role": "user",
            "content": (
                "Decide this diplomacy trigger. Return one JSON object with an "
                "actions array. Return {\"actions\":[]} for NO_ACTION.\n" + context
            ),
        },
    ]
