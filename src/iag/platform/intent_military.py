"""Military quotes composed with the shared intent executor; no Native writes.

Callbacks are trusted platform composition, never model/client-provided facts.
The existing MovementPort keeps Native qualification and offer identity. Current
full references/order and no-cost witnesses need qualified runtime readers; the
Windows 4.6.2 exporter is not supplied here. Historical world fields are not used
as current facts. Retry, budget and idempotency belong to IntentExecutor alone.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Mapping
from copy import deepcopy
from datetime import UTC, datetime

from iag.military.broker import MovementPort, NativeBrokerAdapter
from iag.military.errors import AuthorityError
from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.intent_contract import FIXED_SCALE, IntentError
from iag.stellaris.execution.intent_execution import IntentExecutor
from iag.stellaris.execution.intent_ports import (
    ProductionClosedPort,
    ReadOnlyQuote,
    rejection,
)


def _same(left, right):
    return json.dumps(left, sort_keys=True) == json.dumps(right, sort_keys=True)


def _unknown(reason):
    return rejection("quote_unavailable", reason)


def _qualified_facts(facts, window):
    return (
        isinstance(facts, Mapping)
        and facts.get("source") == "native_runtime"
        and isinstance(facts.get("witness_id"), str)
        and bool(facts["witness_id"])
        and isinstance(facts.get("execution_frame_id"), str)
        and bool(facts["execution_frame_id"])
        and facts.get("game_day") == window["game_day"]
    )


def _reference_difference(expected, actual):
    if not isinstance(actual, Mapping):
        return _unknown("current_target_reference_unavailable")
    for key in ("kind", "id", "generation", "owner_country_id"):
        if key not in expected:
            continue
        if actual.get(key) is None:
            return _unknown("current_target_reference_unavailable")
        if not _same(expected[key], actual[key]):
            if key == "owner_country_id":
                return rejection("ownership_changed", "move_target_owner_changed")
            return rejection("target_gone", "move_target_" + key + "_changed")
    return None


def _full_order(order):
    targets, amount = order.get("targets"), order.get("amount")
    return (
        isinstance(targets, list)
        and bool(targets)
        and all(
            isinstance(ref, Mapping)
            and isinstance(ref.get("kind"), str)
            and type(ref.get("id")) is int
            and type(ref.get("generation")) is int
            for ref in targets
        )
        and isinstance(amount, Mapping)
        and isinstance(amount.get("unit"), str)
        and all(
            type(amount.get(key)) is int and amount[key] > 0
            for key in ("lots", "quantity_fixed", "quantity_per_lot_fixed", "scale")
        )
    )


def _facts_result(intent, window, facts):
    """Explicit negative facts reject; absence of a witness remains unknown."""
    if not _qualified_facts(facts, window):
        return _unknown("current_fleet_facts_unavailable")
    if facts.get("fleet_exists") is False:
        return rejection("target_gone", "current_fleet_gone")
    targets = facts.get("targets")
    if not isinstance(targets, list) or len(targets) != 2:
        return _unknown("current_target_references_unavailable")
    # A known changed owner is meaningful even if the remaining fields are absent.
    fleet = targets[0]
    if (
        isinstance(fleet, Mapping)
        and fleet.get("kind") == "fleet"
        and _same(fleet.get("id"), intent["targets"][0]["id"])
        and (
            fleet.get("generation") is None
            or _same(fleet["generation"], intent["targets"][0]["generation"])
        )
        and type(fleet.get("owner_country_id")) is int
        and fleet["owner_country_id"] != intent["origin"]["actor_country_id"]
    ):
        return rejection("ownership_changed", "current_fleet_owner_changed")
    for expected, actual in zip(intent["targets"], targets, strict=True):
        denied = _reference_difference(expected, actual)
        if denied is not None:
            return denied
    if (
        facts.get("fleet_exists") is not True
        or type(fleet.get("owner_country_id")) is not int
    ):
        return _unknown("current_fleet_owner_or_existence_unavailable")
    expected_origin = intent["move"]["expected_origin"]
    if expected_origin is not None:
        current_origin = facts.get("current_origin")
        denied = _reference_difference(expected_origin, current_origin)
        if denied is not None:
            if denied["status"] == "quote_unavailable":
                return _unknown("current_origin_unavailable")
            return rejection("route_invalid", "expected_origin_changed")
    order = facts.get("current_order")
    if not isinstance(order, Mapping) or order.get("state") not in {
        "idle",
        "moving",
        "other",
    }:
        return _unknown("current_order_unavailable")
    if order["state"] == "idle":
        return None
    if not _full_order(order):
        return _unknown("current_order_unavailable")
    if (
        order["state"] == "moving"
        and _same(order["targets"], intent["targets"])
        and _same(order["amount"], intent["amount"])
    ):
        evidence = {
            "source": "native_runtime",
            "witness_id": facts["witness_id"],
            "execution_frame_id": facts["execution_frame_id"],
            "game_day": facts["game_day"],
            "current_order": deepcopy(dict(order)),
        }
        if facts.get("existing_request_id") is not None:
            evidence["existing_request_id"] = facts["existing_request_id"]
        return rejection("already_in_effect", "already_en_route", evidence=evidence)
    if not intent["move"]["replace_existing_order"]:
        return rejection("existing_order_conflict", "different_current_order")
    return None


def _no_cost_witness(witness, intent, window, facts, offer):
    if not _qualified_facts(witness, window) or not _qualified_facts(facts, window):
        return False
    return (
        witness["execution_frame_id"] == facts["execution_frame_id"]
        and witness.get("candidate_id") == offer.action.candidate.candidate_id
        and _same(witness.get("targets"), intent["targets"])
        and _same(witness.get("amount"), intent["amount"])
        and witness.get("cost_status") == "engine_no_cost"
        and all(
            isinstance(witness.get(key), dict)
            and all(
                isinstance(currency, str)
                and currency
                and type(value) is int
                and value == 0
                for currency, value in witness[key].items()
            )
            for key in ("debits_fixed", "credits_fixed", "monthly_upkeep_fixed")
        )
    )


def make_military_intent_port(
    movement_port: MovementPort,
    *,
    open_window,
    check_window,
    close_window,
    current_world,
    current_authority,
    read_current=None,
    read_no_cost=None,
    monotonic=time.monotonic,
) -> ProductionClosedPort:
    """Borrow an existing window; wrap MovementPort.quote, never its submit.

    Window callbacks take (intent[, window]); check returns None or a common
    rejection and must revalidate binding/gates/permit/build/visibility. The
    world/authority/current-fact readers take (intent, window). read_current
    returns None or {source:native_runtime,witness_id,execution_frame_id,game_day,
    fleet_exists,targets:[full fleet ref,full system ref],current_origin:ref,
    current_order:{state:idle|moving|other,targets,amount},existing_request_id?}.
    Missing order never means idle. read_no_cost(intent,window,CurrentMoveOffer)
    returns an actual qualified witness with the same frame, targets, amount,
    candidate_id, cost_status=engine_no_cost and explicit zero fixed money maps.
    These callbacks must not return historical/saved values as current facts.
    """

    def current(intent, window):
        denied = check_window(deepcopy(intent), deepcopy(window))
        if denied is not None:
            return denied, None, None
        if monotonic() >= window["deadline_monotonic"]:
            return (
                rejection("window_unavailable", "window_deadline_expired"),
                None,
                None,
            )
        world = current_world(deepcopy(intent), deepcopy(window))
        authority = current_authority(deepcopy(intent), deepcopy(window))
        origin = intent["origin"]
        if (
            world.session_id != origin["campaign_id"]
            or world.country_id != origin["actor_country_id"]
            or authority.application_id != origin["application_id"]
        ):
            return rejection("scope_denied", "military_identity_changed"), None, None
        try:
            NativeBrokerAdapter._authority(
                authority,
                action_type="move_fleet",
                risk=ActionRisk.STATE_CHANGE,
                world=world,
            )
        except AuthorityError:
            return rejection("scope_denied", "action_authority_revoked"), None, None
        return None, world, authority

    def facts_now(intent, window):
        return (
            deepcopy(read_current(deepcopy(intent), deepcopy(window)))
            if read_current
            else None
        )

    def borrow(intent):
        if intent["action_type"] != "move_fleet" or any(
            type(ref["id"]) is not int for ref in intent["targets"]
        ):
            raise IntentError("quote_unavailable", "unsupported_move_semantics")
        window = deepcopy(dict(open_window(deepcopy(intent))))
        try:
            denied, _, _ = current(intent, window)
            if denied is not None:
                raise IntentError(denied["status"], denied["reason"])
        except Exception:
            close_window(deepcopy(window))
            raise
        return window

    def quote_current(intent, window, *, attempt_id, deadline):
        denied, world, authority = current(intent, window)
        if denied is not None:
            return denied
        facts = facts_now(intent, window)
        fact_result = _facts_result(intent, window, facts)
        if fact_result is not None and fact_result["status"] != "quote_unavailable":
            return fact_result
        if monotonic() >= deadline:
            return rejection("window_unavailable", "quote_deadline_expired")
        try:
            qualification = movement_port.quote(
                world,
                fleet_id=intent["targets"][0]["id"],
                destination_system_id=intent["targets"][1]["id"],
                authority=authority,
            )
        except (AuthorityError, SessionWriteDenied):
            return rejection("scope_denied", "military_quote_authority_denied")
        denied, _, after_authority = current(intent, window)
        if denied is not None:
            return denied
        if after_authority != authority:
            return rejection("scope_denied", "military_authority_changed")
        if qualification.status != "qualified" or qualification.offer is None:
            status = (
                "route_invalid"
                if qualification.status == "rejected"
                else "quote_unavailable"
            )
            return rejection(status, qualification.reason)
        offer = qualification.offer
        action = offer.action
        if (
            action.action_type != "move_fleet"
            or action.action_version != 1
            or action.application_id != authority.application_id
            or action.target.model_dump(mode="json")
            != {
                "fleet_id": intent["targets"][0]["id"],
                "destination_system_id": intent["targets"][1]["id"],
            }
            or action.authority != authority
            or offer.authority != authority
            or offer.observation != NativeBrokerAdapter.source_snapshot(world)
            or action.source_snapshot.campaign_id != world.session_id
            or action.source_snapshot.source_kind != "native_state"
            or offer.evidence.get("native_is_valid") is not True
            or offer.evidence.get("submitted") is not False
        ):
            return _unknown("current_move_offer_binding_mismatch")
        witness = (
            read_no_cost(deepcopy(intent), deepcopy(window), offer)
            if read_no_cost
            else None
        )
        after = facts_now(intent, window)
        after_result = _facts_result(intent, window, after)
        if after_result is not None and after_result["status"] != "quote_unavailable":
            return after_result
        if (
            _qualified_facts(facts, window)
            and _qualified_facts(after, window)
            and facts["execution_frame_id"] != after["execution_frame_id"]
        ):
            return rejection("refreshable", "quote_expired")
        facts, fact_result = after, after_result
        known_free = fact_result is None and _no_cost_witness(
            witness, intent, window, facts, offer
        )
        # Unknown refs remain empty; no generation/owner is copied from intent.
        targets = (
            [
                {key: actual[key] for key in expected}
                for expected, actual in zip(
                    intent["targets"], facts["targets"], strict=True
                )
            ]
            if fact_result is None
            else []
        )
        evidence = {
            "witness_id": action.candidate.candidate_id,
            "native_is_valid": True,
            "submitted": False,
            "candidate_id": action.candidate.candidate_id,
            "offer_id": offer.instance_id,
            "native_source": action.source_snapshot.model_dump(mode="json"),
            "observation_source": offer.observation.model_dump(mode="json"),
            "current_facts_status": "current_engine"
            if fact_result is None
            else "unknown",
            "current_facts_reason": None
            if fact_result is None
            else fact_result["reason"],
            "fact_witness_id": facts["witness_id"]
            if _qualified_facts(facts, window)
            else None,
            "current_order": deepcopy(facts["current_order"])
            if fact_result is None
            else None,
            "cost_status": "engine_no_cost" if known_free else "unknown",
        }
        if known_free:
            evidence["qualification_witness"] = witness["witness_id"]
        quote = {
            "quote_id": uuid.uuid4().hex,
            "execution_frame_id": facts["execution_frame_id"]
            if _qualified_facts(facts, window)
            else attempt_id,
            "window_id": window["window_id"],
            "game_day": window["game_day"],
            "build_id": window["build_id"],
            "sdk_fingerprint": window["sdk_fingerprint"],
            "source": "current_native_move_qualification",
            "observed_at": datetime.now(UTC).isoformat(),
            "action_type": "move_fleet",
            "semantic_fingerprint": intent["semantic_fingerprint"],
            "targets": targets,
            "amount": deepcopy(intent["amount"]),
            "money_scale": FIXED_SCALE,
            "debits_fixed": deepcopy(witness["debits_fixed"]) if known_free else None,
            "credits_fixed": deepcopy(witness["credits_fixed"]) if known_free else None,
            "monthly_upkeep_fixed": deepcopy(witness["monthly_upkeep_fixed"])
            if known_free
            else None,
            "cost_status": "engine_no_cost" if known_free else "unknown",
            "balances_fixed": None,
            "evidence": evidence,
        }
        return ReadOnlyQuote(
            quote,
            {
                "offer_id": offer.instance_id,
                "prepared_action": action.model_dump(mode="json"),
                "candidate": action.candidate.model_dump(mode="json"),
                "authority": offer.authority.model_dump(mode="json"),
                "observation": offer.observation.model_dump(mode="json"),
                "native_evidence": deepcopy(dict(offer.evidence)),
                "intent_request_id": intent["request_id"],
            },
        )

    def check_current(intent, window, quote):
        denied, _, _ = current(intent, window)
        if denied is not None:
            return denied
        facts = facts_now(intent, window)
        denied = _facts_result(intent, window, facts)
        if denied is not None:
            return denied
        if facts["execution_frame_id"] != quote["execution_frame_id"]:
            return rejection("refreshable", "quote_expired")
        return {"status": "quoted", "quote": quote}

    return ProductionClosedPort(
        open_window=borrow,
        quote_current=quote_current,
        check_current=check_current,
        close_window=close_window,
    )


def execute_move_intent(
    ledger, intent, movement_port: MovementPort, **callbacks
) -> dict:
    """Execute one frozen move through the common bounded, durable executor."""
    port = make_military_intent_port(movement_port, **callbacks)
    return IntentExecutor(
        ledger, port, monotonic=callbacks.get("monotonic", time.monotonic)
    ).execute(intent)
