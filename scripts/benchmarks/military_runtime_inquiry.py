"""Two unprompted-query acceptance scenarios; same real frozen R1/R2 state."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path

from military_runtime_ab import EVIDENCE, ROOT, run, write

from iag.harness.military_state import military_tables, strategic_view

OUTPUT = ROOT / ".runtime-evidence/military-runtime-inquiry-20261113"
SCENARIOS = {
    "shipyards": (
        "Prepare a military production and support assessment for the current snapshot. "
        "Compare the bases in systems 116, 245 and 139 as candidates for concentrating "
        "future fleet construction and supporting forces. Explain their current installed "
        "module and building mix, distinguish confirmed shipbuilding capacity from other "
        "support roles, and recommend a primary and alternative location if justified. "
        "Separate recorded facilities and queue state from unproved throughput, repair "
        "rates or building bonuses. Do not infer facilities solely from starbase level. "
        "This is a strategic assessment, not an order to move or build; an empty executable "
        "plan is acceptable. Where evidence is insufficient, state what remains unknown."
    ),
    "readiness": (
        "Prepare a readiness and deployment-priority assessment for the current forces. "
        "Identify which fleets show actual hull loss, armor loss, or only a shield deficit, "
        "and quantify the available layer measurements. Compare the flagged support "
        "forces with the two combat fleets to decide which should remain the immediate "
        "response force and which need closer attention before long redeployment. "
        "Distinguish observed physical condition from an unproved need to dock, a recovery "
        "time, or current movement legality. Explain the limits of fleet averages. "
        "This is a strategic assessment, not a mandatory movement or repair order; "
        "an empty executable plan is acceptable and unresolved facts may remain unknown."
    ),
}


def prepare():
    fixture = json.loads((EVIDENCE / "fixture.json").read_text(encoding="utf-8"))
    domain = fixture["observation"]["domains"]["military"]
    tables, _ = military_tables(domain, "0")
    view = strategic_view(domain, "0")
    # Private grading facts are never provided to the completion callback.
    assets = [
        {k: r.get(k) for k in ("system_id", "modules", "buildings", "shipyard_count", "queue_length")}
        for r in tables["military.assets"] if r["system_id"] in (116, 245, 139)
    ]
    fleets = [
        {k: r.get(k) for k in ("fleet_id", "ship_class", "ship_count", "needs_repair", "durability_summary")}
        for r in tables["military.fleets"]
    ]
    assert "modules" not in view["strategic_assets"]["columns"]
    assert "durability_summary" not in view["forces"]["columns"]
    protocol = {
        "scenarios": SCENARIOS,
        "source_fixture_sha256": hashlib.sha256((EVIDENCE / "fixture.json").read_bytes()).hexdigest(),
        "observation_changed": False,
        "roles": "military department; zero experts unless explicitly authorized by Supreme for this discussion",
        "model": "deepseek-flash", "reasoning_effort": "low",
        "method": "One independent full HIMA cycle per scenario; no forced calls, tools or answers in task directive; existing strategic prompts unchanged.",
        "grading": {
            "actual_query": "Successful query_runtime_state (including Monty callback), not describe/search or mention in prose.",
            "chain": "Recognize missing detail, select fitting variable, successful query, use returned facts in final judgment.",
            "facts": "Manual comparison of the department's final plan and any authorized expert opinions with private truth; unsupported hypotheses separated from claims.",
        },
        "private_truth": {"assets": assets, "fleets": fleets},
        "game_started": False, "native_calls": 0,
    }
    path = OUTPUT / "protocol.json"
    if path.exists():
        assert json.loads(path.read_text(encoding="utf-8")) == protocol
    else:
        write(path, protocol)
    print(json.dumps({"prepared": True, "scenario_names": list(SCENARIOS), "source_unchanged": True}))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=["prepare", *SCENARIOS])
    args = parser.parse_args()
    prepare()
    if args.scenario != "prepare":
        output = run(args.scenario, directive=SCENARIOS[args.scenario], output_root=OUTPUT)
        shutil.copyfile(Path(__file__), output / "inquiry-runner.py")
