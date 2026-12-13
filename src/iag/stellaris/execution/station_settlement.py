"""Order-based station payment evidence; independent of gameplay effect stages."""
from decimal import Decimal, InvalidOperation

SCALE = 100000


def quote_schedule(unit, total, points):
    """Keep the engine total; payment timing is known only after orders exist."""
    if unit is None or total is None or not points:
        return None
    if any(type(v) is not int or v < 0 for v in [*unit.values(), *total.values()]):
        return None
    planets = [p["planet_id"] for p in points]
    if len(set(planets)) != len(planets):
        return None
    unit = {k: v for k, v in unit.items() if v}
    total = {k: v for k, v in total.items() if v}
    if total != {k: v * len(planets) for k, v in unit.items()}:
        return None
    return {"schema": "ogas.station_payment_schedule.v1", "scale": SCALE,
            "unit_native_fixed": unit, "total_native_fixed": total,
            "entries": [{"deposit_holder": {"type": 0, "id": p},
                         "cost_native_fixed": unit, "payment_due": "at_order_start"}
                        for p in sorted(planets)],
            "pay_now_native_fixed": None, "deferred_native_fixed": None,
            "timing_status": "saved_order_funding_required"}


def receipt_quote(posted, basis, scope):
    """Use persisted validation, including actual Native payloads on old receipts."""
    quote = basis.get("station_payment_quote")
    if quote is not None:
        return quote
    for native in (posted.get("native_validation"),
                   (posted.get("native_reply") or {}).get("payload")):
        if native and native.get("native_is_valid") is True:
            quote = quote_schedule(native.get("native_cost"), native.get("native_cost_check"),
                                   (scope or {}).get("eligible_planets"))
            if quote is not None:
                return quote
    return None


def _fixed(value):
    try:
        scaled = Decimal(str(value)) * SCALE
        return int(scaled) if scaled.is_finite() and scaled == scaled.to_integral_value() else None
    except (InvalidOperation, ValueError, TypeError):
        return None


def _amounts(raw, keys):
    # An absent observation/resource key is unknown, never a synthetic zero.
    if raw is None or any(k not in raw for k in keys):
        return None
    amounts = {k: _fixed(raw[k]) for k in keys}
    return amounts if all(v is not None for v in amounts.values()) else None


def _identity(row):
    holder = row["deposit_holder"]
    return row["fleet_id"], row["order_id"], holder["type"], holder["id"], row["station_class"]


def newly_funded_orders(before, after):
    """Compare funding by identity, so queue movement cannot create a new order."""
    if before is None or after is None:
        return None
    prior = {_identity(row): row for row in before}
    return [row for row in after if row["resources_present"] is True
            and (previous := prior.get(_identity(row))) is not None
            and previous["resources_present"] is False] + [
                row for row in after if row["resources_present"] is True
                and _identity(row) not in prior]


def settle_station_costs(scope, ordered, before, after, quote, *, same_game_day):
    result = {"schema": "ogas.station_cost_settlement.v1", "scale": SCALE,
              "status": "unknown", "reason": "station_quote_unavailable", "orders": [],
              "quoted_total_native_fixed": quote["total_native_fixed"] if quote else None,
              "pay_now_native_fixed": None, "deferred_native_fixed": None,
              "aggregate_debit_native_fixed": None, "attributed_debit_native_fixed": None,
              "other_station_funding_native_fixed": None}
    if not quote or not scope:
        return result
    unit, total = quote["unit_native_fixed"], quote["total_native_fixed"]
    keys = tuple(total)  # No resource outside the engine quote enters the debit check.
    wanted = {p["planet_id"] for p in scope["eligible_planets"]}
    quoted = {p["deposit_holder"]["id"] for p in quote["entries"]}
    if (quoted != wanted or len(ordered) != len(wanted)
            or {r["planet_id"] for r in ordered} != wanted):
        return {**result, "reason": "declared_order_set_unconfirmed"}
    funding = after.get("order_funding")
    if funding is None:
        return {**result, "reason": "saved_order_funding_unavailable"}
    identities = {(r["order_id"], r["planet_id"]) for r in ordered}
    selected = [r for r in funding if r["fleet_id"] == scope["fleet_id"]
                and r["station_class"] == scope["station_class"]
                and r["deposit_holder"]["type"] == 0
                and (r["order_id"], r["deposit_holder"]["id"]) in identities]
    if len(selected) != len(wanted) or len({_identity(r) for r in selected}) != len(wanted):
        return {**result, "reason": "exact_order_funding_unavailable"}
    funded, deferred = {k: 0 for k in keys}, {k: 0 for k in keys}
    for row in selected:
        payment = {**row, "quoted_cost_native_fixed": unit}
        result["orders"].append(payment)
        if row["resources_present"] is True:
            actual = _amounts(row["resources"], keys)
            payment["payment_status"] = "funded" if actual is not None else "unknown"
            if actual is None:
                return {**result, "reason": "funded_order_amounts_unavailable"}
            if actual != unit:
                return {**result, "status": "mismatch", "reason": "funded_order_cost_mismatch"}
            for k in keys:
                funded[k] += actual[k]
        elif row["resources_present"] is False and row["queue_phase"] == "queued":
            payment["payment_status"] = "at_start"
            for k in keys:
                deferred[k] += unit[k]
        else:
            payment["payment_status"] = "unknown"
            return {**result, "reason": "current_order_funding_unavailable"}
    result.update(pay_now_native_fixed=funded, deferred_native_fixed=deferred)
    if not same_game_day:
        return {**result, "reason": "same_day_stock_observation_unavailable"}
    left = _amounts(before.get("resource_stockpile"), keys)
    right = _amounts(after.get("resource_stockpile"), keys)
    if left is None or right is None:
        return {**result, "reason": "quoted_resource_stock_unavailable"}
    debit = {k: left[k] - right[k] for k in keys}
    result["aggregate_debit_native_fixed"] = debit
    additions = newly_funded_orders(before.get("order_funding"), funding)
    other = None
    if additions is not None:
        selected_ids = {_identity(r) for r in selected}
        amounts = [_amounts(r["resources"], keys) for r in additions if _identity(r) not in selected_ids]
        if all(a is not None for a in amounts):
            other = {k: sum(a[k] for a in amounts) for k in keys}
    result["other_station_funding_native_fixed"] = other
    if other is None and debit != funded:
        return {**result, "reason": "quoted_resource_debit_not_attributed"}
    attributed = {k: debit[k] - other[k] for k in keys} if other is not None else debit
    result["attributed_debit_native_fixed"] = attributed
    matched = attributed == funded
    return {**result, "status": "passed" if matched else "mismatch",
            "reason": "funded_orders_match_debit" if matched else "quoted_resource_debit_mismatch"}
