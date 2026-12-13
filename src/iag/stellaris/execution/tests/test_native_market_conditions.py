from dataclasses import replace
from fractions import Fraction
import os

import pytest

from iag.stellaris.execution.native_market_conditions import (
    MarketConditionError, NativeMarketConditions, conservative_native_deadline,
    from_frozen_market_intent, read_local_qpc,
)

IDENTITY = "intent-" + "0123456789abcdef" * 4


def records(direction="buy"):
    intent = {
        "intent_id": IDENTITY, "request_id": "request-" + IDENTITY[7:],
        "action_type": "market_" + direction + "_resource", "action_version": 1,
        "targets": [{"kind": "resource", "id": "minerals", "generation": 0}],
        "amount": {"lots": 2, "quantity_fixed": 20000000,
                   "quantity_per_lot_fixed": 10000000, "scale": 100000, "unit": "minerals"},
        "bounds": {
            "max_debits": {"trade": 1234567} if direction == "buy" else {"minerals": 20000000},
            "min_credits": {"minerals": 20000000} if direction == "buy" else {"trade": 1200000},
            "max_monthly_upkeep": {}, "minimum_stocks": {},
        },
        "origin": {"decision_game_day": "2200.01.01"},
        "valid_through_game_day": "2200.01.01",
    }
    quote = {"resource_key": "minerals", "direction": direction, "lots": 2,
             "quantity_fixed": 20000000, "currency_key": "trade", "scale": 100000,
             "total_fixed": 1234567 if direction == "buy" else 1299999,
             "credit_fixed": None if direction == "buy" else 1200000}
    return intent, quote


def encode(intent, quote):
    return from_frozen_market_intent(
        intent, quote, deadline_monotonic=12.0,
        qpc=lambda: (100000000000, 10000000), monotonic=lambda: 10.25)


def test_cpp_literal_fixture_matches_python_wire():
    conditions = NativeMarketConditions(IDENTITY, "buy", "minerals", "energy",
                                        2, 20000001, 1234567, 100, 102, 2000)
    assert conditions.to_wire() == (
        "market_intent_v1;" + IDENTITY
        + ";buy;minerals;energy;2;20000001;1234567;100;102;2000"
    )
    assert conditions.request_id == "request-" + IDENTITY[7:]


@pytest.mark.parametrize("direction", ["buy", "sell"])
def test_original_fixed_bound_and_ordinal_dates_are_retained(direction):
    intent, quote = records(direction)
    result = encode(intent, quote)
    assert result.bound_fixed == (1234567 if direction == "buy" else 1200000)
    assert result.decision_day == result.valid_through_day == 2200 * 360
    assert result.deadline_qpc_ticks == 100017500000
    quote["total_fixed"] += 9000000
    if direction == "sell":
        quote["credit_fixed"] = 1
    # This encoder carries the original bound; final Native comparison rejects
    # an adverse current price instead of changing that bound to fit it.
    assert encode(intent, quote).bound_fixed == result.bound_fixed


@pytest.mark.parametrize("name", ["minimum_stocks", "max_monthly_upkeep"])
def test_supplied_unsupported_constraint_is_never_dropped_even_when_zero(name):
    intent, quote = records()
    intent["bounds"][name] = {"trade": 0}
    with pytest.raises(MarketConditionError, match="native_market_constraint_unsupported:" + name):
        encode(intent, quote)


@pytest.mark.parametrize("direction", ["buy", "sell"])
def test_extra_currency_is_not_flattened_into_one_price(direction):
    intent, quote = records(direction)
    key = "max_debits" if direction == "buy" else "min_credits"
    intent["bounds"][key]["alloys"] = 0
    with pytest.raises(MarketConditionError, match="additional_currency"):
        encode(intent, quote)


@pytest.mark.parametrize("field,value", [
    ("lots", 1), ("quantity_fixed", 10000000), ("currency_key", "energy"),
    ("resource_key", "food"), ("direction", "sell"), ("scale", 100000.0),
])
def test_changed_quote_semantics_are_rejected(field, value):
    intent, quote = records()
    quote[field] = value
    with pytest.raises(MarketConditionError):
        encode(intent, quote)


def test_sell_missing_actual_credit_is_not_gross_or_zero():
    intent, quote = records("sell")
    quote["credit_fixed"] = None
    with pytest.raises(MarketConditionError, match="native_credit_fixed"):
        encode(intent, quote)


def test_missing_original_price_bound_and_changed_request_identity():
    intent, quote = records()
    intent["bounds"]["max_debits"] = {}
    with pytest.raises(MarketConditionError, match="missing_decision_bound"):
        encode(intent, quote)
    intent, quote = records()
    intent["request_id"] = "other-request"
    with pytest.raises(MarketConditionError, match="request_identity_mismatch"):
        encode(intent, quote)


@pytest.mark.parametrize("direction", ["buy", "sell"])
def test_original_resource_quantity_bounds_are_checked(direction):
    intent, quote = records(direction)
    if direction == "buy":
        intent["bounds"]["min_credits"]["minerals"] += 1
    else:
        intent["bounds"]["max_debits"]["minerals"] -= 1
    with pytest.raises(MarketConditionError, match="resource_quantity"):
        encode(intent, quote)


def test_deadline_conversion_is_conservative_and_does_not_restart_on_send():
    events = []
    def qpc():
        events.append("qpc")
        return 90000000000, 10000000
    def later():
        events.append("monotonic")
        return 10.25
    deadline = conservative_native_deadline(12.0, qpc=qpc, monotonic=later)
    assert events == ["qpc", "monotonic"]
    assert deadline == 90017500000
    # It remains one absolute value after any subsequent transport delay.
    remaining_at_later_native_read = deadline - 90010000000
    assert remaining_at_later_native_read == 7500000
    remaining = Fraction(12.0) - Fraction(10.25)
    assert Fraction(deadline - 90000000000, 10000000) <= remaining


@pytest.mark.parametrize("deadline,now,reason", [
    (10.0, 10.0, "window_expired"),
    (9.0, 10.0, "window_expired"),
    (12.0001, 10.0, "window_exceeds_two_seconds"),
])
def test_expired_or_long_window_cannot_become_a_new_two_second_ttl(deadline, now, reason):
    with pytest.raises(MarketConditionError, match=reason):
        conservative_native_deadline(deadline, qpc=lambda: (100, 10000000),
                                     monotonic=lambda: now)


@pytest.mark.parametrize("field,value", [
    ("intent_id", "a" * 64), ("intent_id", "INTENT-" + "a" * 64),
    ("direction", "BUY"), ("lots", True), ("lots", 1 << 31),
    ("quantity_fixed", 0), ("bound_fixed", -1), ("bound_fixed", 1.0),
    ("deadline_qpc_ticks", 0), ("deadline_qpc_ticks", 1 << 63),
    ("decision_day", 1 << 32), ("currency_key", "trade;injected"),
])
def test_wire_fields_are_strict_and_bounded(field, value):
    good = NativeMarketConditions(IDENTITY, "buy", "minerals", "trade",
                                 2, 20000000, 1234567, 100, 102, 2000)
    with pytest.raises(MarketConditionError):
        replace(good, **{field: value})


@pytest.mark.skipif(os.name != "nt", reason="local Windows QPC")
def test_real_qpc_uses_one_monotonic_host_clock():
    first, frequency = read_local_qpc()
    second, again = read_local_qpc()
    assert 0 <= first <= second
    assert frequency == again > 0
