"""Read r28's generated validator. Never create an offer, issue a session grant or submit."""
from __future__ import annotations

import hashlib
import json
import uuid

from .native_runtime import NativeRuntimeError
from .windows_department import (
    COMMANDS, LEADER_ACTIONS, PRODUCT_ACTIONS, _action_price, _candidate_command, _has_validated_price,
    _market_price, bindings_for, hook,
)


def _price(action, result):
    if action.startswith("market_"):
        price = _market_price(result)
        quote = result.native_market_quote
        if quote and quote.before_fee_fixed is not None:
            fee = abs(quote.total_fixed - quote.before_fee_fixed)
            price["fee_fixed"] = fee
            if quote.before_fee_fixed:
                price["effective_fee_percent"] = 100 * fee / abs(quote.before_fee_fixed)
        return price
    if action == "clear_blocker":
        from .blocker_actions import quote_data
        return quote_data(result)
    if action in LEADER_ACTIONS or _has_validated_price(action, result):
        return _action_price(action, result)
    return {"price_status": "unknown", "quote_unavailable_reason": result.quote_unavailable_reason}


def _blockers(saved):
    # A starting blocker can have a disabled spawn potential. Query existing
    # instances including those whose clearing prerequisites are unmet.
    from . import blocker_actions as ba
    keys = {node.key for _, node in saved.rules.index.effective_roots("deposits")
            if (node.scalar("category") or "").startswith("deposit_cat_blockers")}
    index = saved.snapshot.index
    for cid in sorted(index.numeric_map("colony")):
        colony = ba._owned_colony(index, saved.actor, cid)
        if colony is None:
            continue
        for did in ba._refs(colony[1], "deposits", required=True) or ():
            item = ba._deposit(index, did)
            if item and item["type"] in keys:
                yield {"colony_id": cid, "deposit_id": did}


def _candidates(action, saved, where):
    if action == "clear_blocker":
        return _blockers(saved), False
    if action in ("market_buy_resource", "market_sell_resource"):
        lots = where.get("lots", 1)
        from .action_registry import MarketTradeTarget
        # A price query does not need a write receipt. Saved trade receipt
        # reconciliation covers fewer lot sizes than the market evaluator.
        return (MarketTradeTarget(resource_key=k, lots=lots).model_dump(mode="json")
                for k in saved.rules.market_counter_definitions if k != "trade"), False
    if action == "build_megastructure":
        ships = [f["fleet_id"] for f in saved.domains["military"]["fleets"]
                 if f.get("ship_class") == "shipclass_constructor" and f.get("player_controllable")]
        if not ships or where.get("fleet_id", ships[0]) not in ships:
            return (), False
        where = {"fleet_id": ships[0], **where}
    if action == "change_civics" and not {"authority_key", "civic_keys"} <= where.keys():
        raise ValueError("authority_key_and_complete_civic_keys_required")
    entry = PRODUCT_ACTIONS[action]
    options = {"limit": 16, "target": None, "lots": 1}
    if entry.semantic_candidate_filters or action in ("change_civics", "build_megastructure"):
        options["where"] = where
    if action in LEADER_ACTIONS and where:
        from iag.stellaris.state.leader_actions import candidates as leaders
        return (target for target, _ in leaders(saved.snapshot.index, saved.actor, action)), False
    if action in {"activate_tradition", "enable_edict", "disable_edict"} and "definition_key" in where:
        options["definition_key"] = where["definition_key"]
    if action == "activate_ascension_perk" and where:
        options["target"] = where
    generated = hook(entry.candidate_source)(action, saved, **options)
    return (row["parameters"] for row in generated["candidates"]), bool(generated.get("truncated"))


def _planet_preview(bindings):
    # The UI still needs the saved map coordinates. Only the native command
    # discriminant changes: a non-empty position selects the free-space order.
    empty = {"coordinate_origin": 0xFFFFFFFF, "coordinate_x": 0, "coordinate_y": 0}
    return tuple(b.model_copy(update={"value": empty[b.field]}) if b.field in empty else b
                 for b in bindings)


def observe(client, saved, action, where, limit):
    """Only targets generated within the actor's pinned candidate source may reach Native."""
    if not saved.same_version or action not in COMMANDS:
        raise ValueError("unsupported_observation")
    actor = saved.actor
    frame = client.session_identity(request_id="domain-" + uuid.uuid4().hex)
    live = client.inspect_campaign_identity()
    if (frame["country_id"] != actor or frame["paused"] is not True
            or live.get("date") != saved.visible["game_date"] or live.get("player_country_id") != actor):
        raise ValueError("paused_player_same_date_required")
    if not isinstance(where, dict):
        raise ValueError("invalid_target_filter")
    for k, v in where.items():
        if action == "change_civics" and k == "civic_keys" and isinstance(v, list) and all(
                isinstance(key, str) for key in v):
            continue
        if not isinstance(k, str) or type(v) not in (int, bool, str):
            raise ValueError("invalid_target_filter")
    candidates, partial = _candidates(action, saved, where)
    matched = [target for target in candidates if all(target.get(k) == v for k, v in where.items())]
    results = []
    catalog = client.describe_recovered_commands(request_id="domain-" + uuid.uuid4().hex)
    for target in matched[:limit]:
        command = _candidate_command(action, target)
        identity = hashlib.sha256(json.dumps(
            [saved.visible["snapshot_id"], actor, action, target], sort_keys=True).encode()).hexdigest()
        try:
            bindings = bindings_for(action, target, actor, saved.snapshot.index, catalog,
                                    native_game_date=frame["game_date"])
            if action == "build_megastructure" and target["planet_id"] != 0xFFFFFFFF:
                bindings = _planet_preview(bindings)
            result = client.validate_constraint_candidate(
                request_id="domain-" + uuid.uuid4().hex, command_name=command, catalog=catalog,
                expected_world=frame["world_identity"], expected_date=frame["game_date"],
                candidate_identity=identity, bindings=bindings, country_id=actor)
            info = {"eligible": result.native_is_valid, "reason": result.native_reason or result.reason}
            if result.native_is_valid:
                info.update(_price(action, result))
                if result.native_monthly_upkeep:
                    info["monthly_upkeep_fixed"] = result.native_monthly_upkeep
                if result.native_timing:
                    info["timing"] = result.native_timing
        except (NativeRuntimeError, ValueError) as exc:
            reason = str(exc)[:240]
            denied = action == "clear_blocker" and reason in {
                "clear_blocker_native_can_build_denied", "clear_blocker_native_can_add_denied"}
            info = {"eligible": False if denied else None, "reason": reason}
        results.append({"kind": action, "identity": identity[:12], "details": {"target": target, **info}})
    if client.session_identity(request_id="domain-" + uuid.uuid4().hex) != frame:
        raise ValueError("observation_frame_changed")
    return results, partial or len(matched) > limit
