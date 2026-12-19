"""Proposed synthetic station settlement regressions; no game/user save access."""
from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution.station_settlement import (
    newly_funded_orders, quote_schedule, receipt_quote, settle_station_costs,
)
from iag.stellaris.execution.windows_department import _station_price
from iag.stellaris.state.expansion_order_facts import station_order_funding, system_orders

MINING = "shipclass_mining_station"
RESEARCH = "shipclass_research_station"
UNIT = {"minerals": 10000000}
TOTAL = {"minerals": 20000000}
SCOPE = {"fleet_id": 2, "station_class": MINING,
         "eligible_planets": [{"planet_id": 2395}, {"planet_id": 2403}]}
ORDERED = [{"planet_id": 2395, "order_id": 30}, {"planet_id": 2403, "order_id": 31}]


def row(order, holder, *, fleet=2, station=MINING, phase="queued", resources=None):
    return {"fleet_id": fleet, "order_id": order, "deposit_holder": {"type": 0, "id": holder},
            "station_class": station, "queue_phase": phase,
            "resources_present": resources is not None, "resources": resources}


def window():
    return ({"order_funding": [], "resource_stockpile": {"minerals": "1000", "energy": "70"}},
            {"order_funding": [row(30, 2395, phase="current", resources={"minerals": "100"}),
                               row(31, 2403)],
             "resource_stockpile": {"minerals": "900", "energy": "1"}})


def settle(before, after, quote=None):
    return settle_station_costs(SCOPE, ORDERED, before, after,
        quote if quote is not None else quote_schedule(UNIT, TOTAL, SCOPE["eligible_planets"]),
        same_game_day=True)


def test_quote_keeps_total_and_does_not_invent_the_first_funded_holder():
    quote = _station_price(S(native_cost=UNIT, native_cost_check=TOTAL),
                          {"target_deposit_count": 2, "eligible_planets": SCOPE["eligible_planets"]})
    assert quote["price"] == {"minerals": 200}
    schedule = quote["payment_schedule"]
    assert schedule["total_native_fixed"] == TOTAL
    assert [r["cost_native_fixed"] for r in schedule["entries"]] == [UNIT, UNIT]
    assert schedule["pay_now_native_fixed"] is None
    assert schedule["deferred_native_fixed"] is None
    assert all(r["payment_due"] == "at_order_start" for r in schedule["entries"])


def test_funding_facts_preserve_absent_vs_empty_and_stable_order_identity():
    def raw(resources):
        return (f"current_order={{build_orbital_station_order={{deposit_holder={{type=0 id=2395}} "
                f"class={MINING} order_id=30 {resources}}}}} "
                f"order={{build_orbital_station_order={{deposit_holder={{type=0 id=2403}} "
                f"class={MINING} order_id=31}}}}")
    rows = station_order_funding(raw("resources={minerals=100}"), 2)
    assert rows[0]["queue_phase"] == "current" and rows[0]["resources"] == {"minerals": "100"}
    assert rows[1]["resources_present"] is False and rows[1]["resources"] is None
    empty = station_order_funding(raw("resources={}"), 2)[0]
    assert empty["resources_present"] is True and empty["resources"] == {}
    args = ("build_orbital_station_order", MINING, (2395, 2403))
    assert system_orders(raw("resources={minerals=100}"), *args) == system_orders(raw(""), *args)


def test_two_orders_100_funded_100_deferred_pass_while_unquoted_energy_changes():
    result = settle(*window())
    assert result["status"] == "passed"
    assert result["quoted_total_native_fixed"] == TOTAL
    assert result["pay_now_native_fixed"] == result["aggregate_debit_native_fixed"] == UNIT
    assert result["deferred_native_fixed"] == UNIT
    assert [r["payment_status"] for r in result["orders"]] == ["funded", "at_start"]
    assert "energy" not in result["aggregate_debit_native_fixed"]


def test_wrong_declared_funded_amount_is_a_cost_mismatch():
    before, after = window()
    after["order_funding"][0]["resources"]["minerals"] = "90"
    assert settle(before, after)["reason"] == "funded_order_cost_mismatch"
    assert settle(before, after)["status"] == "mismatch"


@pytest.mark.parametrize("stock", [None, {}, {"energy": "100"}])
def test_missing_quoted_stock_is_unknown_not_zero(stock):
    before, after = window()
    before["resource_stockpile"] = stock
    assert settle(before, after)["status"] == "unknown"
    assert settle(before, after)["aggregate_debit_native_fixed"] is None


