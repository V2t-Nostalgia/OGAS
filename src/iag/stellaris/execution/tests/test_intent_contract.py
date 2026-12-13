"""Version-independent contract cases; no game, Native or submit calls."""

import hashlib
import json
from copy import deepcopy
from dataclasses import FrozenInstanceError

import pytest

from iag.stellaris.execution.intent_contract import (
    FIXED_SCALE,
    IntentError,
    compare_quote,
    freeze_intent,
    load_intent,
)


def context(day="2201.01.30"):
    return {
        "campaign_id": "campaign-0", "timeline_id": 0,
        "actor_country_id": 0, "controller_country_id": 0,
        "scope_id": "local_player", "scope_generation": 0,
        "department": "economy", "application_id": "economy-app",
        "decision_id": 0, "plan_id": None, "task_id": 0,
        "source_kind": "player_explicit", "source_id": 0,
        "decision_game_day": day, "build_id": "exact462",
        "sdk_fingerprint": "sdk-0",
    }


def frame(day="2201.01.30"):
    return {"frame_id": 0, "sha256": "a" * 64, "game_day": day, "quotes": []}


def proposal(action="market_buy_resource"):
    value = {
        "logical_key": 0, "action_type": action,
        "targets": [{"kind": "resource", "id": "minerals", "generation": 0}],
        "amount": {
            "lots": 2, "quantity_fixed": 2000000,
            "quantity_per_lot_fixed": 1000000,
            "scale": FIXED_SCALE, "unit": "minerals",
        },
        "bounds": {"max_debits": {"energy": 12300000}},
    }
    if action == "market_sell_resource":
        value["bounds"] = {"min_credits": {"energy": 8900000}}
    elif action == "move_fleet":
        value.update({
            "targets": [
                {"kind": "fleet", "id": 0, "generation": 7, "owner_country_id": 0},
                {"kind": "system", "id": 0, "generation": 0},
            ],
            "amount": {
                "lots": 1, "quantity_fixed": FIXED_SCALE,
                "quantity_per_lot_fixed": FIXED_SCALE,
                "scale": FIXED_SCALE, "unit": "fleet",
            },
            "bounds": {},
            "move": {
                "expected_origin": {"kind": "system", "id": 0, "generation": 0},
                "replace_existing_order": False,
            },
        })
    return value


def freeze(value=None, *, origin=None, decision=None):
    return freeze_intent(
        proposal() if value is None else value,
        context=context() if origin is None else origin,
        decision_frame=frame() if decision is None else decision,
    )


def quote(intent):
    record = intent.to_dict()
    action = record["action_type"]
    debit, credit = {"energy": 12100000}, {"minerals": 2000000}
    status = "current_engine"
    evidence = {"witness_id": "witness-0", "frame_sha256": "a" * 64}
    if action == "market_sell_resource":
        debit, credit = {"minerals": 2000000}, {"energy": 9000000}
    elif action == "move_fleet":
        debit, credit, status = {}, {}, "engine_no_cost"
        evidence["qualification_witness"] = "validate-move-0"
    return {
        "quote_id": "quote-0", "execution_frame_id": 0, "window_id": 0,
        "game_day": record["origin"]["decision_game_day"],
        "source": "injected_engine_fixture", "observed_at": "2026-12-09T00:00:00Z",
        "action_type": action, "semantic_fingerprint": intent.semantic_fingerprint,
        "targets": record["targets"], "amount": record["amount"],
        "money_scale": FIXED_SCALE, "debits_fixed": debit,
        "credits_fixed": credit, "monthly_upkeep_fixed": {},
        "cost_status": status, "balances_fixed": None, "evidence": evidence,
    }


def seen(value=None):
    value = proposal() if value is None else deepcopy(value)
    seed = deepcopy(value)
    if seed["action_type"] == "market_buy_resource":
        seed["bounds"] = {"max_debits": {"energy": 12300000}}
    elif seed["action_type"] == "market_sell_resource":
        seed["bounds"] = {"min_credits": {"energy": 8900000}}
    decision = frame()
    decision["quotes"] = [quote(freeze(seed))]
    return decision


