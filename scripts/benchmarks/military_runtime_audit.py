"""Read-only audit of frozen R1/R2 evidence; never calls a model or Native code."""

import argparse
import json
from collections import Counter

from iag.harness.military_state import VARIABLES, infrastructure, strategic_view
from scripts.benchmarks.military_runtime_ab import EVIDENCE, FrozenProvider, write


def nested(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from nested(child)
    elif isinstance(value, list):
        for child in value:
            yield from nested(child)
    elif isinstance(value, str):
        decoder, offset = json.JSONDecoder(), 0
        while offset < len(value):
            pos = min(
                (
                    p
                    for p in (value.find("{", offset), value.find("[", offset))
                    if p >= 0
                ),
                default=-1,
            )
            if pos < 0:
                break
            try:
                child, end = decoder.raw_decode(value, pos)
            except ValueError:
                offset = pos + 1
                continue
            yield from nested(child)
            offset = end


def audit(arms):
    fixture = json.loads((EVIDENCE / "fixture.json").read_text(encoding="utf-8"))
    domain = fixture["observation"]["state"]["domains"]["military"]
    view = strategic_view(domain, "0")
    before_ids = {r["system_id"] for r in domain["systems"]}
    after_ids = {r[0] for r in view["systems"]["rows"]}
    before_edges = {
        (r["system_id"], n)
        for r in domain["systems"]
        for n in r["hyperlane_neighbors"]
        if n in before_ids
    }
    after_edges = set()
    for s, t, kind, direction, *_ in view["connections"]["rows"]:
        if kind == "hyperlane":
            after_edges.add((s, t))
            if direction == "both":
                after_edges.add((t, s))
    assert before_ids == after_ids and before_edges == after_edges
    summary = {
        "snapshot": {
            "systems": len(after_ids),
            "directed_hyperlane_edges": len(after_edges),
            "map_identity_and_edges_equal": True,
            "raw_fleets": len(domain["fleets"]),
            "excluded_infrastructure": sum(infrastructure(r) for r in domain["fleets"]),
            "typed_owned_starbases": len(domain["owned_starbases"]),
            "default_strategic_assets": len(view["strategic_assets"]["rows"]),
            "mobile_fleets": len(view["forces"]["rows"]),
            "known_shipyard_modules": {
                str(r["system_id"]): r["shipyard_count"] for r in domain["shipyards"]
            },
        },
        "arms": {},
    }
    for arm in arms:
        path = EVIDENCE / arm
        provider = FrozenProvider(fixture, path)
        metrics = json.loads((path / "metrics.json").read_text(encoding="utf-8"))
        outcome = json.loads((path / "outcome.json").read_text(encoding="utf-8"))
        starts = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(path.glob("call-*-started.json"))
        ]
        finishes = [
            json.loads(p.read_text(encoding="utf-8"))
            for p in sorted(path.glob("call-*-completed.json"))
        ]
        calls = Counter(
            t["function"]["name"]
            for r in finishes
            for t in r["response"].get("tool_calls") or []
        )
        facts, bindings, queries = [], set(), []
        leaked_records = 0
        for request in starts:
            for item in nested(request["messages"]):
                if infrastructure(item):
                    leaked_records += 1
                if "runtime_state" in item and isinstance(item["runtime_state"], dict):
                    bindings.add(item["runtime_state"]["binding"])
                if item.get("schema") == "military_runtime_query.v1":
                    facts.append(item)
                if item.get("tool", "").endswith("query_runtime_state"):
                    queries.append(item)
        if arm.startswith("B"):
            assert leaked_records == 0 and len(bindings) == 1
            for request in starts:
                stable = "\n".join(
                    m.get("content", "")
                    for m in request["messages"]
                    if m["role"] == "system"
                )
                assert all(name in stable for name in VARIABLES)
                assert "Evidence dictionary:\n" not in stable
                assert "military_strategic_view.v1" not in stable
        planned = []
        handles = {o["instance_id"]: o for o in provider.offers.values()}
        for task in (outcome["plan"] or {}).get("tasks", []):
            offer = handles[task["action"]["arguments"]["instance_id"]]
            assert offer["native_legal"] is True
            assert task["action"]["action_type"] == offer["action_type"]
            planned.append(
                {
                    "node_id": task["node_id"],
                    "parameters": offer["parameters"],
                    "frozen_native_positive": True,
                    "due": task["due"],
                    "depends_on": task["depends_on"],
                }
            )
        summary["arms"][arm] = {
            "metrics": metrics,
            "actual_tool_names": dict(calls),
            "bindings": sorted(bindings),
            "runtime_query_evidence_records_in_wire": len(facts),
            "unique_runtime_handoffs": len(
                {json.dumps(q, sort_keys=True) for q in queries}
            ),
            "excluded_infrastructure_record_occurrences_in_wire": leaked_records,
            "planned": planned,
            "first_prompt_tokens": finishes[0]["response"]["usage"]["prompt_tokens"],
        }
    if len(arms) == 2:
        a, b = (summary["arms"][arm]["metrics"] for arm in arms)
        summary["relative_reduction_percent"] = {
            field: round(100 * (1 - b[field] / a[field]), 3)
            for field in [
                "total_tokens",
                "prompt_tokens",
                "prompt_cache_miss_tokens",
                "requests",
                "tool_calls",
                "seconds",
            ]
        }
    write(EVIDENCE / ("audit-" + "-".join(arms) + ".json"), summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("arms", nargs="+")
    audit(parser.parse_args().arms)
