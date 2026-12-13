"""Optional conditions for the existing Native market candidate transport.

Inputs are server-owned frozen intents and qualified Native quotes. This module
does not authorize, dispatch, retry or enable a production intent port.
"""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from fractions import Fraction
import ctypes
import math
import os
import re
import time

from iag.harness.calendar import GameDate

_INT64_MAX = (1 << 63) - 1
_KEY = re.compile(r"[a-z][a-z0-9_]{0,127}")
_INTENT = re.compile(r"intent-[0-9a-f]{64}")
_BOUND_FIELDS = {"max_debits", "min_credits", "max_monthly_upkeep", "minimum_stocks"}
CLOCK = "windows_qpc_ticks_v1"


class MarketConditionError(ValueError):
    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        self.detail = detail
        super().__init__(reason + (":" + detail if detail else ""))


class MarketConditionOutcomeUnknown(RuntimeError):
    """A conditional Post reply cannot attest the final comparison. Never retry."""


def matches_condition_evidence(conditions: NativeMarketConditions, evidence, *, post: bool) -> bool:
    """Check the reply belongs to this immutable condition and comparison."""
    if not isinstance(evidence, Mapping):
        return False
    if (evidence.get("schema") != "ogas.native_market_condition_check.v1"
            or evidence.get("stage") != ("compared" if post else "permit_bound")
            or evidence.get("intent_id") != conditions.intent_id
            or evidence.get("clock") != CLOCK
            or evidence.get("reason") != ""):
        return False
    for key, expected in (("deadline_qpc_ticks", conditions.deadline_qpc_ticks),
                          ("bound_fixed", conditions.bound_fixed)):
        if type(evidence.get(key)) is not int or evidence[key] != expected:
            return False
    ticks = evidence.get("compared_at_qpc_ticks")
    if type(ticks) is not int or not 0 <= ticks < conditions.deadline_qpc_ticks:
        return False
    if not post:
        return evidence.get("passed") is None
    day, actual = evidence.get("native_game_day"), evidence.get("actual_fixed")
    return (evidence.get("passed") is True
            and type(day) is int and conditions.decision_day <= day <= conditions.valid_through_day
            and type(actual) is int and 0 <= actual <= _INT64_MAX
            and (actual <= conditions.bound_fixed if conditions.direction == "buy"
                 else actual >= conditions.bound_fixed))


def matches_failed_condition_evidence(conditions: NativeMarketConditions, evidence, reason: str) -> bool:
    """A correlated Native final comparison can explicitly prove zero Post."""
    return (isinstance(evidence, Mapping)
            and evidence.get("schema") == "ogas.native_market_condition_check.v1"
            and evidence.get("stage") == "compared"
            and evidence.get("intent_id") == conditions.intent_id
            and evidence.get("clock") == CLOCK
            and type(evidence.get("deadline_qpc_ticks")) is int
            and evidence["deadline_qpc_ticks"] == conditions.deadline_qpc_ticks
            and type(evidence.get("bound_fixed")) is int
            and evidence["bound_fixed"] == conditions.bound_fixed
            and evidence.get("passed") is False
            and bool(reason) and evidence.get("reason") == reason)


def _integer(value, name, maximum=_INT64_MAX, minimum=0):
    if type(value) is not int or not minimum <= value <= maximum:
        raise MarketConditionError("invalid_market_intent_conditions", name)
    return value


def _key(value, name):
    if not isinstance(value, str) or not _KEY.fullmatch(value):
        raise MarketConditionError("invalid_market_intent_conditions", name)
    return value


