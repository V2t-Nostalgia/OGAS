"""Read-only replay of S-3 observations through the formal ledger and adapters."""
from collections import Counter
from decimal import Decimal as D
import hashlib
import json

from .ledger import Ledger
from .legacy_adapter import migrate_s3


def _digest(projection):
    normalized = {key: None if value is None else format(D(value).normalize(), "f")
                  for key, value in projection.items()}
    return hashlib.sha256(json.dumps(normalized, sort_keys=True).encode()).hexdigest()


def flatten(countries):
    result = {}
    for country, state in countries.items():
        if state.get("energy") is not None:
            result[country + ".energy"] = D(state["energy"])
        result.update({country + "." + key: D(value) for key, value in state["variables"].items()})
    return result


def replay_s3(data: dict) -> dict:
    """Natural economy and proposals are recorded inputs, not resimulated here.

    Every month is an independent imported S-3 checkpoint; complete order/fill/
    corporate-action journals are retained across these offline import segments.
    This is not a new live-world observation/reconciliation controller.
    """
    counts = Counter()
    failures, windows, journals = [], [], []
    for row in data["months"]:
        before, after = row["before"]["countries"], row["after"]["countries"]
        state = migrate_s3(data["campaign"], 1, before, data["catalog"])
        if flatten(state.project()) != flatten(before):
            failures.append({"month": row["month"], "error": "before_migration_roundtrip"})
        if row.get("quote_publication"):
            state.publish(row["quote_publication"]["wire"])
        for tx in row["transactions"]:
            wire = tx["wire"]
            reference = D(before[str(wire[1])]["variables"][f"ogas_gal_price{wire[3]}"])
            state.apply(tx["request_id"], wire, row["date"], reference_quote=reference)
        actual, expected = flatten(state.project()), flatten(after)
        if set(actual) != set(expected):
            failures.append({"month": row["month"], "error": "projection_key_set",
                             "keys": sorted(set(actual) ^ set(expected))})
        for key in sorted(set(actual) & set(expected)):
            counts["recomputed_keys"] += 1
            if actual[key] != expected[key]:
                failures.append({"month": row["month"], "key": key,
                                 "old": str(expected[key]), "new": str(actual[key])})
        # Migration of any confirmed month-end state is also a no-cash-flow
        # import and roundtrip, independently of that month's transaction list.
        end_state = migrate_s3(data["campaign"], 1, after, data["catalog"])
        if flatten(end_state.project()) != expected:
            failures.append({"month": row["month"], "error": "after_migration_roundtrip"})
        record = state.ledger.to_record()
        if Ledger.from_record(record).to_record() != record:
            failures.append({"month": row["month"], "error": "journal_restore"})
        order_counts = state.ledger.order_counts()
        if any(value > 1 for value in order_counts.values()):
            failures.append({"month": row["month"], "error": "multiple_rule_orders"})
        counts.update({"months": 1, "migration_roundtrips": 2,
                       "orders": len(record["orders"]), "fills": len(record["fills"]),
                       "corporate_actions": len(record["corporate_actions"]),
                       "batches": len(record["batches"]),
                       "dividends": sum(a["kind"] == "dividend" for a in record["corporate_actions"])})
        windows.append({"month": row["month"], "date": row["date"],
                        "before_save_sha256": row["before"]["sha256"], "after_save_sha256": row["after"]["sha256"],
                        "keys": len(actual), "old_projection_sha256": _digest(expected),
                        "new_projection_sha256": _digest(actual), "max_orders_per_country_window": max(order_counts.values(), default=0)})
        journals.append({"month": row["month"], "date": row["date"], "ledger": record})
    return {"pass": not failures, "counts": dict(counts), "failures": failures,
            "windows": windows, "journals": journals}
