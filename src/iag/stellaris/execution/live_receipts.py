"""Read-only reconciliation of a declared effect, never a dispatch or grant.

Windows stockpile observations use the standard, bound T413 state query.
An acknowledgement is deliberately insufficient for this path.
"""
from __future__ import annotations

import uuid

from .native_runtime import NativeMarketQuote, NativeRuntimeError, NativeRuntimeOutcome
from .player_resources import PlayerResources
from .product_actions import PRODUCT_ACTIONS


def market_effect(candidate, before, after, quote):
    """Compare just the exact quoted debit and declared credited resource."""
    if not before or not after or before.get("scope") != after.get("scope"):
        return None
    if before.get("gap") or after.get("gap"):
        return None
    scope = before.get("scope") or {}
    if (scope.get("room_state") != "controlled" or scope.get("room_route") not in {"direct", "list"}
            or scope.get("actor_country_id") != candidate.actor_country_id
            or scope.get("context") != candidate.context.model_dump(mode="json")
            or before.get("request_id") != after.get("request_id")):
        return None
    entry = PRODUCT_ACTIONS.get(candidate.tool.action_type)
    if entry is None or entry.inspection_tool != "inspect_market_trade":
        return None
    try:
        quoted = NativeMarketQuote.model_validate(quote)
    except (ValueError, TypeError):
        return None
    if (candidate.command_name != f"market_{quoted.direction}_resource_command"
            or entry.command != candidate.command_name
            or candidate.target != {"resource_key": quoted.resource_key, "lots": quoted.lots}
            or quoted.resource_key == quoted.currency_key
            or quoted.quantity_fixed <= 0 or quoted.total_fixed < 0):
        return None
    if quoted.direction == "buy":
        deltas = {quoted.resource_key: quoted.quantity_fixed, quoted.currency_key: -quoted.total_fixed}
    else:
        if quoted.credit_fixed is None or quoted.credit_fixed < 0:
            return None
        deltas = {quoted.resource_key: -quoted.quantity_fixed, quoted.currency_key: quoted.credit_fixed}
    old, new = before.get("resources_fixed"), after.get("resources_fixed")
    if not isinstance(old, dict) or not isinstance(new, dict):
        return None
    if any(type(old.get(key)) is not int or type(new.get(key)) is not int
           or new[key] - old[key] != delta for key, delta in deltas.items()):
        return None
    return {
        "phase": "verified", "raw_state": "confirmed_by_live_read", "verification_tier": "live_read",
        "effect_observation_source": "live_read", "automatic_retry_permitted": False,
        "request_id": before["request_id"], "scope": scope, "declared_deltas_fixed": deltas,
        "scale": quoted.scale, "before": before, "after": after,
    }