def test_immutable_inputs_nested_evidence_and_fresh_copies():
    value, origin = proposal(), context()
    decision = seen(value)
    intent = freeze(value, origin=origin, decision=decision)
    expected = intent.to_dict()
    value["targets"][0]["generation"] = 900
    value["bounds"]["max_debits"]["energy"] = 1
    origin["task_id"] = "changed"
    decision["quotes"][0]["evidence"]["witness_id"] = "changed"
    mutable = intent.to_dict()
    mutable["decision_quote"]["evidence"]["witness_id"] = "changed-again"
    mutable["origin"]["actor_country_id"] = 12
    mutable["targets"][0]["id"] = "food"
    mutable["bounds"]["minimum_stocks"]["energy"] = 1
    assert intent.to_dict() == expected
    with pytest.raises(FrozenInstanceError):
        intent._canonical = "{}"
    assert load_intent(expected) == intent
    assert hash(load_intent(expected)) == hash(intent)


def test_deterministic_canonical_hash_and_key_with_changed_semantics():
    original = freeze()
    reordered = dict(reversed(list(proposal().items())))
    assert freeze(reordered) == original
    changed = proposal()
    changed["amount"].update(lots=3, quantity_fixed=3000000)
    altered = freeze(changed)
    assert altered.intent_id == original.intent_id
    assert altered.request_id == original.request_id
    assert altered.logical_key == original.logical_key
    assert altered.fingerprint != original.fingerprint
    assert altered.semantic_fingerprint != original.semantic_fingerprint
    record = original.to_dict()
    fingerprint = record.pop("fingerprint")
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    assert fingerprint == hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@pytest.mark.parametrize("change", ["bound", "expiry", "frame", "quote"])
def test_changed_terms_or_provenance_keep_ids_but_change_fingerprint(change):
    value, decision = proposal(), frame()
    original = freeze(value, decision=decision)
    if change == "bound":
        value["bounds"]["max_debits"]["energy"] += 1
    elif change == "expiry":
        value["valid_through_game_day"] = "2201.02.01"
    elif change == "frame":
        decision["frame_id"] = "other-frame"
    else:
        decision = seen(value)
    changed = freeze(value, decision=decision)
    assert changed.intent_id == original.intent_id
    assert changed.request_id == original.request_id
    assert changed.semantic_fingerprint == original.semantic_fingerprint
    assert changed.fingerprint != original.fingerprint


@pytest.mark.parametrize("key", [
    "source_id", "source_kind", "task_id", "decision_id", "plan_id",
    "department", "application_id",
])
def test_independent_sources_share_budget_scope_but_not_intent_ids(key):
    origin = context()
    origin[key] = "superior_explicit" if key == "source_kind" else "independent"
    left, right = freeze(), freeze(origin=origin)
    assert left.intent_id != right.intent_id
    assert left.request_id != right.request_id
    assert left.logical_key != right.logical_key
    assert left.scope_key == right.scope_key


@pytest.mark.parametrize("key", [
    "campaign_id", "timeline_id", "actor_country_id", "controller_country_id",
    "scope_id", "scope_generation",
])
def test_budget_scope_partitions_exact_execution_identity(key):
    origin = context()
    origin[key] = 1
    assert freeze(origin=origin).scope_key != freeze().scope_key


def test_two_independently_authorized_identical_trades_are_not_deduplicated():
    value = proposal()
    value["logical_key"] = "second-source-task"
    first, second = freeze(), freeze(value)
    assert first.semantic_fingerprint == second.semantic_fingerprint
    assert first.intent_id != second.intent_id


def test_all_origin_and_frame_fields_and_zero_ids_are_retained():
    origin, decision = context(), frame()
    origin["plan_id"] = 0
    intent = freeze(proposal("move_fleet"), origin=origin, decision=decision)
    record = intent.to_dict()
    assert record["origin"] == origin
    assert record["source_logical_key"] == 0
    assert record["decision_frame_id"] == 0
    assert record["decision_frame_sha256"] == decision["sha256"]
    assert record["targets"][0] == {
        "kind": "fleet", "id": 0, "generation": 7, "owner_country_id": 0,
    }
    assert record["move"]["expected_origin"]["id"] == 0
    assert compare_quote(intent, quote(intent))["ok"]


