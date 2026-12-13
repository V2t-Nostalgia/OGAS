"""Current full-order market quotes over NativePlay, with production writes closed."""
from __future__ import annotations

from iag.stellaris.execution.session_admission import player_session

import hashlib
import json
import time
import uuid
from copy import deepcopy
from datetime import UTC, datetime

from iag.harness.calendar import GameDate

from .intent_ports import (
    ProductionClosedPort,
    ReadOnlyQuote,
    make_production_closed_port,
    rejection,
)
from .native_runtime import NativeCommandValidation
from .windows_department import _market_price

_DIRECTIONS = {"market_buy_resource": "buy", "market_sell_resource": "sell"}
_SCOPE_FIELDS = ("campaign_id", "timeline_id", "actor_country_id",
                 "controller_country_id", "scope_id", "scope_generation")
_FRAME_FIELDS = ("world_identity", "instance_id", "country_id", "game_date",
                 "post_invocations", "paused", "game_day")
_SCALE = 100000


def _expired():
    return rejection("refreshable", "quote_expired")


def _fixed_map(value):
    return (isinstance(value, dict)
            and all(isinstance(key, str) and key and type(amount) is int and amount >= 0
                    for key, amount in value.items()))


def _market_target(intent):
    targets = intent["targets"]
    if len(targets) != 1 or targets[0].get("kind") != "resource":
        return None
    resource = targets[0].get("id")
    if not isinstance(resource, str) or not resource:
        return None
    return {"resource_key": resource, "lots": intent["amount"]["lots"]}


def _target_difference(expected, current):
    if len(expected) != len(current):
        return rejection("target_gone", "current_target_witness_unavailable")
    for original, actual in zip(expected, current, strict=True):
        for key in ("kind", "id", "generation", "owner_country_id"):
            old, new = original.get(key), actual.get(key)
            if type(old) is type(new) and old == new:
                continue
            if key == "owner_country_id":
                return rejection("ownership_changed", "market_target_owner_changed")
            reason = "market_target_generation_changed" if key == "generation" else "market_target_identity_changed"
            return rejection("target_gone", reason)
    return None