class LiveReceiptReader:
    """Use the current Native guard and ordinary read-only state-query transport."""

    def __init__(self, client, context, sdk):
        self.client, self.context, self.sdk = client, context, sdk
        self.world_source = None

    def capture(self, candidate, request_id):
        entry = PRODUCT_ACTIONS.get(candidate.tool.action_type)
        if entry is None:
            return None
        if self.world_source and self.context.get("platform") == "windows-x64":
            return {"request_id": request_id, "source": "running_game"}
        if entry.inspection_tool != "inspect_market_trade":
            return None
        if not callable(getattr(self.client, "inspect_multiplayer_guard", None)):
            return None
        try:
            guard = self.client.inspect_multiplayer_guard()
            if guard.get("room_state") != "controlled" or guard.get("room_route") not in {"direct", "list"}:
                return None  # Hosts and single player retain their save contract.
            identity = self.client.session_identity(request_id="live-id-" + uuid.uuid4().hex)
            context = candidate.context
            if (guard.get("schema") != "ogas.multiplayer_guard.v1" or guard.get("installed") is not True
                    or guard.get("write_allowed") is not True or guard.get("sticky_locked") is not False
                    or guard.get("process_id") != context.process_id
                    or guard.get("process_start_ticks") != context.process_start_ticks
                    or guard.get("live_player_country_id") != candidate.actor_country_id
                    or candidate.actor_country_id != context.country_id
                    or identity.get("country_id") != candidate.actor_country_id
                    or identity.get("world_identity") != context.world_identity
                    or identity.get("process_id") != context.process_id
                    or type(guard.get("room_generation")) is not int or guard["room_generation"] <= 0
                    or type(guard.get("room_sequence")) is not int or guard["room_sequence"] <= 0):
                return None
            scope = {"context": context.model_dump(mode="json"), "actor_country_id": candidate.actor_country_id,
                     **{key: guard[key] for key in ("room_state", "room_route", "room_generation", "room_sequence")}}
            observation = {"request_id": request_id, "scope": scope, "resources_fixed": None}
            catalog = self.client.describe_recovered_commands(request_id="live-catalog-" + uuid.uuid4().hex)
            if (catalog.build_id != context.build_id or catalog.sdk_fingerprint != context.sdk_fingerprint
                    or catalog.process_id != context.process_id or catalog.instance_id != context.instance_id):
                return None
            quote = NativeMarketQuote.model_validate(candidate.validation.get("native_market_quote"))
            if (candidate.command_name != f"market_{quote.direction}_resource_command"
                    or entry.command != candidate.command_name
                    or candidate.target != {"resource_key": quote.resource_key, "lots": quote.lots}
                    or quote.resource_key == quote.currency_key):
                return None
            keys = (quote.resource_key, quote.currency_key)
            state = PlayerResources.model_validate(self.client.inspect_player_resources(
                country_id=candidate.actor_country_id, session=self.context,
                game_date=identity["game_date"], resource_keys=keys))
            if (state.country_id != candidate.actor_country_id
                    or state.world_identity != context.world_identity or state.instance_id != context.instance_id
                    or state.game_date != identity["game_date"] or set(state.resources_fixed) != set(keys)):
                return None
            # Guard identity must still be the same after the stock read.
            current = self.client.inspect_multiplayer_guard()
            if any(current.get(key) != guard.get(key) for key in (
                    "schema", "installed", "write_allowed", "sticky_locked", "process_id", "process_start_ticks",
                    "live_player_country_id", "room_state", "room_route", "room_generation", "room_sequence")):
                return None
            return {**observation, "resources_fixed": state.resources_fixed,
                    "game_date": state.game_date, "scale": state.scale,
                    "source": state.source, "rule_sha256": state.rule_sha256}
        except (NativeRuntimeError, OSError, ValueError, KeyError, TypeError):
            return None

    def reconcile(self, candidate, request_id, before, receipt):
        if not before or before.get("gap"):
            return None
        if before.get("source") == "running_game" and receipt.get("submitted"):
            from .live_world_reader import LiveWorldSnapshot
            actor = candidate.actor_country_id
            try:
                action = candidate.tool.action_type
                from .leader_actions import ROSTER_ACTIONS
                if action == "propose_diplomatic_action":
                    current = self.world_source(actor, action, recipient=candidate.target["target_country_id"])
                elif action in ROSTER_ACTIONS:
                    current = self.world_source(actor, action, leader=candidate.target)
                elif action in {"build_ship", "build_colony_ship"}:
                    current = self.world_source(actor, action, yard=candidate.target["shipyard_starbase_id"])
                elif action in {"recruit_army", "cancel_army_recruitment"}:
                    current = self.world_source(actor, action, colony=candidate.target["source_colony_id"])
                elif action == "build_building" and receipt.get("construction_baseline"):
                    current = self.world_source(actor, action, colony=candidate.target["colony_id"])
                elif action in {"survey_system", "build_mining_station", "build_research_station"}:
                    current = self.world_source(actor, action, station_order=candidate.target)
                else:
                    current = self.world_source(actor, action)
            except (NativeRuntimeError, OSError, ValueError):
                return None
            world = current.snapshot if current else None
            if (not isinstance(world, LiveWorldSnapshot) or world.world_identity != candidate.context.world_identity
                    or world.country_id != actor or world.world_generation != self.context["world_generation"]):
                return None
            state = {"name": "running_game", "date": world.game_date, "sha256": world.identity.sha256,
                     "index": world.index, "gamestate": world.text}
            posted = {**receipt, "game_date": receipt["posted_save_game_date"]}
            try:
                effect = PRODUCT_ACTIONS[candidate.tool.action_type].read_effect(candidate.target, actor, state, posted)
            except (KeyError, ValueError):
                return None
            if effect.get("verified") is not True:
                return None
            return {"phase": "verified", "raw_state": "confirmed_by_live_read", "verification_tier": "live_read",
                    "effect_observation_source": "live_read", "automatic_retry_permitted": False,
                    "request_id": request_id, "live_effect": {"date": world.game_date,
                        "snapshot_id": world.identity.sha256, **{k: effect[k] for k in (
                            "observed", "expected", "effect_stage", "cost_settlement") if k in effect}}}
        native = receipt.get("native_reply") or {}
        wire = native.get("response") or {}
        if (receipt.get("correlated_post") is not True or receipt.get("submitted") is not True
                or (native.get("payload") or {}).get("post_invoked") is not True
                or not wire.get("request_id") or not wire.get("action")):
            return None
        # Query this original ticket, never use the Broker ID as a new Post ID.
        try:
            response = self.client.reconcile_request(
                request_id=wire["request_id"], action=wire["action"], country_id=candidate.actor_country_id,
                command_name=candidate.command_name)
        except (NativeRuntimeError, OSError):
            return None
        # The client-side native ticket acknowledges dispatch; the host executes
        # the command. Its exact current effect below supplies confirmation.
        if (response is None or response.outcome not in {
                NativeRuntimeOutcome.CONFIRMED, NativeRuntimeOutcome.PENDING}
                or response.request_id != wire["request_id"] or response.action != wire["action"]
                or response.country_id != candidate.actor_country_id or response.build_id != candidate.context.build_id):
            return None
        after = self.capture(candidate, request_id)
        price = receipt.get("validated_price") or {}
        quote = price.get("market_quote")
        if quote is None:
            quote = (native.get("payload") or {}).get("native_market_quote")
        return market_effect(candidate, before, after, quote)


def receipt_fields(evidence):
    """Find the approved presentation fields through existing Broker envelopes."""
    for key in ("backend_evidence", "native_runtime_result", "evidence"):
        if isinstance(evidence, dict) and isinstance(evidence.get(key), dict):
            result = receipt_fields(evidence[key])
            if result:
                return result
    if isinstance(evidence, dict) and all(evidence.get(key) == value for key, value in (
        ("phase", "verified"), ("raw_state", "confirmed_by_live_read"), ("verification_tier", "live_read"))):
        return {key: evidence[key] for key in ("phase", "raw_state", "verification_tier")}
    return {}
