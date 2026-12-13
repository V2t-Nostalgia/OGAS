"""Durable authorized native session requests on the existing transport."""
from __future__ import annotations
import hashlib
import json
import re
import time
import uuid
from pathlib import Path
from .native_process import write_new
from .native_market_conditions import (
    CLOCK, MarketConditionError, MarketConditionOutcomeUnknown,
    NativeMarketConditions, matches_condition_evidence, matches_failed_condition_evidence,
)

REVIEWED = (
    "research_technology_command",
    "cancel_research_technology_command",
    "add_buildable_to_queue_command",
)


def fields_for(context: dict, operation: str, *, command=None, index=0, identity="") -> tuple[str, ...]:
    for key in ("world_identity", "instance_id", "game_date", "country_id"):
        maximum = 0xFFFFFFFF if key in {"country_id", "game_date"} else 0xFFFFFFFFFFFFFFFF
        if type(context.get(key)) is not int or not 0 <= context[key] <= maximum:
            raise ValueError(f"Missing typed session field: {key}")
    if not context["world_identity"] or not context["instance_id"] or context["country_id"] == 0xFFFFFFFF:
        raise ValueError("Unbound session identity")
    token = context.get("token", "")
    if len(token) != 64 or any(c not in "0123456789abcdef" for c in token):
        raise ValueError("Session token must be 256 bits")
    if operation == "submit":
        if command not in REVIEWED or type(index) is not int or not 0 <= index < 16:
            raise ValueError("Unreviewed command or out-of-bounds selector")
        if not identity or len(identity) > 512 or any(c in identity for c in "\t\r\n\0"):
            raise ValueError("Missing bounded, correlated native candidate identity")
        prefix = (command, str(index))
    else:
        if operation not in {"bind", "status", "check_pause_constructor", "pause", "resume", "capture_stop", "capture_resume"}:
            raise ValueError("Unknown research operation")
        prefix = (operation,)
    suffix = tuple(str(context[k]) for k in ("world_identity", "instance_id", "game_date")) + (token,)
    return prefix + suffix + ((identity,) if operation == "submit" else ())


def request(client, context: dict, output: Path, operation: str, *, request_id=None, refresh_context=None, **kwargs) -> dict:
    """Reserve an immutable ID before transport; uncertain effects are never retried."""
    fields = fields_for(context, operation, **kwargs)
    if refresh_context is not None and operation not in {"status", "pause", "resume"}:
        raise ValueError("Late date refresh is restricted to time-control/status, never gameplay payloads")
    request_id = request_id or "phase2-" + uuid.uuid4().hex
    action = "submit_recovered_command" if operation == "submit" else "research_session"
    return journaled_request(client, context, output, request_id, action, fields, operation, kwargs,
        refresh_context=refresh_context)


def journaled_request(client, context, output, request_id, action, fields, operation, selector, artifacts=None,
                      refresh_context=None):
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", request_id):
        raise ValueError("Invalid research request identity")
    directory = output / "requests" / request_id
    directory.mkdir(parents=True, exist_ok=False)
    write_new(directory / "started.json", {"operation": operation, "request_id": request_id,
        "action": action, "context": {k:v for k,v in context.items() if k != "token"},
        "selector": selector, "monotonic_ns": time.monotonic_ns()})
    for name, value in (artifacts or {}).items():
        write_new(directory/name, value)
    dispatch_attempted = False
    try:
        if refresh_context is not None:
            reserved_identity = {k:v for k,v in context.items() if k != "game_date"}
            fresh = refresh_context()
            if ({k:v for k,v in fresh.items() if k != "game_date"}
                    != reserved_identity):
                raise ValueError("Late control refresh changed authority/world identity")
            fields = fields_for(fresh,operation)
            # The immutable reservation is durable before refreshing. Persist
            # the actual date before transport without another disk barrier
            # that could itself make a fast-running simulation's date stale.
            with (directory/"dispatch.json").open("x",encoding="utf-8") as stream:
                json.dump({"context":{k:v for k,v in fresh.items() if k != "token"},
                    "date_source":"live_after_durable_reservation","reservation_fsynced":True},stream)
                stream.flush()
            context = fresh
        dispatch_attempted = True
        response = client._request(request_id=request_id, action=action,
            country_id=context["country_id"], target_fields=fields)
        raw = response.model_dump(mode="json")
        result = {"response": raw, "payload": json.loads(response.target_echo) if response.target_echo.startswith("{") else None}
        write_new(directory / "completed.json", result)
        return result
    except Exception as error:
        write_new(directory / "uncertain.json", {"error": type(error).__name__, "detail": str(error),
            "replay_permitted": False,"native_dispatch_attempted":dispatch_attempted})
        raise