@pytest.mark.parametrize("field", [
    "logical_key", "actor_country_id", "id", "generation", "owner_country_id",
])
def test_false_is_never_accepted_as_zero_identity(field):
    value, origin = proposal("move_fleet"), context()
    if field == "logical_key":
        value[field] = False
    elif field == "actor_country_id":
        origin[field] = False
    else:
        value["targets"][0][field] = False
    with pytest.raises(IntentError):
        freeze(value, origin=origin)


@pytest.mark.parametrize("field", [
    "context", "origin", "decision_frame", "decision_frame_id", "decision_quote",
    "reference_price", "reference_quote", "actor_country_id", "source_id",
    "intent_id", "request_id", "bound_source", "semantic_fingerprint",
])
def test_proposal_cannot_spoof_platform_context_or_reference(field):
    value = proposal()
    value[field] = 0
    with pytest.raises(IntentError, match="extra="):
        freeze(value)


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource"])
def test_defaults_require_actual_seen_witness_and_record_exact_quote(action):
    value = proposal(action)
    value.pop("bounds")
    decision = seen(value)
    intent = freeze(value, decision=decision)
    record = intent.to_dict()
    assert record["bound_source"] == "decision_quote"
    assert record["decision_quote"] == decision["quotes"][0]
    assert record["bounds"]["max_debits"] == decision["quotes"][0]["debits_fixed"]
    assert record["bounds"]["min_credits"] == decision["quotes"][0]["credits_fixed"]
    assert load_intent(record) == intent
    assert compare_quote(intent, quote(intent))["ok"]
    with pytest.raises(IntentError) as error:
        freeze(value)
    assert error.value.reason == "missing_decision_bound"


@pytest.mark.parametrize("field", [
    "execution_frame_id", "hash", "game_day", "action_type", "semantic_fingerprint",
    "targets", "amount", "source", "observed_at", "evidence", "cost_status",
    "outgoing_quantity", "money_scale",
])
def test_mismatched_or_unproven_default_is_unavailable(field):
    value = proposal("market_sell_resource")
    value["bounds"] = {}
    decision = seen(value)
    witness = decision["quotes"][0]
    if field == "hash":
        witness["evidence"]["frame_sha256"] = "b" * 64
    elif field == "targets":
        witness["targets"][0]["generation"] += 1
    elif field == "amount":
        witness["amount"].update(lots=1, quantity_fixed=1000000)
    elif field == "game_day":
        witness[field] = "2201.02.01"
    elif field == "action_type":
        witness[field] = "market_buy_resource"
    elif field == "evidence":
        witness[field] = {}
    elif field == "cost_status":
        witness[field] = "unknown"
    elif field == "outgoing_quantity":
        witness["debits_fixed"]["minerals"] -= 1
    elif field == "money_scale":
        witness[field] = 1000
    else:
        witness[field] = "wrong" if field in {"execution_frame_id", "semantic_fingerprint"} else ""
    with pytest.raises(IntentError) as error:
        freeze(value, decision=decision)
    assert error.value.reason == "missing_decision_bound"


def test_frame_quotes_can_be_keyed_only_by_actual_semantic_fingerprint():
    value = proposal()
    value["bounds"] = {}
    decision = seen(value)
    witness = decision["quotes"][0]
    decision["quotes"] = {witness["semantic_fingerprint"]: witness}
    assert freeze(value, decision=decision).to_dict()["bound_source"] == "decision_quote"
    decision["quotes"] = {"unrelated-key": witness}
    with pytest.raises(IntentError, match="missing_decision_bound"):
        freeze(value, decision=decision)


