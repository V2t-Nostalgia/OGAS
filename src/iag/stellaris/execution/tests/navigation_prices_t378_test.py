"""Prepared UNRUN quote projection checks; fixtures are not game observations."""
from types import SimpleNamespace
import pytest
from iag.stellaris.execution.navigation_prices_t378 import ACTIONS, quote_data


def native(amounts=None, source="unknown", proof=""):
    return SimpleNamespace(native_cost=amounts, native_cost_source=source,
        native_cost_proof_sha256=proof, native_cost_state=None,
        build_id="sha256:fixture_current_build")


def test_current_no_charge_evidence_remains_an_explicit_empty_table():
    result = quote_data(native({}, "engine_no_cost", "a" * 64))
    assert result["price"] == {} and result["price_native_fixed"] == {}
    assert result["price_status"] == "engine_no_cost"
    assert result["price_source"]["static_proof_sha256"] == "a" * 64
    assert result["time"] is None and result["time_status"] == "unknown"


@pytest.mark.parametrize("source", ("unknown", "current_engine", "engine_no_cost"))
def test_missing_native_read_never_becomes_zero(source):
    result = quote_data(native(None, source))
    assert result["price"] is None
    assert result["price_native_fixed"] is None
    assert result["price_status"] == "unknown"
    assert result["time"] is None


@pytest.mark.parametrize("amount", (1234567, 7654321))
def test_projection_preserves_two_existing_native_amounts_without_estimation(amount):
    # Transport projection only. No paid navigation ABI or gameplay fee is
    # claimed by these synthetic values.
    result = quote_data(native({"energy": amount}, "current_engine"))
    assert result["price_native_fixed"] == {"energy": amount}
    assert result["price"]["energy"] == amount / 100000
    assert result["time_status"] == "unknown"


def test_all_actual_navigation_actions_and_requested_army_actions_are_projected():
    assert {"land_armies", "switch_fleet_mission", "embark_armies", "disband_army",
            "set_fleet_automation", "assist_detection", "active_reconnaissance"} <= ACTIONS
