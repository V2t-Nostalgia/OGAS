"""Projection of the current Native fleet quote; no saved/base-price guesses."""
from typing import Any

SCHEMA = "ogas.fleet_management_quote.t378.v1"
ACTIONS = frozenset({"set_home_base", "create_fleet", "transfer_ships", "disband_fleet",
    "overwrite_fleet_template", "add_fleet_template_ship", "remove_fleet_template_ship",
    "retrofit_template_design", "split_fleet_template", "upgrade_defense_platforms"})


def quote_data(validation: Any) -> dict:
    state = validation.native_cost_state
    if not isinstance(state, dict) or state.get("schema") != SCHEMA:
        return {"time": None, "time_status": "unknown", "time_unit": None,
                "time_unknown_reason": "native_fleet_quote_state_unavailable"}
    output = {"fleet_management_quote": state, "time": None, "time_unit": None,
              "cost_unknown_reason": state.get("cost_unknown_reason") if validation.native_cost is None else None,
              "time_status": state["time_kind"], "time_unknown_reason": state.get("time_unknown_reason") or None}
    if state["time_kind"] == "engine_progression_work":
        scale = state["work_scale"]
        output["platform_upgrade_work"] = [
            {"ship_id": item["ship_id"], "work_native_fixed": item["progression_work_fixed"],
             "work": item["progression_work_fixed"] / scale if item["progression_work_fixed"] is not None else None,
             "work_status": "current_engine" if item["progression_work_fixed"] is not None else "unknown",
             "unknown_reason": item.get("unknown_reason") or None}
            for item in state["platform_work"]]
        output["platform_upgrade_work_scale"] = scale
        output["platform_upgrade_work_unit"] = "engine_progression"
        output["completion_eta_status"] = "unknown"
    return output