def test_conflicting_matching_seen_quotes_are_not_arbitrarily_selected():
    decision = seen()
    other = deepcopy(decision["quotes"][0])
    other["debits_fixed"]["energy"] += 1
    decision["quotes"].append(other)
    with pytest.raises(IntentError, match="ambiguous_decision_quote"):
        freeze(decision=decision)


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource"])
def test_explicit_bound_substitutes_missing_reference(action):
    intent = freeze(proposal(action))
    assert intent.to_dict()["bound_source"] == "explicit"
    assert intent.to_dict()["decision_quote"] is None
    assert compare_quote(intent, quote(intent))["ok"]
    assert load_intent(intent.to_dict()) == intent


def test_explicit_and_default_axes_record_both_sources_and_all_currencies():
    decision = seen()
    decision["quotes"][0]["debits_fixed"]["unity"] = 500000
    decision["quotes"][0]["monthly_upkeep_fixed"] = {"energy": 1}
    record = freeze(decision=decision).to_dict()
    assert record["bound_source"] == "explicit_and_decision_quote"
    assert record["bounds"]["max_debits"] == {"energy": 12300000, "unity": 500000}
    assert record["bounds"]["max_monthly_upkeep"] == {"energy": 1}
    assert record["proposal_bounds"]["max_debits"] == {"energy": 12300000}


def test_explicit_other_currency_cannot_replace_seen_currency():
    value, decision = proposal(), seen()
    value["bounds"]["max_debits"] = {"unity": 1000000}
    with pytest.raises(IntentError, match="decision_currency_mismatch"):
        freeze(value, decision=decision)


def test_market_expiry_is_inclusive_decision_day_and_explicit_day_is_retained():
    assert freeze().to_dict()["valid_through_game_day"] == "2201.01.30"
    value = proposal()
    value["valid_through_game_day"] = "2201.01.30"
    assert freeze(value).to_dict()["valid_through_game_day"] == "2201.01.30"
    value["valid_through_game_day"] = "2201.02.01"
    assert freeze(value).to_dict()["valid_through_game_day"] == "2201.02.01"
    value["valid_through_game_day"] = "2201.01.29"
    with pytest.raises(IntentError, match="intent_expired"):
        freeze(value)


@pytest.mark.parametrize("start,expiry", [
    ("2201.01.30", "2201.02.30"), ("2201.02.30", "2201.03.30"),
    ("2201.12.30", "2202.01.30"), ("2201.12.01", "2202.01.01"),
])
def test_move_expiry_is_30_stellaris_days(start, expiry):
    intent = freeze(proposal("move_fleet"), origin=context(start), decision=frame(start))
    assert intent.to_dict()["valid_through_game_day"] == expiry


@pytest.mark.parametrize("day", [None, "", "2201.01.31", "2201.13.01", 0, False])
def test_missing_or_invalid_trusted_date_never_creates_executable_intent(day):
    with pytest.raises(IntentError):
        freeze(origin=context(day), decision=frame(day))


def test_frame_and_context_date_must_match():
    with pytest.raises(IntentError, match="invalid_decision_date"):
        freeze(decision=frame("2201.02.01"))


@pytest.mark.parametrize("price,ok", [(12300001, False), (12300000, True), (12100000, True), (0, True)])
def test_buy_compares_whole_actual_debit(price, ok):
    intent = freeze()
    current = quote(intent)
    current["debits_fixed"]["energy"] = price
    current["per_lot_price_fixed"] = 1  # Not the whole actual debit.
    result = compare_quote(intent, current)
    assert result["ok"] is ok
    assert result["status"] == (None if ok else "price_out_of_bounds")
    assert result["requirements"] == {"energy": price}


@pytest.mark.parametrize("actual,ok", [(8899999, False), (8900000, True), (8900001, True)])
def test_sell_uses_actual_engine_truncated_credit_not_exact_proceeds(actual, ok):
    intent = freeze(proposal("market_sell_resource"))
    current = quote(intent)
    current["credits_fixed"]["energy"] = actual
    current["exact_pre_truncation_credit_fixed"] = 8999999
    result = compare_quote(intent, current)
    assert result["ok"] is ok
    assert result["requirements"] == {"minerals": 2000000}


