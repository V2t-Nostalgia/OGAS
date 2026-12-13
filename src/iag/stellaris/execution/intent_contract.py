"""Immutable intent records and exact, version-independent quote comparisons.

The engine owns date/timeline/window/permission checks; the ledger owns balances,
floors and reservations. Quotes and decision frames are server-authored inputs.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from dataclasses import dataclass

FIXED_SCALE = 100000
_ACTIONS = {"market_buy_resource", "market_sell_resource", "move_fleet"}
_BOUND_FIELDS = (
    "max_debits", "min_credits", "max_monthly_upkeep", "minimum_stocks"
)
_PROPOSAL_FIELDS = {
    "logical_key", "action_type", "action_version", "targets", "amount",
    "bounds", "move", "valid_through_game_day",
}
_CONTEXT_FIELDS = {
    "campaign_id", "timeline_id", "actor_country_id", "controller_country_id",
    "scope_id", "scope_generation", "department", "application_id",
    "decision_id", "plan_id", "task_id", "source_kind", "source_id",
    "decision_game_day", "build_id", "sdk_fingerprint",
}
_SCOPE_FIELDS = (
    "campaign_id", "timeline_id", "controller_country_id", "actor_country_id",
    "scope_id", "scope_generation",
)
_SOURCE_FIELDS = (
    "department", "application_id", "decision_id", "plan_id", "task_id",
    "source_kind", "source_id",
)
_SEMANTIC_FIELDS = ("action_type", "action_version", "targets", "amount", "move")


class IntentError(ValueError):
    def __init__(self, reason: str, detail: str = ""):
        self.reason = reason
        self.detail = detail
        super().__init__(f"{reason}: {detail}" if detail else reason)


def _json(value) -> str:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        allow_nan=False,
    )


def _copy(value):
    if isinstance(value, Mapping):
        if any(not isinstance(key, str) for key in value):
            raise IntentError("invalid_intent", "JSON object keys must be strings")
        return {key: _copy(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_copy(item) for item in value]
    if value is None or type(value) in (str, int, bool, float):
        try:
            _json(value)
        except ValueError as exc:
            raise IntentError("invalid_intent", "non-finite JSON value") from exc
        return value
    raise IntentError("invalid_intent", "non-JSON value")


def _mapping(value, field: str) -> dict:
    if not isinstance(value, Mapping):
        raise IntentError("invalid_intent", f"{field} must be an object")
    return _copy(value)


def _keys(value: dict, allowed: set, field: str, required=()):
    extra, missing = set(value) - allowed, set(required) - set(value)
    if extra or missing:
        raise IntentError(
            "invalid_intent",
            f"{field}: extra={sorted(extra)}, missing={sorted(missing)}",
        )


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise IntentError("invalid_intent", f"{field} must be nonempty text")
    return value


def _integer(value, field: str, minimum=0) -> int:
    if type(value) is not int or value < minimum:
        raise IntentError("invalid_intent", f"{field} must be integer >= {minimum}")
    return value


def _identity(value, field: str):
    if type(value) is int:
        return _integer(value, field)
    return _text(value, field)


def _day(value, field: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}\.[0-9]{2}\.[0-9]{2}", value
    ):
        raise IntentError("invalid_decision_date", field)
    year, month, day = map(int, value.split("."))
    if year < 1 or not 1 <= month <= 12 or not 1 <= day <= 30:
        raise IntentError("invalid_decision_date", field)
    return value


def _day_number(value: str) -> int:
    year, month, day = map(int, value.split("."))
    return year * 360 + (month - 1) * 30 + day - 1


def _add_days(value: str, days: int) -> str:
    year, remainder = divmod(_day_number(value) + days, 360)
    month, day = divmod(remainder, 30)
    if year > 9999:
        raise IntentError("invalid_decision_date", "expiry outside supported year")
    return f"{year:04d}.{month + 1:02d}.{day + 1:02d}"


def _ref(value, field: str) -> dict:
    value = _mapping(value, field)
    _keys(value, {"kind", "id", "generation", "owner_country_id"}, field,
          ("kind", "id", "generation"))
    _text(value["kind"], field + ".kind")
    _identity(value["id"], field + ".id")
    _integer(value["generation"], field + ".generation")
    if "owner_country_id" in value:
        _identity(value["owner_country_id"], field + ".owner_country_id")
    return value


def _amount(value, action: str) -> dict:
    value = _mapping(value, "amount")
    fields = {"lots", "quantity_fixed", "quantity_per_lot_fixed", "scale", "unit"}
    _keys(value, fields, "amount", fields)
    for key in ("lots", "quantity_fixed", "quantity_per_lot_fixed", "scale"):
        _integer(value[key], "amount." + key, 1)
    _text(value["unit"], "amount.unit")
    if value["scale"] != FIXED_SCALE:
        raise IntentError("invalid_intent", "amount.scale must be 100000")
    if value["lots"] * value["quantity_per_lot_fixed"] != value["quantity_fixed"]:
        raise IntentError("invalid_intent", "lots * per-lot quantity differs from total")
    if action == "move_fleet" and value != {
        "lots": 1, "quantity_fixed": FIXED_SCALE,
        "quantity_per_lot_fixed": FIXED_SCALE, "scale": FIXED_SCALE, "unit": "fleet",
    }:
        raise IntentError("invalid_intent", "move amount must be one fleet")
    return value


def _money(value, field: str) -> dict:
    value = _mapping(value, field)
    for currency, amount in value.items():
        _text(currency, field + ".currency")
        _integer(amount, field + "." + currency)
    return value


def _bounds(value) -> dict:
    value = _mapping(value, "bounds")
    _keys(value, set(_BOUND_FIELDS), "bounds")
    return {key: _money(value.get(key, {}), "bounds." + key) for key in _BOUND_FIELDS}


def _proposal(value) -> dict:
    value = _mapping(value, "proposal")
    _keys(value, _PROPOSAL_FIELDS, "proposal",
          ("logical_key", "action_type", "targets", "amount"))
    _identity(value["logical_key"], "logical_key")
    if not isinstance(value["action_type"], str) or value["action_type"] not in _ACTIONS:
        raise IntentError("invalid_intent", "unsupported action_type")
    action = value["action_type"]
    version = _integer(value.get("action_version", 1), "action_version", 1)
    if version != 1:
        raise IntentError("invalid_intent", "unsupported action_version")
    targets = value["targets"]
    if not isinstance(targets, list) or not targets:
        raise IntentError("invalid_intent", "targets must be a nonempty list")
    targets = [_ref(ref, "targets") for ref in targets]
    amount = _amount(value["amount"], action)
    move = None
    if action == "move_fleet":
        if len(targets) != 2 or [ref["kind"] for ref in targets] != ["fleet", "system"]:
            raise IntentError("invalid_intent", "move targets must be fleet, system")
        move = _mapping(value.get("move"), "move")
        _keys(move, {"expected_origin", "replace_existing_order"}, "move",
              ("expected_origin", "replace_existing_order"))
        if move["expected_origin"] is not None:
            move["expected_origin"] = _ref(move["expected_origin"], "move.expected_origin")
            if move["expected_origin"]["kind"] != "system":
                raise IntentError("invalid_intent", "expected_origin must be a system")
        if type(move["replace_existing_order"]) is not bool:
            raise IntentError("invalid_intent", "replace_existing_order must be boolean")
    else:
        if "move" in value and value["move"] is not None:
            raise IntentError("invalid_intent", "market has no move semantics")
        if len(targets) != 1 or targets[0]["kind"] != "resource":
            raise IntentError("invalid_intent", "market target must be one resource")
        if targets[0]["id"] != amount["unit"]:
            raise IntentError("invalid_intent", "market unit must identify target resource")
    result = {
        "logical_key": value["logical_key"], "action_type": action,
        "action_version": version, "targets": targets, "amount": amount,
        "move": move, "bounds": _bounds(value.get("bounds", {})),
    }
    if "valid_through_game_day" in value:
        result["valid_through_game_day"] = _day(
            value["valid_through_game_day"], "valid_through_game_day"
        )
    return result


def _context(value) -> dict:
    value = _mapping(value, "context")
    _keys(value, _CONTEXT_FIELDS, "context", _CONTEXT_FIELDS)
    for key in _CONTEXT_FIELDS - {"plan_id", "decision_game_day", "source_kind"}:
        _identity(value[key], "context." + key)
    if value["plan_id"] is not None:
        _identity(value["plan_id"], "context.plan_id")
    _integer(value["scope_generation"], "context.scope_generation")
    if not isinstance(value["source_kind"], str) or value["source_kind"] not in {
        "player_explicit", "superior_explicit", "department_autonomous"
    }:
        raise IntentError("invalid_intent", "context.source_kind")
    _day(value["decision_game_day"], "context.decision_game_day")
    return value


def _digest(value) -> str:
    return hashlib.sha256(_json(value).encode("utf-8")).hexdigest()


def _semantic(proposal: dict) -> str:
    return _digest({key: proposal[key] for key in _SEMANTIC_FIELDS})


def _quote(value, proposal: dict) -> dict:
    value = _mapping(value, "quote")
    required = {
        "quote_id", "execution_frame_id", "window_id", "game_day", "source",
        "observed_at", "action_type", "semantic_fingerprint", "targets", "amount",
        "money_scale", "debits_fixed", "credits_fixed", "monthly_upkeep_fixed",
        "cost_status", "balances_fixed", "evidence",
    }
    missing = required - set(value)
    if missing:
        raise IntentError("invalid_quote", f"missing {sorted(missing)}")
    for key in ("quote_id", "execution_frame_id", "window_id"):
        _identity(value[key], "quote." + key)
    for key in ("source", "observed_at", "semantic_fingerprint"):
        _text(value[key], "quote." + key)
    _day(value["game_day"], "quote.game_day")
    if value["action_type"] != proposal["action_type"]:
        raise IntentError("action_mismatch")
    if value["semantic_fingerprint"] != _semantic(proposal):
        raise IntentError("semantic_fingerprint_mismatch")
    if not isinstance(value["targets"], list):
        raise IntentError("target_identity_mismatch")
    targets = [_ref(ref, "quote.targets") for ref in value["targets"]]
    if _json(targets) != _json(proposal["targets"]):
        raise IntentError("target_identity_mismatch")
    if _json(_amount(value["amount"], proposal["action_type"])) != _json(proposal["amount"]):
        raise IntentError("amount_mismatch")
    if type(value["money_scale"]) is not int or value["money_scale"] != FIXED_SCALE:
        raise IntentError("money_scale_mismatch")
    evidence = _mapping(value["evidence"], "quote.evidence")
    _text(evidence.get("witness_id"), "quote.evidence.witness_id")
    if not isinstance(value["cost_status"], str) or value["cost_status"] not in {
        "current_engine", "engine_no_cost", "unknown"
    }:
        raise IntentError("invalid_quote", "cost_status")
    if value["balances_fixed"] is not None:
        _money(value["balances_fixed"], "quote.balances_fixed")
    for key in ("debits_fixed", "credits_fixed", "monthly_upkeep_fixed"):
        if value[key] is None and value["cost_status"] == "unknown":
            continue
        _money(value[key], "quote." + key)
    if value["cost_status"] == "engine_no_cost":
        _text(evidence.get("qualification_witness"), "quote.evidence.qualification_witness")
        if any(
            any(amount != 0 for amount in value[key].values())
            for key in ("debits_fixed", "credits_fixed", "monthly_upkeep_fixed")
        ):
            raise IntentError("invalid_quote", "engine_no_cost contains nonzero money")
    return value


def _decision_quote(frame: dict, proposal: dict, origin: dict):
    quotes = frame.get("quotes", [])
    if isinstance(quotes, Mapping):
        candidate = quotes.get(_semantic(proposal))
        candidates = [] if candidate is None else [candidate]
    elif isinstance(quotes, list):
        candidates = quotes
    else:
        raise IntentError("invalid_intent", "decision_frame.quotes must be list or map")
    matches = []
    for candidate in candidates:
        try:
            quote = _quote(candidate, proposal)
        except IntentError:
            continue
        if (
            type(quote["execution_frame_id"]) is type(frame["frame_id"])
            and quote["execution_frame_id"] == frame["frame_id"]
            and quote["game_day"] == frame["game_day"] == origin["decision_game_day"]
            and quote["evidence"].get("frame_sha256") == frame["sha256"]
            and quote["cost_status"] != "unknown"
        ):
            if proposal["action_type"] != "move_fleet":
                flow = quote[
                    "credits_fixed" if proposal["action_type"] == "market_buy_resource"
                    else "debits_fixed"
                ]
                if flow.get(proposal["targets"][0]["id"]) != proposal["amount"]["quantity_fixed"]:
                    continue
            matches.append(quote)
    unique = {_json(quote): quote for quote in matches}
    if len(unique) > 1:
        raise IntentError("ambiguous_decision_quote")
    return next(iter(unique.values()), None)


@dataclass(frozen=True, slots=True)
class FrozenIntent:
    _canonical: str

    def to_dict(self) -> dict:
        """Return an independent copy, including all nested evidence."""
        return json.loads(self._canonical)

    @property
    def intent_id(self):
        return self.to_dict()["intent_id"]

    @property
    def request_id(self):
        return self.to_dict()["request_id"]

    @property
    def logical_key(self):
        return self.to_dict()["logical_key"]

    @property
    def fingerprint(self):
        return self.to_dict()["fingerprint"]

    @property
    def scope_key(self):
        return self.to_dict()["scope_key"]

    @property
    def semantic_fingerprint(self):
        return self.to_dict()["semantic_fingerprint"]


def freeze_intent(
    proposal: Mapping, *, context: Mapping, decision_frame: Mapping
) -> FrozenIntent:
    proposal, origin = _proposal(proposal), _context(context)
    frame = _mapping(decision_frame, "decision_frame")
    for key in ("frame_id", "sha256", "game_day"):
        if key not in frame:
            raise IntentError("invalid_intent", "decision_frame." + key)
    _identity(frame["frame_id"], "decision_frame.frame_id")
    if not isinstance(frame["sha256"], str) or not re.fullmatch(
        r"[0-9a-fA-F]{64}", frame["sha256"]
    ):
        raise IntentError("invalid_intent", "decision_frame.sha256")
    _day(frame["game_day"], "decision_frame.game_day")
    if frame["game_day"] != origin["decision_game_day"]:
        raise IntentError("invalid_decision_date", "frame and context differ")
    expiry = proposal.get("valid_through_game_day")
    if expiry is None:
        expiry = _add_days(
            origin["decision_game_day"],
            30 if proposal["action_type"] == "move_fleet" else 0,
        )
    if _day_number(expiry) < _day_number(origin["decision_game_day"]):
        raise IntentError("intent_expired", "expiry precedes decision day")
    witnessed = _decision_quote(frame, proposal, origin)
    bounds = _copy(proposal["bounds"])
    used_default = False
    if witnessed is not None:
        for bound, money in (
            ("max_debits", "debits_fixed"), ("min_credits", "credits_fixed"),
            ("max_monthly_upkeep", "monthly_upkeep_fixed"),
        ):
            if set(bounds[bound]) - set(witnessed[money]):
                raise IntentError("decision_currency_mismatch", bound)
            for currency, amount in witnessed[money].items():
                if currency not in bounds[bound]:
                    bounds[bound][currency] = amount
                    used_default = True
    explicit = any(proposal["bounds"][key] for key in _BOUND_FIELDS[:3])
    source = (
        "explicit_and_decision_quote" if explicit and used_default
        else "decision_quote" if used_default
        else "explicit" if explicit else "qualification_only"
    )
    action = proposal["action_type"]
    if (
        action == "market_buy_resource" and not bounds["max_debits"]
        or action == "market_sell_resource" and not bounds["min_credits"]
    ):
        raise IntentError("missing_decision_bound")
    scope = {key: origin[key] for key in _SCOPE_FIELDS}
    scope_key = "scope-" + _digest(scope)
    key_parts = {
        "scope_key": scope_key,
        **{key: origin[key] for key in _SOURCE_FIELDS},
        "source_logical_key": proposal["logical_key"],
    }
    key_hash = _digest(key_parts)
    record = {
        **proposal, "logical_key": "logical-" + key_hash,
        "source_logical_key": proposal["logical_key"],
        "intent_id": "intent-" + key_hash, "request_id": "request-" + key_hash,
        "scope_key": scope_key, "semantic_fingerprint": _semantic(proposal),
        "origin": origin, "decision_frame_id": frame["frame_id"],
        "decision_frame_sha256": frame["sha256"],
        "valid_through_game_day": expiry, "bounds": bounds,
        "proposal_bounds": proposal["bounds"], "bound_source": source,
        "decision_quote": witnessed,
    }
    record["fingerprint"] = _digest(record)
    return FrozenIntent(_json(record))


def load_intent(normalized: Mapping) -> FrozenIntent:
    """Revalidate a stored record; this is not a raw-proposal public endpoint."""
    value = _mapping(normalized, "normalized")
    required = {
        "source_logical_key", "proposal_bounds", "origin", "decision_frame_id",
        "decision_frame_sha256", "decision_quote",
    }
    if not required <= value.keys():
        raise IntentError("invalid_stored_intent", "missing normalized provenance")
    proposal = {key: value[key] for key in _PROPOSAL_FIELDS if key in value}
    proposal["logical_key"] = value["source_logical_key"]
    proposal["bounds"] = value["proposal_bounds"]
    origin = value["origin"]
    if not isinstance(origin, Mapping):
        raise IntentError("invalid_stored_intent", "origin")
    frame = {
        "frame_id": value["decision_frame_id"],
        "sha256": value["decision_frame_sha256"],
        "game_day": origin.get("decision_game_day"),
        "quotes": [] if value["decision_quote"] is None else [value["decision_quote"]],
    }
    rebuilt = freeze_intent(proposal, context=origin, decision_frame=frame)
    if _json(value) != _json(rebuilt.to_dict()):
        raise IntentError("invalid_stored_intent", "normalized content or fingerprint differs")
    return rebuilt


def compare_quote(intent: FrozenIntent, quote: Mapping) -> dict:
    """Compare exact terms only; never infer a date/window/permission/budget gate."""
    record = intent.to_dict()
    comparisons = []
    requirements = {}

    def result(ok: bool, status=None, reason="within_bounds"):
        return {
            "ok": ok, "status": status, "reason": reason,
            "comparisons": comparisons, "requirements": requirements.copy(),
        }

    try:
        current = _quote(quote, record)
    except IntentError as exc:
        reason = exc.reason
        if exc.detail:
            reason += ":" + exc.detail
        return result(False, "quote_unavailable", reason)
    if current["cost_status"] == "unknown":
        return result(False, "quote_unavailable", "unknown_cost")
    debits = current["debits_fixed"]
    credits = current["credits_fixed"]
    upkeep = current["monthly_upkeep_fixed"]
    requirements.update(debits)
    bounds = record["bounds"]
    action = record["action_type"]
    if action == "move_fleet" and record["bound_source"] == "qualification_only":
        if current["cost_status"] != "engine_no_cost":
            if any(any(values.values()) for values in (debits, credits, upkeep)):
                return result(False, "missing_decision_bound", "unpriced_move_has_cost")
            return result(False, "quote_unavailable", "no_cost_witness_missing")
        return result(True, reason="witnessed_engine_no_cost")

    expected_debits = set(bounds["max_debits"])
    expected_credits = set(bounds["min_credits"])
    if action != "move_fleet":
        resource = record["targets"][0]["id"]
        flow = credits if action == "market_buy_resource" else debits
        (expected_credits if action == "market_buy_resource" else expected_debits).add(resource)
        actual = flow.get(resource)
        quantity = record["amount"]["quantity_fixed"]
        comparisons.append({
            "field": "resource_quantity", "currency": resource,
            "actual": actual, "bound": quantity, "operator": "==",
            "ok": actual == quantity,
        })
        if actual != quantity:
            return result(False, "quote_unavailable", "resource_quantity_mismatch")
    for field, actual, expected in (
        ("debits_fixed", debits, expected_debits),
        ("credits_fixed", credits, expected_credits),
        ("monthly_upkeep_fixed", upkeep, set(bounds["max_monthly_upkeep"])),
    ):
        if set(actual) != expected:
            comparisons.append({
                "field": field + ".currencies", "actual": sorted(actual),
                "bound": sorted(expected), "operator": "==", "ok": False,
            })
            return result(False, "quote_unavailable", field + "_currency_mismatch")
    for bound, actual, operator in (
        ("max_debits", debits, "<="), ("min_credits", credits, ">="),
        ("max_monthly_upkeep", upkeep, "<="),
    ):
        for currency, limit in sorted(bounds[bound].items()):
            amount = actual[currency]
            comparisons.append({
                "field": bound, "currency": currency,
                "actual": amount, "bound": limit, "operator": operator,
                "ok": amount <= limit if operator == "<=" else amount >= limit,
            })
    if any(not item["ok"] for item in comparisons):
        return result(False, "price_out_of_bounds", "decision_bound_exceeded")
    return result(True)
