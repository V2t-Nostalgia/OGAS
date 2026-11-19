"""Audit actual unique tool exchanges and pinned rows; no inference or Native IO."""

import argparse
import json
import re
from collections import Counter

from military_runtime_ab import EVIDENCE, write
from military_runtime_inquiry import OUTPUT, SCENARIOS

from iag.harness.military_state import VARIABLES, infrastructure, military_tables


def phase(messages):
    text = json.dumps(messages, ensure_ascii=False)
    match = re.search(r"You are independent HIMA proposer ([\w-]+)", text)
    if match:
        return match.group(1)
    if "Coordinate the independent expert proposals" in text:
        # Label preserved historical requests only; never a runtime role or route.
        return "coordinator"
    if "You are the responsible department." in text:
        return "department_planner"
    return "department"


def objects(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from objects(child)
    elif isinstance(value, list):
        for child in value:
            yield from objects(child)
    elif isinstance(value, str):
        decoder, offset = json.JSONDecoder(), 0
        while offset < len(value):
            pos = min((p for p in (value.find("{", offset), value.find("[", offset)) if p >= 0), default=-1)
            if pos < 0:
                break
            try:
                child, end = decoder.raw_decode(value, pos)
            except ValueError:
                offset = pos + 1
                continue
            yield from objects(child)
            offset = end


def audit(name, tables):
    directory = OUTPUT / name
    starts = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(directory.glob("call-*-started.json"))}
    calls, responses, bindings, leak_count = {}, {}, set(), 0
    for stem, request in starts.items():
        stable = "\n".join(m.get("content", "") for m in request["messages"] if m["role"] == "system")
        assert all(v in stable for v in VARIABLES)
        assert "military_strategic_view.v1" not in stable
        assert "Evidence dictionary:\n" not in stable
        for item in objects(request["messages"]):
            leak_count += int(infrastructure(item))
            if isinstance(item.get("runtime_state"), dict):
                bindings.add(item["runtime_state"]["binding"])
        for message in request["messages"]:
            if message["role"] == "tool":
                responses[message["tool_call_id"]] = json.loads(message["content"])
        result = json.loads((directory / (stem.replace("started", "completed") + ".json")).read_text(encoding="utf-8"))
        for call in result["response"].get("tool_calls") or []:
            calls[call["id"]] = {
                "call_id": call["id"], "model_request": request["number"],
                "phase": phase(request["messages"]), "name": call["function"]["name"],
                "arguments": json.loads(call["function"]["arguments"]),
            }
    assert leak_count == 0 and len(bindings) == 1
    queries, checked_cells, mismatches = [], 0, []
    for call_id, call in calls.items():
        if not call["name"].endswith("query_runtime_state"):
            continue
        result = responses.get(call_id)
        assert result is not None, "Query result must be preserved in actual next request"
        call = {**call, "response": result}
        queries.append(call)
        for block in result.get("result", {}).get("results", []):
            columns = block.get("columns", [])
            for row, source in zip(block.get("rows", []), block.get("row_sources", [])):
                if not isinstance(source, str) or not source.startswith("S1/"):
                    continue
                dataset, index = source[3:].rsplit("/", 1)
                truth = tables[dataset][int(index)]
                for column, value in zip(columns, row):
                    if column not in truth:
                        continue
                    checked_cells += 1
                    if value != truth[column]:
                        mismatches.append({"call_id": call_id, "source": source, "column": column, "expected": truth[column], "actual": value})
    write(directory / "actual-runtime-exchanges.json", queries)
    outcome = json.loads((directory / "outcome.json").read_text(encoding="utf-8"))
    success = sum(bool(q["response"].get("success")) for q in queries)
    details = sum(bool(b.get("rows")) and len(b.get("columns", [])) > 2 for q in queries for b in q["response"].get("result", {}).get("results", []))
    return {
        "metrics": json.loads((directory / "metrics.json").read_text(encoding="utf-8")),
        "query_attempts": len(queries), "query_successes": success,
        "successful_nonempty_detail_blocks": details,
        "query_phases": dict(Counter(q["phase"] for q in queries)),
        "tools": dict(Counter(c["name"] for c in calls.values())),
        "variables": sorted({q["variable"] for call in queries for q in call["arguments"]["queries"]}),
        "bindings": sorted(bindings), "infrastructure_records_in_wire": leak_count,
        "cells_checked_against_pinned_state": checked_cells, "cell_mismatches": mismatches,
        "assessment_completed": not outcome["errors"] and bool(outcome["no_action_reason"] or outcome["plan"]),
        "actual_query_witnesses": [{k: q[k] for k in ("model_request", "phase", "call_id", "arguments")} for q in queries],
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("names", nargs="*", default=list(SCENARIOS))
    parser.add_argument("--output", default="query-audit.json")
    args = parser.parse_args()
    if (OUTPUT / args.output).exists():
        raise FileExistsError("Preserve prior audits; choose a new --output filename")
    fixture = json.loads((EVIDENCE / "fixture.json").read_text(encoding="utf-8"))
    tables, _ = military_tables(fixture["observation"]["domains"]["military"], "0")
    result = {name: audit(name, tables) for name in args.names}
    write(OUTPUT / args.output, result)
    print(json.dumps({name: {k: v for k, v in value.items() if k != "actual_query_witnesses"} for name, value in result.items()}, indent=2))