def test_default_sell_floor_is_actual_credit_and_accepts_higher_credit():
    value = proposal("market_sell_resource")
    value["bounds"] = {}
    decision = seen(value)
    decision["quotes"][0]["credits_fixed"]["energy"] = 8900000
    decision["quotes"][0]["exact_pre_truncation_credit_fixed"] = 8999999
    intent = freeze(value, decision=decision)
    assert intent.to_dict()["bounds"]["min_credits"]["energy"] == 8900000
    assert compare_quote(intent, quote(intent))["ok"]


@pytest.mark.parametrize("action", ["market_buy_resource", "market_sell_resource"])
@pytest.mark.parametrize("difference", [-1, 1])
def test_resource_flow_quantity_must_be_exact_even_at_beneficial_price(action, difference):
    intent = freeze(proposal(action))
    current = quote(intent)
    field = "credits_fixed" if action == "market_buy_resource" else "debits_fixed"
    current[field]["minerals"] += difference
    result = compare_quote(intent, current)
    assert not result["ok"]
    assert result["reason"] == "resource_quantity_mismatch"


@pytest.mark.parametrize("field,value", [
    ("lots", 1), ("quantity_fixed", 1000000), ("quantity_per_lot_fixed", 2000000),
    ("unit", "food"), ("scale", 1000),
])
def test_current_amount_cannot_change_units_lots_total_per_lot_or_scale(field, value):
    intent = freeze()
    current = quote(intent)
    current["amount"][field] = value
    assert not compare_quote(intent, current)["ok"]


def test_lots_and_per_lot_cannot_change_even_with_same_total():
    intent = freeze()
    current = quote(intent)
    current["amount"].update(lots=1, quantity_per_lot_fixed=2000000)
    assert compare_quote(intent, current)["reason"] == "amount_mismatch"


@pytest.mark.parametrize("field", ["debits_fixed", "credits_fixed", "monthly_upkeep_fixed"])
@pytest.mark.parametrize("change", ["add", "remove", "replace"])
def test_currency_sets_are_locked_in_every_axis(field, change):
    value = proposal()
    value["bounds"]["max_monthly_upkeep"] = {"energy": 1}
    intent = freeze(value)
    current = quote(intent)
    current["monthly_upkeep_fixed"] = {"energy": 0}
    if change == "add":
        current[field]["unity"] = 0
    elif change == "remove":
        current[field] = {}
    else:
        current[field] = {"unity": 0}
    assert not compare_quote(intent, current)["ok"]


def test_multicurrency_limits_and_reservations_do_not_net_credits_or_cheaper_axes():
    value = proposal()
    value["bounds"] = {
        "max_debits": {"energy": 12300000, "unity": 100000},
        "min_credits": {"energy": 5000000},
    }
    intent = freeze(value)
    current = quote(intent)
    current["debits_fixed"] = {"energy": 1, "unity": 100001}
    current["credits_fixed"]["energy"] = 999999999
    result = compare_quote(intent, current)
    assert result["status"] == "price_out_of_bounds"
    assert result["requirements"] == {"energy": 1, "unity": 100001}
    assert any(item["currency"] == "unity" and not item["ok"] for item in result["comparisons"])


def test_credit_floors_are_individual_even_when_another_currency_improves():
    value = proposal("market_sell_resource")
    value["bounds"]["min_credits"]["unity"] = 100000
    intent = freeze(value)
    current = quote(intent)
    current["credits_fixed"] = {"energy": 999999999, "unity": 99999}
    assert compare_quote(intent, current)["status"] == "price_out_of_bounds"


