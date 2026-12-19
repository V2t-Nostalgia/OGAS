"""Current runtime-scoped offers; saves remain historical/receipt evidence."""

from __future__ import annotations

import hashlib
import uuid
from contextvars import ContextVar

from .native_capabilities import NativeCapability, canonical
from .native_runtime import NativeRuntimeOutcome

AUTOMATIC_MOVE_BASIS = ContextVar("automatic_move_basis", default=None)


def _bound_move(
    provider, frame, target, request_id, *, validate_only, expected_origin=None
):
    return provider.client.bound_move_fleet(
        request_id=request_id,
        country_id=frame["country_id"],
        **target,
        world_identity=frame["world_identity"],
        instance_id=frame["instance_id"],
        game_date=frame["game_date"],
        token=provider.context["token"],
        validate_only=validate_only,
        **({"expected_origin": expected_origin} if expected_origin is not None else {}),
    )


def query_moves(service, frame, tool, exact, filters, caller_values, limit, result):
    from iag.stellaris.state.fleet_profiles import MILITARY_SHIP_CLASS, TRANSPORT_SHIP_CLASS

    from iag.applications.native_discovery import (
        ENUMERATION_BUDGET,
        VALIDATION_BUDGET,
        _matches,
        _rank,
        _same_frame,
    )

    provider = service.provider
    country = service.authority.actor_country_id
    automatic = AUTOMATIC_MOVE_BASIS.get()
    live = provider.client.inspect_campaign_identity()
    from .execution_scope import campaign_actor_matches

    actor_matches = campaign_actor_matches(
        getattr(provider, "context", {}), country, live
    )
    observation = (
        service.windows_fleet_source(country) if service.windows_fleet_source else None
    )
    runtime = (observation or {}).get("runtime_observation", {})
    world = (observation or {}).get("live_world")
    if world is not None:
        runtime = {"status": "native_observation", "frame": {
            **frame, "world_identity": world.world_identity, "country_id": world.country_id,
            "player_country_id": world.player_country_id, "native_game_date": world.native_game_date,
            "game_date": world.game_date, "build_id": provider.context["build_id"],
            "sdk_fingerprint": provider.context["sdk_fingerprint"]}}
    current = runtime.get("frame", {})
    from iag.platform.runtime_military_observation import _admit, frame_identity

    try:
        _admit(current, country)
        if (
            not actor_matches
            or current.get("player_country_id") != live.get("player_country_id")
            or current.get("world_identity") != frame.get("world_identity")
            or current.get("instance_id") != frame.get("instance_id")
            or (frame.get("paused") and current.get("paused")
                and current.get("native_game_date") != frame.get("game_date"))
            or current.get("build_id") != provider.context.get("build_id")
            or current.get("sdk_fingerprint") != provider.context.get("sdk_fingerprint")
        ):
            raise ValueError("runtime_military_actor_or_frame_mismatch")
        if runtime.get("status") != "native_observation" and exact is None:
            raise ValueError(
                runtime.get("reason") or "runtime_military_reader_unavailable"
            )
    except ValueError as error:
        return {
            **result,
            "status": "capability_gap",
            "reason": str(error),
            "requested_target": exact,
        }
    profiles = observation["profiles"]
    systems = {row["system_id"]: row for row in profiles["systems"]}
    known = set(systems)
    known.update(
        n for row in systems.values() for n in row.get("hyperlane_neighbors", ())
    )
    facts = observation.get("fact_sources", {})
    result = {
        **result,
        "fleet_observation": {
            "status": runtime.get("status"),
            "reason": runtime.get("reason"),
            "saved_source": runtime.get("saved_source", {}),
        },
    }
    targets = []
    for fleet in profiles["fleets"]:
        if fleet.get("ship_class") not in (MILITARY_SHIP_CLASS, TRANSPORT_SHIP_CLASS):
            if exact is not None and fleet["fleet_id"] == exact["fleet_id"]:
                kind = fleet.get("ship_class")
                alternatives = {
                    "shipclass_science_ship": ["survey_system", "move_fleet_to_coordinate"],
                    "shipclass_constructor": ["build_outpost", "move_fleet_to_coordinate"],
                    "shipclass_colonizer": ["colonize_with_existing_ship", "move_fleet_to_coordinate"],
                }
                actions = service.edition_actions() if service.edition_actions is not None else None
                return {**result, "status":"rule_not_satisfied", "reason":"move_fleet_unsupported_ship_class",
                        "ship_class":kind, "requested_target":exact,
                        "alternative_actions":[a for a in alternatives.get(kind, []) if actions is None or a in actions]}
            continue
        if exact is not None and fleet["fleet_id"] != exact["fleet_id"]:
            continue
        sources = facts.get(str(fleet["fleet_id"]), {})
        if (
            sources.get("owner_country_id", {}).get("source") == "native_runtime"
            and fleet.get("owner_country_id") != country
        ):
            return {
                **result,
                "status": "capability_gap",
                "reason": "runtime_military_fleet_actor_mismatch",
                "requested_target": exact,
            }
        current_facts = world is not None or runtime.get("status") == "native_observation" and all(
            sources.get(key, {}).get("source") == "native_runtime"
            for key in ("movement", "owner_country_id")
        )
        origin = (
            fleet.get("movement", {}).get("current_system_id")
            if current_facts
            else None
        )
        if type(origin) is not int:
            origin = None
        if origin is None and exact is None:
            return {
                **result,
                "status": "capability_gap",
                "reason": runtime.get("reason")
                or "runtime_military_current_origin_unknown",
                "requested_target": exact,
            }
        destinations = (
            [exact["destination_system_id"]]
            if exact is not None
            else systems.get(origin, {}).get("hyperlane_neighbors", ())
        )
        for destination in destinations:
            if destination not in known:
                return {
                    **result,
                    "status": "capability_gap",
                    "reason": "destination_not_in_authorized_observation",
                    "requested_target": exact,
                }
            targets.append(
                (
                    {
                        "fleet_id": fleet["fleet_id"],
                        "destination_system_id": destination,
                    },
                    origin,
                )
            )
    if exact is not None and not targets:
        return {
            **result,
            "status": "capability_gap",
            "reason": "runtime_military_source_fleet_not_observed",
            "requested_target": exact,
        }
    if automatic is not None:
        for row in service.store.pending():
            previous = service.store.get(row["candidate_id"])
            if (
                previous.tool.action_type == "move_fleet"
                and previous.target["fleet_id"] == exact["fleet_id"]
            ):
                return {
                    **result,
                    "status": "capability_gap",
                    "reason": "existing_fleet_movement_awaiting_save",
                }
    matched = [
        (target, origin)
        for target, origin in targets[:ENUMERATION_BUDGET]
        if (exact is None or exact == target)
        and _matches(target, filters)
        and all(target[key] == value for key, value in caller_values.items())
    ]
    origins = {canonical(target): origin for target, origin in matched}
    ranked = [
        row["parameters"]
        for row in _rank(
            [{"parameters": target} for target, _ in matched],
            result["ranking"]["order_by"],
        )
    ]
    # Bind the immutable runtime declaration. The public catalogue also contains
    # evidence from earlier quotes, including their IDs and current receipt grades.
    from .native_runtime import NativeRuntimeClient
    client = provider.client
    manifest = client.compiled_manifest() if isinstance(client, NativeRuntimeClient) else client.describe_tools()
    manifest_tool = manifest.get("move_fleet", 1)
    attempts = validated = 0
    for target in ranked[:VALIDATION_BUDGET]:
        attempts += 1
        response = _bound_move(
            provider,
            frame,
            target,
            "move-quote-" + uuid.uuid4().hex,
            validate_only=True,
            expected_origin=origins[canonical(target)],
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            rule_false = (
                response.outcome == NativeRuntimeOutcome.REJECTED
                and response.detail
                in {
                    "native_is_valid_false_before_submit",
                    "invalid_or_current_destination",
                    "fleet_authority_mismatch",
                    "unknown_fleet_id",
                    "unknown_destination_system_id",
                }
            )
            result["rejected"].append(
                {
                    "target": target,
                    "native_rule_false": rule_false,
                    "reason": response.detail,
                }
            )
            continue
        _same_frame(service, frame)
        context = service.store.context
        identity_parts = [
            context.model_dump(mode="json"),
            "windows_compiled_move",
            target,
        ]
        source = dict(runtime.get("saved_source", {}))
        runtime_proof = {
            "source": "native_runtime",
            **frame_identity(current),
            "fleet_id": target["fleet_id"],
            "origin_system_id": origins[canonical(target)],
            "destination_system_id": target["destination_system_id"],
            "qualification_source": "current_native_target_validation",
            "fleet_facts_status": "native_observation"
            if origins[canonical(target)] is not None
            else "dated_save_fallback",
            "fleet_facts_reason": None
            if origins[canonical(target)] is not None
            else runtime.get("reason") or "runtime_military_fleet_fields_unavailable",
        }
        identity_parts += [runtime_proof, "exact" if exact is not None else "hyperlane"]
        identity = hashlib.sha256(canonical(identity_parts).encode()).hexdigest()
        candidate = NativeCapability(
            candidate_id=identity,
            context=context,
            tool=manifest_tool,
            command_name="move_fleet",
            class_name="CMoveFleetCommand",
            actor_field="country_id",
            actor_country_id=country,
            construction_source="windows_compiled_move",
            bindings=(),
            target=target,
            scope="runtime_exact_system_move"
            if exact is not None
            else "runtime_visible_hyperlane_move",
            validation={
                "status": "native_valid",
                "native_is_valid": True,
                "submitted": False,
                "world_identity": frame["world_identity"],
                "country_id": country,
                "paused": frame.get("paused"),
                "game_date_before": frame["game_date"],
                "game_date_after": frame["game_date"],
                "native_reason": response.detail,
                "runtime_response": response.model_dump(mode="json"),
                "save_evidence": source,
                "runtime_evidence": runtime_proof,
            },
        )
        try:
            candidate = service.store.register_windows_move(candidate, response)
        except ValueError as error:
            result["rejected"].append(
                {"target": target, "native_rule_false": False, "reason": str(error)}
            )
            continue
        validated += 1
        result["instances"].append(
            service._record_offer("move_fleet", candidate, frame, tool, runtime_proof)
        )
        if len(result["instances"]) == limit:
            break
    complete = len(targets) <= ENUMERATION_BUDGET
    result["coverage"].update(
        enumerated=min(len(targets), ENUMERATION_BUDGET),
        matched=len(matched),
        validation_attempts=attempts,
        validated=validated,
        domain_complete=complete,
        ranking_complete=complete and attempts == len(ranked),
        scope="requested_runtime_system"
        if exact is not None
        else "runtime_origin_visible_hyperlane_neighbors",
    )
    if result["instances"]:
        return {**result, "status": "native_valid"}
    if (
        not complete
        or attempts < len(ranked)
        or any(not r["native_rule_false"] for r in result["rejected"])
    ):
        reason = (
            result["rejected"][0]["reason"]
            if automatic is not None and result["rejected"]
            else ("fleet_move_validation_incomplete")
        )
        return {**result, "status": "capability_gap", "reason": reason}
    return {
        **result,
        "status": "rule_not_satisfied",
        "reason": "no_native_valid_runtime_target"
        if exact is not None
        else "no_native_valid_visible_hyperlane_neighbor",
    }


def execute_move(provider, action):
    store = provider.store
    candidate = store.get(action.candidate.candidate_id)
    target = action.target.model_dump(mode="json")
    country = action.authority.actor_country_id
    if (
        candidate.construction_source != "windows_compiled_move"
        or target != candidate.target
    ):
        raise ValueError("Expected an exact server-issued Windows fleet candidate")
    prior = store.reserve(action.request_id, candidate, country, target)
    if prior is not None:
        return prior
    frame = provider._operator.status()
    if (frame.get("paused") and candidate.validation.get("paused")
            and frame["game_date"] != candidate.validation["game_date_before"]):
        return store.reject_before_post(action.request_id, candidate, "Fleet decision window changed")
    native_id = "move-post-" + hashlib.sha256(action.request_id.encode()).hexdigest()
    proof = (
        candidate.validation.get("runtime_evidence")
        or candidate.validation["save_evidence"]
    )
    response = _bound_move(
        provider,
        frame,
        target,
        native_id,
        validate_only=False,
        expected_origin=proof["origin_system_id"]
        if proof["source"] in {"paused_native_hyperlane", "native_runtime"}
        else None,
    )
    if response.outcome == NativeRuntimeOutcome.REJECTED:
        return store.reject_before_post(
            action.request_id,
            candidate,
            response.detail,
            {"native_runtime_result": response.model_dump(mode="json")},
        )
    return store.finish(
        action.request_id,
        candidate,
        {
            "submitted": response.outcome == NativeRuntimeOutcome.PENDING
            and response.detail == "native_posted_awaiting_save_verification",
            "native_runtime_result": response.model_dump(mode="json"),
            "posted_save_game_date": proof["game_date"],
        },
    )