@dataclass(frozen=True)
class NativeMarketConditions:
    intent_id: str
    direction: str
    resource_key: str
    currency_key: str
    lots: int
    quantity_fixed: int
    bound_fixed: int
    decision_day: int
    valid_through_day: int
    deadline_qpc_ticks: int

    def __post_init__(self):
        if not isinstance(self.intent_id, str) or not _INTENT.fullmatch(self.intent_id):
            raise MarketConditionError("invalid_market_intent_conditions", "intent_id")
        if self.direction not in {"buy", "sell"}:
            raise MarketConditionError("invalid_market_intent_conditions", "direction")
        _key(self.resource_key, "resource_key")
        _key(self.currency_key, "currency_key")
        if self.resource_key == self.currency_key:
            raise MarketConditionError("invalid_market_intent_conditions", "currency_equals_resource")
        _integer(self.lots, "lots", (1 << 31) - 1, 1)
        _integer(self.quantity_fixed, "quantity_fixed", minimum=1)
        _integer(self.bound_fixed, "bound_fixed")
        _integer(self.decision_day, "decision_day", (1 << 32) - 1)
        _integer(self.valid_through_day, "valid_through_day", (1 << 32) - 1)
        if self.decision_day > self.valid_through_day:
            raise MarketConditionError("invalid_market_intent_conditions", "reversed_date_range")
        _integer(self.deadline_qpc_ticks, "deadline_qpc_ticks", minimum=1)

    @property
    def request_id(self):
        return "request-" + self.intent_id.removeprefix("intent-")

    def to_wire(self):
        return ";".join(map(str, (
            "market_intent_v1", self.intent_id, self.direction,
            self.resource_key, self.currency_key, self.lots, self.quantity_fixed,
            self.bound_fixed, self.decision_day, self.valid_through_day,
            self.deadline_qpc_ticks,
        )))


def read_local_qpc() -> tuple[int, int]:
    """Sample the explicit clock shared with the local Native pipe server."""
    if os.name != "nt":
        raise MarketConditionError("market_intent_clock_unavailable")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    frequency, counter = ctypes.c_longlong(), ctypes.c_longlong()
    for name in ("QueryPerformanceFrequency", "QueryPerformanceCounter"):
        function = getattr(kernel, name)
        function.argtypes = [ctypes.POINTER(ctypes.c_longlong)]
        function.restype = ctypes.c_int
    if (not kernel.QueryPerformanceFrequency(ctypes.byref(frequency))
            or not kernel.QueryPerformanceCounter(ctypes.byref(counter))
            or frequency.value <= 0 or counter.value < 0):
        raise MarketConditionError("market_intent_clock_unavailable")
    return counter.value, frequency.value


def conservative_native_deadline(
    deadline_monotonic: float, *,
    qpc: Callable[[], tuple[int, int]] = read_local_qpc,
    monotonic: Callable[[], float] = time.monotonic,
) -> int:
    if type(deadline_monotonic) not in (int, float) or not math.isfinite(deadline_monotonic):
        raise MarketConditionError("invalid_market_intent_conditions", "deadline_monotonic")
    counter, frequency = qpc()  # Earlier sample: never add later sampling or IPC time.
    _integer(counter, "qpc_counter")
    _integer(frequency, "qpc_frequency", minimum=1)
    later = monotonic()
    if type(later) not in (int, float) or not math.isfinite(later):
        raise MarketConditionError("market_intent_clock_unavailable")
    remaining = Fraction(deadline_monotonic) - Fraction(later)
    if remaining <= 0:
        raise MarketConditionError("market_intent_window_expired")
    if remaining > 2:
        raise MarketConditionError("market_intent_window_exceeds_two_seconds")
    ticks = remaining.numerator * frequency // remaining.denominator
    if ticks == 0:
        raise MarketConditionError("market_intent_window_expired")
    return _integer(counter + ticks, "deadline_qpc_ticks", minimum=1)