def test_upkeep_each_currency_and_stock_floors_survive_for_ledger():
    value = proposal()
    value["bounds"].update(
        max_monthly_upkeep={"energy": 10, "unity": 20},
        minimum_stocks={"energy": 0, "minerals": 500000, "influence": 1},
    )
    intent = freeze(value)
    assert load_intent(intent.to_dict()) == intent
    assert intent.to_dict()["bounds"]["minimum_stocks"] == value["bounds"]["minimum_stocks"]
    current = quote(intent)
    current["monthly_upkeep_fixed"] = {"energy": 0, "unity": 21}
    assert compare_quote(intent, current)["status"] == "price_out_of_bounds"
    current["monthly_upkeep_fixed"]["unity"] = 20
    current["balances_fixed"] = None  # Ledger, not the pure comparator, owns floors.
    assert compare_quote(intent, current)["ok"]


@pytest.mark.parametrize("bad", [True, False, 1.0, "1", None, -1])
@pytest.mark.parametrize("field", [
    "max_debits", "min_credits", "max_monthly_upkeep", "minimum_stocks",
])
def test_bound_values_are_strict_nonnegative_fixed_integers(bad, field):
    value = proposal()
    value["bounds"][field] = {"energy": bad}
    with pytest.raises(IntentError):
        freeze(value)


@pytest.mark.parametrize("bad", [True, False, 1.0, "1", None, -1])
@pytest.mark.parametrize("field", [
    "debits_fixed", "credits_fixed", "monthly_upkeep_fixed", "balances_fixed",
])
def test_quote_money_rejects_coercion(bad, field):
    intent = freeze()
    current = quote(intent)
    current[field] = {"energy": bad}
    assert compare_quote(intent, current)["status"] == "quote_unavailable"


@pytest.mark.parametrize("field", ["lots", "quantity_fixed", "quantity_per_lot_fixed", "scale"])
@pytest.mark.parametrize("bad", [True, 1.0, "1"])
def test_amounts_never_coerce_in_proposals(field, bad):
    value = proposal()
    value["amount"][field] = bad
    with pytest.raises(IntentError):
        freeze(value)


def test_large_fixed_integers_compare_exactly_without_float_rounding():
    value = proposal()
    value["bounds"]["max_debits"]["energy"] = 2**60
    intent = freeze(value)
    current = quote(intent)
    current["debits_fixed"]["energy"] = 2**60 + 1
    assert compare_quote(intent, current)["status"] == "price_out_of_bounds"
    current["debits_fixed"]["energy"] = 2**60
    assert compare_quote(intent, current)["ok"]


def test_known_zero_is_preserved_but_unknown_never_becomes_zero():
    value = proposal()
    value["bounds"]["max_debits"]["energy"] = 0
    intent = freeze(value)
    current = quote(intent)
    current["debits_fixed"] = {"energy": 0}
    assert compare_quote(intent, current)["ok"]
    assert intent.to_dict()["bounds"]["max_debits"]["energy"] == 0
    current["debits_fixed"] = None
    assert compare_quote(intent, current)["status"] == "quote_unavailable"
    current["cost_status"] = "unknown"
    assert compare_quote(intent, current)["reason"] == "unknown_cost"


@pytest.mark.parametrize("mutation", ["action", "semantic", "generation", "owner", "id", "money_scale"])
def test_current_quote_must_bind_exact_semantics_and_full_target_identity(mutation):
    intent = freeze(proposal("move_fleet"))
    current = quote(intent)
    if mutation == "action":
        current["action_type"] = "market_buy_resource"
    elif mutation == "semantic":
        current["semantic_fingerprint"] = "wrong"
    elif mutation == "money_scale":
        current[mutation] = 1000
    elif mutation == "owner":
        current["targets"][0]["owner_country_id"] = 1
    else:
        current["targets"][0][mutation] += 1
    assert compare_quote(intent, current)["status"] == "quote_unavailable"


def test_same_display_name_is_irrelevant_and_cannot_collapse_entity_identity():
    # Two UI entries both called 'Sol'; only the full system reference is used.
    first_value, second_value = proposal("move_fleet"), proposal("move_fleet")
    second_value["targets"][1]["id"] = 1
    first, second = freeze(first_value), freeze(second_value)
    assert first.intent_id == second.intent_id
    assert first.semantic_fingerprint != second.semantic_fingerprint
    assert not compare_quote(first, quote(second))["ok"]
    first_value["targets"][1]["name"] = "Sol"
    with pytest.raises(IntentError, match="extra="):
        freeze(first_value)