def make_native_market_port(service, *, open_window, check_window, close_window,
                            target_witness=None, read_balances=None,
                            monotonic=time.monotonic) -> ProductionClosedPort:
    """Compose an existing NativePlayService; all callbacks are server-owned.

    check_window revalidates current platform permits/gates and returns None on
    success or a contract rejection. The optional witness/balance callbacks must
    read qualified current facts for this actor and frame, never saved stocks.
    An operator and its pause/permit must already be held by the parent.
    """

    def current(intent, window):
        denied = check_window(deepcopy(intent), deepcopy(window))
        if denied is not None:
            return denied, None
        origin = intent["origin"]
        if any(key not in window["scope_binding"]
               or window["scope_binding"][key] != origin[key] for key in _SCOPE_FIELDS):
            return rejection("scope_denied", "execution_scope_changed"), None
        context = service.store.context
        if window["build_id"] != origin["build_id"] or context.build_id != origin["build_id"]:
            return rejection("build_unqualified", "build_changed"), None
        if (window["sdk_fingerprint"] != origin["sdk_fingerprint"]
                or context.sdk_fingerprint != origin["sdk_fingerprint"]):
            return rejection("build_unqualified", "sdk_changed"), None
        authority = service.authority
        controller = service.provider.context.get("controller_country_id", context.country_id)
        if (authority.actor_country_id != origin["actor_country_id"]
                or context.country_id != origin["actor_country_id"]
                or controller != origin["controller_country_id"]
                or service.campaign_id != origin["campaign_id"]
                or authority.application_id != origin["application_id"]):
            return rejection("scope_denied", "actor_or_controller_changed"), None
        if (not authority.execution_authorized
                or intent["action_type"] not in {row["action_type"] for row in service.capabilities()}):
            return rejection("scope_denied", "action_authority_revoked"), None
        if service.provider._operator is None:
            return rejection("window_unavailable", "existing_native_window_required"), None
        try:
            frame = service._frame()
        except (ValueError, RuntimeError) as error:
            return rejection("scope_denied", "current_native_authority_changed", detail=str(error)), None
        if not player_session(frame):
            return rejection("multiplayer_locked", "current_session_not_single_player"), None
        if (frame.get("authorized") is not True
                or frame.get("world_identity") != context.world_identity
                or frame.get("instance_id") != context.instance_id
                or frame.get("country_id") != origin["actor_country_id"]):
            return rejection("scope_denied", "current_native_identity_changed"), None
        if frame.get("paused") is not True:
            return rejection("window_unavailable", "game_not_paused"), None
        if type(frame.get("game_date")) is not int:
            return rejection("window_unavailable", "current_game_day_unknown"), None
        identity = service.client.inspect_campaign_identity()
        if (type(identity.get("raw_date")) is not int
                or identity["raw_date"] != frame["game_date"]
                or not isinstance(identity.get("date"), str)):
            return rejection("quote_unavailable", "current_game_day_mapping_unavailable"), None
        if identity.get("player_country_id") != origin["controller_country_id"]:
            return rejection("scope_denied", "current_controller_changed"), None
        day = GameDate.parse(identity["date"])
        if day < GameDate.parse(origin["decision_game_day"]):
            return rejection("scope_denied", "game_day_rolled_back"), None
        if day > GameDate.parse(intent["valid_through_game_day"]):
            return rejection("intent_expired", "game_day_after_intent_expiry"), None
        frame = {**frame, "game_day": identity["date"]}
        if monotonic() >= window["deadline_monotonic"]:
            return rejection("window_unavailable", "window_deadline_expired"), None
        return None, deepcopy(frame)

    def borrow(intent):
        from .intent_contract import IntentError

        if intent["action_type"] not in _DIRECTIONS or _market_target(intent) is None:
            raise IntentError("quote_unavailable", "unsupported_market_semantics")
        window = deepcopy(dict(open_window(intent)))
        denied, frame = current(intent, window)
        if denied is not None:
            close_window(deepcopy(window))
            raise IntentError(denied["status"], denied["reason"])
        window["native_frame"] = frame
        return window

    def quote_current(intent, window, *, attempt_id, deadline):
        from iag.applications.native_discovery import (
            PauseRequired,
            query_native_actions,
        )

        denied, before = current(intent, window)
        if denied is not None:
            return denied
        if monotonic() >= deadline:
            return rejection("window_unavailable", "quote_deadline_expired")
        try:
            result = query_native_actions(service, action_type=intent["action_type"],
                target=_market_target(intent), limit=1, allow_pause=False)
        except PauseRequired:
            return rejection("window_unavailable", "game_not_paused")
        except (ValueError, OSError) as error:
            return rejection("quote_unavailable", "native_quote_failed", detail=str(error))
        denied, after = current(intent, window)
        if denied is not None:
            return denied
        if monotonic() >= deadline:
            return rejection("window_unavailable", "quote_deadline_expired")
        if any(before.get(key) != after.get(key) for key in _FRAME_FIELDS):
            return _expired()
        offers = result.get("instances", [])
        if result.get("status") != "native_valid" or len(offers) != 1:
            return rejection("quote_unavailable", result.get("reason") or "exact_native_offer_unavailable",
                             evidence={"native_status": result.get("status"),
                                       "rejected": result.get("rejected", [])})

        # Only the server-issued handle is consumed from the discovery projection.
        # Neither its public price nor a caller's Native validation is proof.
        offer_id = offers[0]["instance_id"]
        prepared = service._offer_action(offer_id, intent["request_id"])
        candidate = service.store.get(prepared.candidate.candidate_id)
        offer = json.loads((service.offers / (offer_id + ".json")).read_text(encoding="utf-8"))
        validation = NativeCommandValidation.model_validate_json(json.dumps(candidate.validation))
        if (prepared.request_id != intent["request_id"]
                or prepared.action_type != intent["action_type"] or prepared.action_version != 1
                or prepared.target.model_dump(mode="json") != _market_target(intent)
                or candidate.tool.action_type != prepared.action_type
                or candidate.target != prepared.target.model_dump(mode="json")
                or offer["candidate_id"] != candidate.candidate_id
                or offer["parameters"] != candidate.target
                or offer["action_type"] != prepared.action_type
                or validation.candidate_identity != candidate.candidate_id
                or validation.command_name != candidate.command_name
                or validation.class_name != candidate.class_name):
            return rejection("quote_unavailable", "native_semantic_binding_changed")
        if (prepared.authority != service.authority
                or prepared.application_id != intent["origin"]["application_id"]
                or candidate.actor_country_id != intent["origin"]["actor_country_id"]
                or validation.country_id != candidate.actor_country_id
                or offer["actor_country_id"] != candidate.actor_country_id):
            return rejection("scope_denied", "native_actor_binding_changed")
        context = service.store.context
        if (candidate.context != context or validation.build_id != context.build_id
                or validation.sdk_fingerprint != context.sdk_fingerprint
                or validation.world_identity != before["world_identity"]
                or validation.instance_id != before["instance_id"]
                or prepared.source_snapshot.world_identity != before["world_identity"]
                or prepared.source_snapshot.runtime_instance_id != before["instance_id"]):
            return rejection("build_unqualified", "native_frame_build_or_sdk_changed")
        if (validation.native_is_valid is not True or validation.post_invoked
                or validation.status != "native_valid"):
            return rejection("quote_unavailable", "current_native_validation_unavailable")
        if (validation.game_date_before != before["game_date"]
                or validation.game_date_after != before["game_date"]
                or prepared.source_snapshot.game_date != str(before["game_date"])):
            return _expired()

        price = _market_price(validation)
        native = validation.native_market_quote
        if native is not None:
            if native.resource_key != _market_target(intent)["resource_key"]:
                return rejection("target_gone", "market_resource_changed")
            if native.direction != _DIRECTIONS[intent["action_type"]]:
                return rejection("quote_unavailable", "market_direction_changed")
            amount = intent["amount"]
            if (native.scale != _SCALE or amount["scale"] != _SCALE
                    or native.lots != amount["lots"]
                    or native.quantity_fixed != amount["quantity_fixed"]
                    or native.quantity_fixed != native.lots * amount["quantity_per_lot_fixed"]
                    or type(amount["lots"]) is not int or type(amount["quantity_fixed"]) is not int
                    or type(amount["quantity_per_lot_fixed"]) is not int
                    or amount["quantity_per_lot_fixed"] <= 0):
                return rejection("quote_unavailable", "market_quantity_or_scale_changed")
            bound_key = "max_debits" if native.direction == "buy" else "min_credits"
            if native.currency_key not in intent["bounds"][bound_key]:
                return rejection("quote_unavailable", "market_currency_changed")
            if native.total_fixed < 0 or (native.credit_fixed is not None and native.credit_fixed < 0):
                return rejection("quote_unavailable", "negative_market_price")

        witness = target_witness(intent, window, prepared) if target_witness else None
        if witness is None:
            targets = [{**ref, "generation": None} for ref in intent["targets"]]
            for ref in targets:
                if "owner_country_id" in ref:
                    ref["owner_country_id"] = None
            target_evidence = {"status": "unknown", "reason": "current_target_generation_unavailable"}
        else:
            targets, target_evidence = witness["targets"], witness["evidence"]
            if not target_evidence:
                return rejection("target_gone", "current_target_witness_unavailable")
            denied = _target_difference(intent["targets"], targets)
            if denied is not None:
                return denied
        balances = read_balances(intent, window, prepared) if read_balances else None
        if balances is not None and not _fixed_map(balances):
            return rejection("quote_unavailable", "invalid_runtime_balances")
        upkeep = validation.native_monthly_upkeep
        if upkeep is not None and not _fixed_map(upkeep):
            return rejection("quote_unavailable", "invalid_native_monthly_upkeep")
        debit = price.get("price_native_fixed")
        credit = (price.get("price_proceeds_credit_native_fixed")
                  if native is not None and native.direction == "sell"
                  else {native.resource_key: native.quantity_fixed} if native else None)
        known = debit is not None and credit is not None and upkeep is not None
        frame_id = hashlib.sha256(json.dumps({"frame": before, "build": context.build_id,
            "sdk": context.sdk_fingerprint, "attempt_id": attempt_id, "offer_id": offer_id},
            sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        quote = {
            "quote_id": uuid.uuid4().hex, "execution_frame_id": frame_id,
            "window_id": window["window_id"], "game_day": before["game_day"],
            "build_id": context.build_id, "sdk_fingerprint": context.sdk_fingerprint,
            "source": "current_native_validation_market_price",
            "observed_at": datetime.now(UTC).isoformat(), "action_type": intent["action_type"],
            "semantic_fingerprint": intent["semantic_fingerprint"], "targets": deepcopy(targets),
            "amount": deepcopy(intent["amount"]), "money_scale": _SCALE,
            "debits_fixed": debit, "credits_fixed": credit, "monthly_upkeep_fixed": upkeep,
            "cost_status": "current_engine" if known else "unknown", "balances_fixed": balances,
            "evidence": {"witness_id": candidate.candidate_id,
                "offer_id": offer_id, "candidate_id": candidate.candidate_id,
                "request_id": prepared.request_id, "permit_id": window["permit_id"],
                "actor_country_id": candidate.actor_country_id,
                "controller_country_id": intent["origin"]["controller_country_id"],
                "build_id": context.build_id,
                "sdk_fingerprint": context.sdk_fingerprint, "native_frame": before,
                "market_quote": price["market_quote"], "price_basis": price.get("price_basis"),
                "price_status": price["price_status"],
                "price_proceeds_exact_native_fixed": price.get("price_proceeds_exact_native_fixed"),
                "price_proceeds_credit_native_fixed": price.get("price_proceeds_credit_native_fixed"),
                "target_witness": deepcopy(target_evidence),
                "runtime_budget_status": "current_engine" if balances is not None else "unknown",
                "runtime_budget_reason": None if balances is not None else "current_runtime_balances_unavailable",
                "monthly_upkeep_status": "current_engine" if upkeep is not None else "unknown"},
        }
        denied, final = current(intent, window)
        if denied is not None:
            return denied
        if monotonic() >= deadline:
            return rejection("window_unavailable", "quote_deadline_expired")
        if any(final.get(key) != before.get(key) for key in _FRAME_FIELDS):
            return _expired()
        return ReadOnlyQuote(quote, {"offer": offer,
            "prepared_action": prepared.model_dump(mode="json"),
            "native_candidate": candidate.model_dump(mode="json"),
            "native_validation": validation.model_dump(mode="json")})

    def check_current(intent, window, quote):
        denied, frame = current(intent, window)
        if denied is not None:
            return denied
        if any(frame.get(key) != quote["evidence"]["native_frame"].get(key) for key in _FRAME_FIELDS):
            return _expired()
        if target_witness is not None:
            prepared = service._offer_action(quote["evidence"]["offer_id"], intent["request_id"])
            witness = target_witness(intent, window, prepared)
            if witness is None or not witness.get("evidence"):
                return rejection("target_gone", "current_target_witness_unavailable")
            denied = _target_difference(quote["targets"], witness["targets"])
            if denied is not None:
                return denied
        return {"status": "quoted", "quote": quote}

    return make_production_closed_port(open_window=borrow, quote_current=quote_current,
                                      check_current=check_current, close_window=close_window)
