from types import SimpleNamespace
import pytest
from iag.stellaris.execution.t378_costs import ACTIONS, quote_data

def validation(**updates):
    fields = dict(native_cost=None, native_cost_source="unknown",
                  native_cost_proof_sha256=None, native_cost_state=None,
                  build_id="sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38")
    return SimpleNamespace(**(fields | updates))

def test_paid_resources_keep_all_engine_amounts_and_precision():
    fixed={"alloys":123456789,"rare_crystals":250001}
    result=quote_data(validation(native_cost=fixed,native_cost_source="current_engine"))
    assert result["price"]=={"alloys":1234.56789,"rare_crystals":2.50001}
    assert result["price_native_fixed"]==fixed
    assert result["price_status"]=="current_engine"
    assert result["time"] is None and result["time_status"]=="unknown"

@pytest.mark.parametrize("source",["current_engine","engine_no_cost"])
def test_engine_empty_table_is_known_zero(source):
    result=quote_data(validation(native_cost={},native_cost_source=source,native_cost_proof_sha256="a"*64))
    assert result["price"]=={} and result["price_status"]==source
    assert result["price_source"]["static_proof_sha256"]=="a"*64

def test_missing_quote_remains_unknown():
    result=quote_data(validation())
    assert result["price"] is None and result["price_native_fixed"] is None
    assert result["price_status"]=="unknown"

@pytest.mark.parametrize("prepaid",[True,False])
def test_project_work_and_configured_duration_are_not_an_eta(prepaid):
    state={"schema":"ogas.special_project_quote.v1","research_work_native_fixed":{"physics_research":1200000},
           "research_work_is_upfront":prepaid,"configured_duration_days":60,
           "progress_rate_native":0,"estimated_days":None,"estimated_time_status":"unknown"}
    result=quote_data(validation(native_cost={},native_cost_source="current_engine",native_cost_state=state))
    assert result["research_work"]=={"physics_research":12.0}
    assert result["research_work_is_upfront"] is prepaid
    assert result["project_progress"]==state
    assert result["time"] is None and result["time_status"]=="unknown"

def test_map_covers_exact_fifteen_task_actions():
    assert len(ACTIONS)==15
    assert {"upgrade_fleet","reinforce_selected_fleet","start_special_project"} <= ACTIONS

def test_upgrade_displays_expected_debit_and_separate_engine_affordability_price():
    state = {"schema": "ogas.fleet_upgrade_quote.v1",
             "engine_aggregate_native_fixed": {"alloys": 11350000}}
    result = quote_data(validation(native_cost={"alloys": 9250000},
                                   native_cost_source="current_engine", native_cost_state=state))
    assert result["price"] == {"alloys": 92.5}
    assert result["engine_display_price"] == {"alloys": 113.5}
    assert result["price_differs_from_game_ui"] is True
    assert result["affordability_basis"] == "current_native_predicate_engine_aggregate"
    assert result["price_basis"] == "per_ship_expected_debit"


def test_desktop_receipt_keeps_both_fleet_prices_and_the_construction_refund():
    from iag.stellaris.execution.windows_department import _action_price, _has_validated_price
    fleet = validation(native_cost={"alloys": 9250000}, native_cost_source="current_engine",
                       native_cost_state={"schema": "ogas.fleet_upgrade_quote.v1",
                                          "engine_aggregate_native_fixed": {"alloys": 11350000}})
    assert _has_validated_price("upgrade_fleet", fleet)
    assert _action_price("upgrade_fleet", fleet) == quote_data(fleet)
    cancel = validation(native_cost={}, native_cost_source="engine_no_cost",
                        native_cost_state={"schema": "ogas.construction_quote.t378.v1",
                                           "refund_native_fixed": {"minerals": 15000000}})
    assert _has_validated_price("cancel_construction", cancel)
    result = _action_price("cancel_construction", cancel)
    assert result["construction_quote"] == cancel.native_cost_state
    assert result["refund"] == {"minerals": 150}
    assert result["price"] == {}
