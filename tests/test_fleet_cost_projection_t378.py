from types import SimpleNamespace
from iag.stellaris.execution.fleet_costs_t378_projection import ACTIONS, quote_data


def test_current_no_cost_is_immediate_without_invented_duration():
    state={"schema":"ogas.fleet_management_quote.t378.v1","time_kind":"immediate_state_change",
           "time_unknown_reason":"","cost_unknown_reason":""}
    got=quote_data(SimpleNamespace(native_cost={},native_cost_state=state))
    assert got["time"] is None and got["time_status"]=="immediate_state_change"
    assert got["cost_unknown_reason"] is None
    assert "create_fleet" in ACTIONS and "create_new_fleet" not in ACTIONS


def test_platform_work_is_not_a_completion_eta():
    state={"schema":"ogas.fleet_management_quote.t378.v1","time_kind":"engine_progression_work",
           "work_scale":100000,"platform_work":[{"ship_id":7,"progression_work_fixed":175000}],
           "time_unknown_reason":"queue_speed_completion_eta_not_recovered"}
    got=quote_data(SimpleNamespace(native_cost={"alloys":300000},native_cost_state=state))
    assert got["platform_upgrade_work"][0]["work"]==1.75
    assert got["completion_eta_status"]=="unknown" and got["time"] is None
