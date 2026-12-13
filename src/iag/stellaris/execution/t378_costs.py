"""Project an existing Native quote without estimating fees or completion time.

Parent-owned windows_department/native-domain callers can share this projection.
This module grants no action permission or build/Edition qualification.
"""
from __future__ import annotations

SCALE = 100_000
ACTIONS = frozenset({
    "assign_special_project", "copy_fleet_template", "create_fleet_template",
    "demolish_building", "destroy_fleet_template", "excavate_archaeological_site",
    "reinforce_selected_fleet", "repair_fleet", "research_anomaly",
    "return_fleet_to_base", "set_colony_designation", "set_system_restriction",
    "start_special_project", "stop_research", "upgrade_fleet",
})

def quote_data(validation):
    """Keep current paid/empty tables distinct from an unavailable quotation."""
    fixed = validation.native_cost
    result = {
        "price": None if fixed is None else {k: v / SCALE for k, v in fixed.items()},
        "price_native_fixed": fixed,
        "price_scale": SCALE,
        "price_status": "unknown" if fixed is None else validation.native_cost_source,
        "price_source": {
            "kind": validation.native_cost_source,
            "exact_build": validation.build_id,
            "static_proof_sha256": validation.native_cost_proof_sha256,
        },
        "time": None, "time_status": "unknown", "time_unit": "days",
    }
    state = validation.native_cost_state
    if state is not None and state.get("schema") == "ogas.reinforcement_quote_diagnostic.t378.v1":
        result["reinforcement_quote_diagnostic"] = state
    if state is not None and state.get("schema") == "ogas.fleet_upgrade_quote.v1":
        aggregate = state["engine_aggregate_native_fixed"]
        result.update(
            price_basis="per_ship_expected_debit",
            engine_display_price_native_fixed=aggregate,
            engine_display_price={key: value / SCALE for key, value in aggregate.items()},
            affordability_basis="current_native_predicate_engine_aggregate",
            price_differs_from_game_ui=fixed is not None and fixed != aggregate,
        )
    if state is not None and state.get("schema") == "ogas.special_project_quote.v1":
        result.update(
            project_progress=state,
            research_work={k: v / SCALE for k, v in state["research_work_native_fixed"].items()},
            research_work_native_fixed=state["research_work_native_fixed"],
            research_work_is_upfront=state["research_work_is_upfront"],
        )
    return result