def constraint_request(client, context, output, *, catalog, command_name,
                       candidate_identity, bindings, actor_field, proof: Path, post=False, request_id=None,
                       execution_country_id=None, constructor=None,
                       market_conditions: NativeMarketConditions | None = None):
    """Candidate-bound construction contract, then a distinct single-use Post.

    A pipeline may produce this artifact from SDK, native validation and state
    queries. It is not human approval and does not itself prove an effect.
    """
    fields_for(context, "status")  # common strict identity/token bounds
    actor=context["country_id"] if execution_country_id is None else execution_country_id
    if type(actor) is not int or not 0<=actor<0xffffffff:raise ValueError("Invalid execution Country reference")
    if catalog.instance_id != context["instance_id"] or catalog.sdk_fingerprint != context["sdk_fingerprint"]:
        raise ValueError("Review belongs to another runtime/SDK")
    if market_conditions is not None:
        if (not isinstance(market_conditions, NativeMarketConditions)
                or context.get("platform") != "windows-x64"
                or getattr(catalog, "native_atomic_market_conditions_version", 0) != 1
                or getattr(catalog, "native_atomic_market_conditions_clock", None) != CLOCK):
            raise MarketConditionError("native_market_conditions_unavailable")
        if (command_name != "market_" + market_conditions.direction + "_resource_command"
                or constructor is not None):
            raise MarketConditionError("market_intent_action_unsupported")
        if post:
            if request_id is not None and request_id != market_conditions.request_id:
                raise MarketConditionError("market_intent_request_identity_mismatch")
            request_id = market_conditions.request_id
    review = json.loads(proof.read_text(encoding="utf-8"))
    if (review.get("kind") != "source_effect_review" or review.get("command_name") != command_name
            or review.get("build_id") != catalog.build_id or review.get("sdk_fingerprint") != catalog.sdk_fingerprint
            or review.get("actor_field") != actor_field or not review.get("native_evidence")
            or not review.get("parameter_sources") or not review.get("postcondition_query")):
        raise ValueError("Missing exact-build actor/parameter/effect review")
    contract = review.get("postcondition_contract")
    if contract not in {"research_state", "fleet_order", "state_delta", "object_lifecycle"}:
        raise ValueError("Missing observable postcondition contract")
    options = {}
    if constructor is not None:
        if (constructor.actor_field != actor_field
                or review.get('constructor_transport') != constructor.model_dump(mode='json')):
            raise ValueError('Construction review differs from the compiled semantic transport')
        options['constructor'] = constructor
    elif review.get('constructor_transport') is not None:
        raise ValueError('Typed constructor review cannot use layout population')
    fields = client._constraint_target_fields(command_name=command_name, catalog=catalog,
        expected_world=context["world_identity"], expected_date=context["game_date"],
        candidate_identity=candidate_identity, bindings=bindings, country_id=actor, **options)
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", actor_field):
        raise ValueError("Invalid reviewed actor field")
    sha = hashlib.sha256(proof.read_bytes()).hexdigest()
    fields += (context["token"], actor_field, contract, sha)
    selector = {"command": command_name, "candidate_identity": candidate_identity, "review_sha256": sha}
    artifacts = {"source-effect-review.json": review}
    if market_conditions is not None:
        wire = market_conditions.to_wire()
        fields += (wire,)
        selector["market_conditions"] = wire
        artifacts["market-conditions.json"] = {"wire": wire, "clock": CLOCK}
    action = "post_recovered_candidate" if post else "approve_recovered_candidate"
    execution_context=dict(context,country_id=actor,control_country_id=context["country_id"])
    request_id = request_id or "phase2-" + uuid.uuid4().hex
    result = journaled_request(client, execution_context, output, request_id, action,
        fields, "post_candidate" if post else "approve_candidate",
        selector, artifacts)
    if market_conditions is not None:
        payload = result.get("payload") or {}
        explicit_rejection = (result["response"].get("outcome") in {"rejected", "conflict"}
                              and payload.get("post_invoked") is not True)
        if (result["response"].get("outcome") == "confirmed"
                and payload.get("status") in {"submission_blocked", "native_invalid",
                                              "structure_failed", "missing_parameters"}
                and payload.get("post_invoked") is False):
            reason = payload.get("reason", "")
            explicit_rejection = (
                not reason.startswith("market_intent_") or matches_failed_condition_evidence(
                    market_conditions, payload.get("native_market_condition_check"), reason))
        if (post and not explicit_rejection or payload.get("post_invoked") is True
                or payload.get("status") == "candidate_approved"):
            matched = matches_condition_evidence(
                market_conditions, payload.get("native_market_condition_check"), post=post)
            if not matched or (post and payload.get("post_invoked") is not True):
                error = "native_market_condition_evidence_mismatch"
                write_new(output / "requests" / request_id / "condition-outcome-unknown.json",
                          {"reason": error, "replay_permitted": False, "native_reply_retained": True})
                if post:
                    raise MarketConditionOutcomeUnknown(error)
                raise MarketConditionError(error)
    return result
