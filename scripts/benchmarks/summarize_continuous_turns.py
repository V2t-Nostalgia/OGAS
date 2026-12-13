"""Read checkpoint saves and correlate continuous-window telemetry, without a game process."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
import json

from iag.harness.calendar import GameDate
from iag.stellaris.state.extract_game_state import (
    aggregate_resource_values, extract_game_state, load_gamestate, optional_section,
)
from iag.stellaris.state.fleet_profiles import (
    COLONY_SHIP_CLASS, CONSTRUCTION_SHIP_CLASS, MILITARY_SHIP_CLASS, SCIENCE_SHIP_CLASS,
    TRANSPORT_SHIP_CLASS, extract_fleet_profiles,
)
from iag.stellaris.state.state_index import WorldStateIndex


MOBILE_FLEET_CLASSES = {
    MILITARY_SHIP_CLASS, SCIENCE_SHIP_CLASS, CONSTRUCTION_SHIP_CLASS, COLONY_SHIP_CLASS, TRANSPORT_SHIP_CLASS,
}


def sample(checkpoint):
    save = Path(checkpoint["path"])
    state = load_gamestate(save)
    index = WorldStateIndex(state)
    economy = extract_game_state(state, state_index=index)
    owner = economy["owner_filter"]
    fleet = extract_fleet_profiles(state, owner=owner, state_index=index)
    budget = optional_section(index.numeric_map("country")[owner], "budget")
    last_month = optional_section(budget, "last_month")
    planets = economy["planets"]
    return {
        **checkpoint,
        "technologies": economy["known_technologies"],
        "building_count": sum(len(zone["buildings"]) for planet in planets for zone in planet["zones"]),
        "last_month_income": aggregate_resource_values(optional_section(last_month, "income")),
        "monthly_balance": economy["country"]["monthly_balance"],
        "research_slots": {key: field["slot_status"] for key, field in economy["research"]["fields"].items()},
        "research_projects": {key: (field.get("current") or {}).get("technology_id")
                              for key, field in economy["research"]["fields"].items()},
        "queues": {str(planet["colony_id"]): planet["construction"]["queue_depth"] for planet in planets},
        "mobile_fleets": {
            str(row["fleet_id"]): {"state": row["movement"]["state"], "has_order": row["has_current_order"],
                                  "system": row["movement"]["current_system_id"], "ship_class": row["ship_class"]}
            for row in fleet["fleets"] if row["ship_class"] in MOBILE_FLEET_CLASSES
        },
    }


def idle_estimates(samples):
    days = Counter()
    represented = Counter()
    gaps = []
    for previous, observation in zip(samples, samples[1:]):
        span = GameDate.parse(previous["date"]).days_until(observation["date"])
        if span < 0:
            raise ValueError("Checkpoint dates moved backwards")
        gaps.append(span)
        for field, status in previous["research_slots"].items():
            if status == "unknown":
                continue
            key = f"research:{field}"
            represented[key] += span
            days[key] += span if status == "empty" else 0
        for colony, depth in previous["queues"].items():
            key = f"construction:{colony}"
            represented[key] += span
            days[key] += span if depth == 0 else 0
        for fleet, state in previous["mobile_fleets"].items():
            if state["state"] is None:
                continue
            key = f"fleet:{fleet}"
            represented[key] += span
            days[key] += span if state["state"] == "move_idle" and not state["has_order"] else 0
    return {"method": "left checkpoint only, interval-weighted game days, estimates between samples",
            "largest_sampling_gap_days": max(gaps, default=0),
            "counters": {key: {"idle_game_days": value, "sampled_game_days": represented[key]}
                         for key, value in days.items()}}


def priced_usage(calls):
    counts = Counter()
    usd = 0.0
    for row in calls:
        usage = row["usage"]
        if not usage:
            counts["usage_unavailable"] += 1
            continue
        hit = usage.get("prompt_cache_hit_tokens", (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))
        miss = usage.get("prompt_cache_miss_tokens", usage["prompt_tokens"] - hit)
        output = usage["completion_tokens"]
        counts.update({"prompt_cache_hit_tokens": hit, "prompt_cache_miss_tokens": miss,
                       "completion_tokens": output, "usage_available": 1})
        when = datetime.fromtimestamp(row["started_at"], UTC)
        peak = when.weekday() < 5 and (1 <= when.hour < 4 or 6 <= when.hour < 10)
        usd += (0.003 * hit + 0.15 * miss + 0.60 * output) * (2 if peak else 1) / 1_000_000
    return {"calls": len(calls), **counts, "estimated_usd_with_known_usage": round(usd, 8)}


def research_completion_gaps(samples, windows):
    completed = []
    submission_dates = sorted({row["game_date"] for row in windows
                               if row["duration_seconds"] is not None})
    for previous, current in zip(samples, samples[1:]):
        gained = sorted(set(current["technologies"]) - set(previous["technologies"]))
        if not gained:
            continue
        for field, project in previous["research_projects"].items():
            if project not in gained or current["research_slots"].get(field) != "empty":
                continue
            next_window = next((date for date in submission_dates if date >= current["date"]), None)
            completed.append({
                "field": field, "completed_technology": project, "last_active_sample": previous["date"],
                "first_empty_sample": current["date"], "next_window": next_window,
                "days_from_first_empty_sample": GameDate.parse(current["date"]).days_until(next_window)
                if next_window else None,
            })
    return completed


def summarize(path):
    raw = json.loads(path.read_text(encoding="utf-8"))
    samples = [sample(row) for row in raw["checkpoints"]]
    executions = raw.get("executions", {}).get("executions", [])
    windows = []
    for row in raw["windows"]:
        calls = [call for call in raw["model_calls"] if call["window"] == row["model_window"]]
        decisions = [decision for decision in raw["department_decisions"] if decision["window"] == row["model_window"]]
        tools = [tool for tool in raw.get("tool_calls", []) if tool["window"] == row["model_window"]]
        actions = [execution for execution in executions
                   if row["tick_started"] <= datetime.fromisoformat(execution["created_at"]).timestamp() <= row["time"]]
        windows.append({**row, "model_usage": priced_usage(calls), "decisions": decisions,
                        "calls": calls, "tools": tools, "executions": actions})
    paused = sum(row["duration_seconds"] or 0 for row in windows if not row.get("player_pause"))
    player_paused = sum(row["duration_seconds"] or 0 for row in windows if row.get("player_pause"))
    return {"pass": raw.get("pass"), "final_date": raw.get("final_date"), "elapsed_seconds": raw.get("elapsed_seconds"),
            "window_pause_seconds": paused,
            "player_pause_submission_seconds": player_paused,
            "pause_ratio": paused / raw["elapsed_seconds"] if raw.get("elapsed_seconds") else None,
            "windows": windows, "external_pauses": raw["external_pauses"],
            "outcomes": dict(Counter(row["raw_state"] for row in executions)), "executions": executions,
            "model_usage": priced_usage(raw["model_calls"]), "idle_estimates": idle_estimates(samples),
            "research_completion_gaps": research_completion_gaps(samples, windows),
            "samples": samples}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    parser.add_argument("summary", type=Path)
    args = parser.parse_args()
    args.summary.write_text(json.dumps(summarize(args.run), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