def test_legacy_uses_real_native_payload_and_never_synthesizes_a_quote():
    basis = {"station_scope": SCOPE}
    assert receipt_quote({}, basis, SCOPE) is None
    actual = {"native_is_valid": True, "native_cost": UNIT, "native_cost_check": TOTAL}
    quote = receipt_quote({"native_reply": {"payload": actual}}, basis, SCOPE)
    assert quote["total_native_fixed"] == TOTAL
    before, after = window()
    before.pop("order_funding")  # Legacy basis can have real stocks but no funding census.
    assert settle(before, after, quote)["status"] == "passed"
    assert settle(before, after, quote)["other_station_funding_native_fixed"] is None
    before.pop("resource_stockpile")
    assert settle(before, after, quote)["status"] == "unknown"
    assert quote_schedule(None, TOTAL, SCOPE["eligible_planets"]) is None


@pytest.mark.parametrize("failure", ["missing", "holder", "fleet", "duplicate"])
def test_payment_requires_the_exact_declared_station_set(failure):
    before, after = window()
    if failure == "missing": after["order_funding"].pop()
    if failure == "holder": after["order_funding"][1]["deposit_holder"]["id"] = 999
    if failure == "fleet": after["order_funding"][1]["fleet_id"] = 660
    if failure == "duplicate": after["order_funding"] = [after["order_funding"][0]] * 2
    assert settle(before, after)["status"] == "unknown"


def test_two_newly_funded_blocks_explain_200_without_charging_200_to_mining():
    # Synthetic analogue of the retained one-off continuation; no live test.
    old_mining = row(31, 2403)
    old_research = row(9, 2405, fleet=660, station=RESEARCH)
    new_mining = row(31, 2403, phase="current", resources={"minerals": "100"})
    new_research = row(9, 2405, fleet=660, station=RESEARCH,
                       phase="current", resources={"minerals": "100"})
    newly = newly_funded_orders([old_mining, old_research], [new_mining, new_research])
    assert {(r["fleet_id"], r["order_id"]) for r in newly} == {(2, 31), (660, 9)}
    # A one-point declared set with another actual funded block in the stock window.
    scope = {**SCOPE, "eligible_planets": [{"planet_id": 2403}]}
    quote = quote_schedule(UNIT, UNIT, scope["eligible_planets"])
    before = {"order_funding": [old_research], "resource_stockpile": {"minerals": "1000"}}
    after = {"order_funding": [new_mining, new_research],
             "resource_stockpile": {"minerals": "800"}}
    result = settle_station_costs(scope, [ORDERED[1]], before, after, quote, same_game_day=True)
    assert result["status"] == "passed"
    assert result["aggregate_debit_native_fixed"] == {"minerals": 20000000}
    assert result["attributed_debit_native_fixed"] == UNIT
    assert result["other_station_funding_native_fixed"] == UNIT


def test_actual_debit_disagrees_with_declared_funded_cost():
    before, after = window()
    after["resource_stockpile"]["minerals"] = "910"
    assert settle(before, after)["status"] == "mismatch"


def test_no_current_funding_and_no_same_day_window_stay_unknown():
    before, after = window()
    after["order_funding"][0].update(resources_present=False, resources=None)
    assert settle(before, after)["reason"] == "current_order_funding_unavailable"
    before, after = window()
    result = settle_station_costs(SCOPE, ORDERED, before, after,
        quote_schedule(UNIT, TOTAL, SCOPE["eligible_planets"]), same_game_day=False)
    assert result["status"] == "unknown" and result["pay_now_native_fixed"] == UNIT

def test_previous_day_station_scope_requires_an_explicit_matching_observation():
    from iag.stellaris.execution.department_save_effects import _station_scope_error

    target = {"fleet_id": 2, "system_id": 472}
    holder = {"type": 0, "id": 4948}
    deposit = dict(deposit_id=55, deposit_holder=holder, rule_key="d_minerals_6", station_class=MINING)
    point = dict(planet_id=4948, deposit_holder=holder, deposits=[deposit], rule_sources=["deposits"])
    scope = dict(target, schema="station_effect_scope.v1", actor_country_id=0, station_class=MINING,
                 snapshot_sha256="a", system_ownership=[0], rule_load_fingerprint="rules",
                 game_date="2219.11.10", eligible_planets=[point])
    basis = dict(station_scope=scope, save_sha256="a")
    def error(date):
        return _station_scope_error("build_mining_station", target, 0, basis, (2219, 11, date))
    assert error(10) is None
    assert error(11) == "station_effect_scope_identity_mismatch"
    basis["station_observed_on"] = "2219.11.10"
    assert error(11) is None
    assert error(9) == "station_effect_scope_identity_mismatch"
    basis["station_observed_on"] = "2219.11.11"
    assert error(11) == "station_effect_scope_identity_mismatch"