def from_frozen_market_intent(
    intent: Mapping, native_quote: Mapping, *, deadline_monotonic: float,
    qpc: Callable[[], tuple[int, int]] = read_local_qpc,
    monotonic: Callable[[], float] = time.monotonic,
) -> NativeMarketConditions:
    """Project original constraints; a refreshed price never rewrites the bound."""
    action = intent["action_type"]
    directions = {"market_buy_resource": "buy", "market_sell_resource": "sell"}
    if action not in directions:
        raise MarketConditionError("market_intent_action_unsupported")
    if type(intent.get("action_version")) is not int or intent["action_version"] != 1:
        raise MarketConditionError("market_intent_semantics_changed", "action_version")
    direction = directions[action]
    targets, amount, bounds = intent["targets"], intent["amount"], intent["bounds"]
    if (len(targets) != 1 or targets[0]["kind"] != "resource"
            or targets[0]["id"] != amount["unit"]):
        raise MarketConditionError("market_intent_semantics_changed")
    resource = _key(targets[0]["id"], "resource_key")
    currency = _key(native_quote["currency_key"], "currency_key")
    lots = _integer(amount["lots"], "lots", (1 << 31) - 1, 1)
    quantity = _integer(amount["quantity_fixed"], "quantity_fixed", minimum=1)
    per_lot = _integer(amount["quantity_per_lot_fixed"], "quantity_per_lot_fixed", minimum=1)
    if (type(amount["scale"]) is not int or amount["scale"] != 100000
            or type(native_quote["scale"]) is not int or native_quote["scale"] != 100000
            or lots * per_lot != quantity
            or native_quote["direction"] != direction
            or native_quote["resource_key"] != resource
            or type(native_quote["lots"]) is not int or native_quote["lots"] != lots
            or type(native_quote["quantity_fixed"]) is not int
            or native_quote["quantity_fixed"] != quantity):
        raise MarketConditionError("market_intent_semantics_changed")
    _integer(native_quote["total_fixed"], "native_total_fixed")
    if direction == "sell":
        _integer(native_quote["credit_fixed"], "native_credit_fixed")
    if set(bounds) != _BOUND_FIELDS:
        raise MarketConditionError("invalid_market_intent_conditions", "bounds")
    if any(not isinstance(bounds[name], Mapping) for name in _BOUND_FIELDS):
        raise MarketConditionError("invalid_market_intent_conditions", "bounds")
    for unsupported in ("minimum_stocks", "max_monthly_upkeep"):
        if bounds[unsupported]:
            raise MarketConditionError("native_market_constraint_unsupported", unsupported)
    for name in ("max_debits", "min_credits"):
        if not isinstance(bounds[name], Mapping):
            raise MarketConditionError("invalid_market_intent_conditions", name)
        for key, value in bounds[name].items():
            _key(key, name)
            _integer(value, name)
    prices = bounds["max_debits" if direction == "buy" else "min_credits"]
    resource_bounds = bounds["min_credits" if direction == "buy" else "max_debits"]
    if currency not in prices:
        raise MarketConditionError("missing_decision_bound")
    if set(prices) != {currency} or set(resource_bounds) - {resource}:
        raise MarketConditionError("native_market_constraint_unsupported", "additional_currency")
    if resource in resource_bounds:
        limit = resource_bounds[resource]
        if ((direction == "buy" and quantity < limit)
                or (direction == "sell" and quantity > limit)):
            raise MarketConditionError("market_intent_price_out_of_bounds", "resource_quantity")
    conditions = NativeMarketConditions(
        intent_id=intent["intent_id"], direction=direction, resource_key=resource,
        currency_key=currency, lots=lots, quantity_fixed=quantity,
        bound_fixed=prices[currency],
        decision_day=GameDate.parse(intent["origin"]["decision_game_day"]).ordinal,
        valid_through_day=GameDate.parse(intent["valid_through_game_day"]).ordinal,
        deadline_qpc_ticks=conservative_native_deadline(
            deadline_monotonic, qpc=qpc, monotonic=monotonic),
    )
    if intent["request_id"] != conditions.request_id:
        raise MarketConditionError("market_intent_request_identity_mismatch")
    return conditions