def test_move_order_and_expected_origin_are_semantic_and_keep_full_references():
    first_value, second_value = proposal("move_fleet"), proposal("move_fleet")
    second_value["move"]["replace_existing_order"] = True
    assert freeze(first_value).semantic_fingerprint != freeze(second_value).semantic_fingerprint
    second_value["move"]["expected_origin"]["generation"] += 1
    assert freeze(first_value).fingerprint != freeze(second_value).fingerprint


def test_unpriced_move_is_qualification_only_and_needs_current_no_cost_proof():
    intent = freeze(proposal("move_fleet"))
    assert intent.to_dict()["bound_source"] == "qualification_only"
    assert intent.to_dict()["decision_quote"] is None
    current = quote(intent)
    assert compare_quote(intent, current)["ok"]
    current["cost_status"] = "current_engine"
    assert compare_quote(intent, current)["status"] == "quote_unavailable"
    current["debits_fixed"] = {"energy": 1}
    assert compare_quote(intent, current)["status"] == "missing_decision_bound"
    current["cost_status"] = "unknown"
    current["debits_fixed"] = None
    assert compare_quote(intent, current)["status"] == "quote_unavailable"


def test_seen_no_cost_witness_cannot_replace_current_move_qualification():
    value = proposal("move_fleet")
    intent = freeze(value, decision=seen(value))
    assert intent.to_dict()["bound_source"] == "qualification_only"
    assert load_intent(intent.to_dict()) == intent
    current = quote(intent)
    current["evidence"].pop("qualification_witness")
    assert compare_quote(intent, current)["status"] == "quote_unavailable"


@pytest.mark.parametrize("field", ["debits_fixed", "credits_fixed", "monthly_upkeep_fixed"])
def test_engine_no_cost_cannot_hide_positive_money(field):
    intent = freeze(proposal("move_fleet"))
    current = quote(intent)
    current[field] = {"energy": 1}
    assert compare_quote(intent, current)["status"] == "quote_unavailable"


def test_explicitly_priced_move_and_upkeep_must_stay_within_bounds():
    value = proposal("move_fleet")
    value["bounds"] = {"max_debits": {"energy": 10}, "max_monthly_upkeep": {"unity": 2}}
    intent = freeze(value)
    current = quote(intent)
    current.update(cost_status="current_engine", debits_fixed={"energy": 10}, monthly_upkeep_fixed={"unity": 2})
    assert compare_quote(intent, current)["ok"]
    current["monthly_upkeep_fixed"]["unity"] = 3
    assert compare_quote(intent, current)["status"] == "price_out_of_bounds"


@pytest.mark.parametrize("field", [
    "fingerprint", "intent_id", "request_id", "logical_key", "scope_key",
    "semantic_fingerprint", "bound_source", "bounds", "origin", "decision_frame_sha256",
])
def test_load_revalidates_stored_hashes_terms_and_provenance(field):
    record = freeze().to_dict()
    if field == "bounds":
        record[field]["max_debits"]["energy"] += 1
    elif field == "origin":
        record[field]["source_id"] = 1
    elif field == "decision_frame_sha256":
        record[field] = "b" * 64
    else:
        record[field] = "tampered"
    with pytest.raises(IntentError):
        load_intent(record)


def test_comparator_leaves_inputs_unchanged_and_returns_fresh_results():
    intent = freeze()
    current = quote(intent)
    before = deepcopy(current)
    result = compare_quote(intent, current)
    result["requirements"]["energy"] = 1
    result["comparisons"][0]["actual"] = 0
    assert current == before
    assert compare_quote(intent, current)["requirements"] == {"energy": 12100000}


def test_comparison_does_not_claim_engine_date_window_or_budget_validation():
    intent = freeze()
    current = quote(intent)
    current.update(game_day="2202.01.01", window_id="new-window", execution_frame_id="new-frame")
    current["balances_fixed"] = {"energy": 0}
    assert compare_quote(intent, current)["ok"]
