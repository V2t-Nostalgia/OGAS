"""Model-only protocol qualification. No game, Native client or write tools."""
from __future__ import annotations

import argparse
import json
import time
import urllib.request
from pathlib import Path

from iag.harness.experiment_deployments import local_multi_instance_platform_config
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.infrastructure.llm.model_pool import ModelEndpoint


def qualify(base_url, *, instance_urls=None):
    profile = local_multi_instance_platform_config(base_url, instance_urls=instance_urls)
    configurations = [profile["roles"]["supreme_leader"], *profile["experts"]]
    inventories = {}
    records = []
    schema = {"type": "function", "function": {
        "name": "read_fixture", "description": "Read a synthetic fixture, not game state.",
        "parameters": {"type": "object", "properties": {"key": {"type": "string", "enum": ["fixture"]}},
                       "required": ["key"], "additionalProperties": False}}}
    for role in configurations:
        endpoint = ModelEndpoint.model_validate(dict(role["model"], priority=0, auth_mode="none",
                                                    enabled=True, display_name="Model protocol preflight"))
        endpoint_url = str(endpoint.base_url).rstrip("/")
        row = {"model": endpoint.model, "base_url": endpoint_url, "listed": False, "passed": False}
        records.append(row)
        started = time.monotonic()
        messages = [{"role": "system", "content": "Protocol test only. First call read_fixture with key fixture. "
                     "After the tool result, return only JSON with field marker copied exactly from the tool result."},
                    {"role": "user", "content": "Read the fixture and return its marker."}]
        try:
            if endpoint_url not in inventories:
                with urllib.request.urlopen(endpoint_url + "/models", timeout=20) as response:
                    inventories[endpoint_url] = json.load(response)
            row["listed"] = endpoint.model in {item["id"] for item in inventories[endpoint_url]["data"]}
            if not row["listed"]:
                raise ValueError("Alias missing from its configured endpoint")
            first = chat_completion_message(endpoint, messages, tools=[schema], request_options={
                "temperature": 0, "max_tokens": 512,
                "tool_choice": {"type": "function", "function": {"name": "read_fixture"}}})
            row["first_response"] = first
            calls = first.get("tool_calls") or []
            assert len(calls) == 1, "Expected one structured function call"
            call = calls[0]
            assert call["id"] and call["function"]["name"] == "read_fixture"
            assert json.loads(call["function"]["arguments"]) == {"key": "fixture"}
            marker = "ogas-preflight-" + endpoint.model
            messages.extend([dict(first, role="assistant"), {
                "role": "tool", "tool_call_id": call["id"], "name": "read_fixture",
                "content": json.dumps({"marker": marker})}])
            final = chat_completion_message(endpoint, messages, tools=[schema], request_options={
                "temperature": 0, "max_tokens": 512, "tool_choice": "none"})
            row["final_response"] = final
            assert not final.get("tool_calls"), "Unexpected second call"
            content = (final.get("content") or "").strip()
            if content.startswith("```"):
                content = content.split("\n", 1)[1].rsplit("```", 1)[0]
            assert json.loads(content)["marker"] == marker, "Tool result was not consumed"
            row["passed"] = True
        except Exception as error:  # noqa: BLE001 - preserve independent endpoint failures
            row["error"] = f"{type(error).__name__}: {error}"
        row["seconds"] = time.monotonic() - started
    return {"schema": "ogas.harness.model_preflight.v1", "base_url": base_url,
            "models_response": inventories.get(base_url), "endpoint_models": inventories,
            "instances": records, "game_actions": 0,
            "passed": all(r["passed"] for r in records),
            "configured_context_tokens": configurations[0]["model"]["model_context_window_tokens"], "context_capacity_benchmarked": False,
            "shared_checkpoint": configurations[0]["model"]["model_id"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="API base URL of the endpoint to qualify")
    parser.add_argument("--instance-urls", type=Path, help="JSON mapping of all four aliases to API base URLs")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Output already exists; preserve earlier evidence")
    result = qualify(args.base_url, instance_urls=(
        json.loads(args.instance_urls.read_text(encoding="utf-8")) if args.instance_urls else None))
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({"passed": result["passed"], "output": str(args.output),
                      "models": [{k:v for k,v in r.items() if k not in {"first_response", "final_response"}}
                                 for r in result["instances"]]}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
