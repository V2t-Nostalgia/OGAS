"""Bound event offers on the existing NativePlay/Broker/receipt transport."""
from __future__ import annotations

import hashlib
import json
import uuid

from .event_product import CATEGORIES
from .native_capabilities import NativeCapability, canonical
from .native_runtime import NativeRuntimeTool, NativeRuntimeOutcome
from .native_windows import is_windows_session
from .product_actions import PRODUCT_ACTIONS, WINDOWS_460
from .department_actions import department_parameters
from .event_product import choice_department
from .execution_scope import campaign_actor_matches, is_managed_session, qualify_managed_capabilities

ACTION = "select_event_option"
APPLICATION = "event_choices"
SOURCE = "windows_player_event"
SCOPE = "windows_player_event_exact"


def supported(provider, *, control=None):
    if (not is_windows_session(provider.context)
            or provider.store.context.build_id not in PRODUCT_ACTIONS[ACTION].builds):
        return False
    if is_managed_session(provider.context):
        caps = qualify_managed_capabilities(control if control is not None else provider.client.describe_managed_empire_control(),
            build_id=provider.context["build_id"], sdk_fingerprint=provider.context["sdk_fingerprint"])
        control = caps.get("event_control", {})
        return control.get("hook_installed") is True and control.get("shape_verified") is True
    return True


def tools(provider, *, control=None):
    if not supported(provider, control=control):
        return ()
    return (NativeRuntimeTool(
        action_type=ACTION, action_version=1, application_id=APPLICATION,
        description="Choose an option in an explicitly authorized event category. The quote discloses known, conditional and hidden effects.",
        risk_class="destructive_state_change", source="compiled",
        verification_state=("native_valid" if any(
            candidate.construction_source == SOURCE and candidate.scope == SCOPE
            for _, candidate in provider.store.contracts()) else "build_validation_pending"),
        parameters=department_parameters(ACTION), candidate_validation_required=True,
        verification_scope=SCOPE),)


def _window(service):
    source = getattr(service, "event_window_source", None)
    if source is None:
        raise ValueError("A trusted bound event window is required")
    return source(service.authority.actor_country_id)


def _context(window, department):
    return {key: window[key] for key in ("rules", "locale", "country", "categories")} | {
        "role": department, "irreversible_granted": window.get("irreversible_granted")}


def _check_clock(service, window, selected, proof, native, department):
    """A paused engine can still advance under headless ticks. Bracket the
    validation with two identical event bindings and a monotonic game clock."""
    from iag.platform.player_event_windows import exact_event_choice, EventFrameChanged
    after = _window(service)
    if (after["session"] != window["session"]
            or not window["state"]["game_date"] < native["game_date"] <= after["state"]["game_date"]):
        raise EventFrameChanged(native)
    exact_event_choice(after["state"], quoted=(selected, proof), **_context(after, department))
    return after


def _prepared(window, target, diagnostics=None):
    from iag.platform.player_event_windows import prepare_event_window
    from iag.harness.native import EVENT_QUERY_DEPARTMENT
    from .player_event_choices import disabled_event_option
    caller = EVENT_QUERY_DEPARTMENT.get()
    result = []
    disabled = None
    for department in sorted({row.department for row in CATEGORIES.values()}):
        if caller is not None and department != caller:
            continue
        report, offers = prepare_event_window(window["state"], **_context(window, department))
        result.extend(offers)
        if diagnostics is not None:
            for row in report["events"]:
                options = row["options"]
                diagnostics.append({"open_event_id": row["open_event_id"], "department": row["department"],
                    "category": row["category"], "options_truncated": row["options_truncated"], "option_count": len(options), "holds": row["hold_reasons"],
                    "options": [{"option_index": o["option_index"], "label": o["label"],
                                 "available": o["available"], "eligible": o["eligible_for_quote"],
                                 "blocked": o["blocking_hold_reasons"]} for o in options]})
        if target and (blocked := disabled_event_option(report, target)):
            disabled = blocked
    return result, disabled


def authorize(service, action, candidate):
    """Called inside the Broker's existing candidate_validator gate."""
    proof = candidate.construction_evidence["event_choice"]
    category = proof["category"]
    if (category not in CATEGORIES or action.application_id != APPLICATION
            or candidate.construction_source != SOURCE or candidate.scope != SCOPE):
        raise ValueError("Event quote category/application binding differs")
    grants = getattr(service, "event_categories_source", None)
    if grants is None or category not in grants(candidate.actor_country_id):
        raise ValueError("Event category grant is absent or revoked")
    if proof.get("requires_irreversible_authorization"):
        grant = getattr(service, "event_irreversible_source", None)
        if grant is None or grant(candidate.actor_country_id) is not True:
            raise ValueError("Irreversible event grant is absent or revoked")
    return choice_department(proof)


def department_for_offer(service, instance_id):
    action = service._offer_action(instance_id)
    candidate = service.store.get(action.candidate.candidate_id)
    if action.action_type != ACTION or candidate.construction_source != SOURCE:
        raise ValueError("Expected a server-issued event quote")
    return choice_department(candidate.construction_evidence["event_choice"])


def query(service, frame, tool, target, filters, caller_values, limit, result):
    from iag.applications.native_discovery import _matches, _same_frame

    window = _window(service)
    live = service.client.inspect_campaign_identity()
    if not campaign_actor_matches(service.provider.context, service.authority.actor_country_id, live):
        raise ValueError("Event quotation requires the current actor")
    rows = []
    prepared, disabled = _prepared(window, target, rows)
    opened = window["state"]["open_events"]
    total = len(opened["events"])
    result["event_window"] = {"observed_at": live.get("date"), "open": total, "in_department": len(rows),
        "filtered_by_department": total - len(rows), "events": rows,
        "eligible_options": len(prepared), "truncated": opened.get("truncated", False),
        "valid_while": "Same campaign, event, option and eligibility. Rechecked before Post.",
        "refresh": {"action_type": ACTION, "limit": 16}}
    if disabled:
        code = disabled["reason_code"] or "player_event_option_not_allowed_by_game"
        result["rejected"].append({"target": target, "native_rule_false": True, "reason_code": code,
                                   "reason": disabled["reason_text"] or code})
    matched = [(selected, proof) for selected, proof in prepared
               if (target is None or all(selected.get(k) == v for k, v in target.items()))
               and _matches(selected, filters)
               and all(selected.get(k) == v for k, v in caller_values.items())]
    for selected, proof in matched:
        department = choice_department(proof)
        native = service.client.validate_player_event_option(
            request_id="event-quote-" + uuid.uuid4().hex, **window["session"], **selected)
        result["coverage"]["validation_attempts"] += 1
        if window["state"]["paused"] and native["game_date"] != window["state"]["game_date"]:
            from iag.platform.session_policy import SessionWriteDenied
            try:
                _check_clock(service, window, selected, proof, native, department)
            except SessionWriteDenied as error:
                raise ValueError(str(error)) from error
        proof = {**proof, "game_date": native["game_date"]}
        if native["native_is_valid"] is not True:
            result["rejected"].append({"target": selected, "native_rule_false": True,
                "reason": native["native_reason"], "native_validation": native,
                **({"reason_code": native["reason_code"]} if native.get("reason_code") else {})})
            continue
        quote = {"target": selected, "proof": proof, "department": department, "native_validation": native}
        identity = hashlib.sha256(canonical([
            service.store.context.model_dump(mode="json"), SOURCE, selected, proof,
            native["human"], native["sdk_fingerprint"]]).encode()).hexdigest()
        candidate = NativeCapability(
            candidate_id=identity, context=service.store.context,
            command_name="select_event_option", class_name="CSelectEventOptionCommand",
            actor_field="country_id", actor_country_id=window["country"],
            construction_source=SOURCE, construction_evidence={"event_choice": proof},
            bindings=(), target=selected, scope=SCOPE,
            tool=tools(service.provider)[0].model_copy(update={"verification_state": "build_validation_pending"}),
            validation={"status": "native_valid", "native_is_valid": True, "submitted": False,
                "world_identity": native["world_identity"], "country_id": native["country_id"],
                "game_date_before": native["game_date"], "game_date_after": native["game_date"],
                "native_reason": native["native_reason"], "event_quote": quote})
        candidate = service.store.register_windows_event(candidate, native)
        _same_frame(service, frame)
        result["instances"].append(service._record_offer(
            ACTION, candidate, frame, tool,
            {"source": "bound_runtime_event_and_effective_rules", "department": department,
             **proof, "human": native["human"], "price": None, "price_status": "not_quoted"}))
        offer = result["instances"][-1]
        offer["execution_arguments"] = {"instance_id": offer["instance_id"]}
        result["coverage"]["validated"] += 1
        if len(result["instances"]) == limit:
            break
    result["coverage"].update(scope=SCOPE, domain_complete=not opened.get("truncated"), ranking_complete=True)
    holds = sorted({reason for row in rows for reason in row["holds"]})
    reason = ("no_open_events" if not total else "other_department" if not rows else
              "no_matching_event_or_option" if prepared and not matched else
              ",".join(holds) or ("no_options" if not any(r["options"] for r in rows) else "no_available_option"))
    return {**result, "status": "native_valid" if result["instances"] else "rule_not_satisfied",
            "reason": "" if result["instances"] else (
                result["rejected"][0]["reason"] if result["rejected"] else reason)}


def execute(service, action):
    from iag.platform.player_event_windows import EventFrameChanged, EventOptionUnavailable, revalidate_prepared_event_choice
    from iag.platform.session_policy import SessionWriteDenied
    from .native_runtime import NativeRuntimeError

    candidate = service.store.get(action.candidate.candidate_id)
    authorize(service, action, candidate)
    prior = service.store.reserve(action.request_id, candidate, action.authority.actor_country_id, candidate.target)
    if prior is not None:
        return prior
    frame = service._frame()
    try:
        window = _window(service)
        proof = candidate.construction_evidence["event_choice"]
        department = choice_department(proof)
        def validate(current):
            return revalidate_prepared_event_choice(
                service.client, current["session"], current["state"],
                quote=candidate.validation["event_quote"], **_context(current, department))
        try:
            fresh = validate(window)
            native = fresh["native_validation"]
        except EventFrameChanged as change:
            native = change.native
            window = _check_clock(service, window, candidate.target, proof, native, department)
            if native["native_is_valid"] is not True:
                raise EventOptionUnavailable(native.get("reason_code") or "native_event_is_valid_false",
                                             native["native_reason"] or None)
        if any(native.get(k) != candidate.validation["event_quote"]["native_validation"].get(k)
               for k in ("event_key", "option_key", "human", "sdk_fingerprint")):
            raise ValueError("Native event or option key changed after quotation")
        basis = service.windows_save_basis(candidate)
        if "department_effect_basis" not in basis:
            raise ValueError("Event pre-Post save basis unavailable")
        from .native_capabilities import BEFORE_POST
        BEFORE_POST.get()()
    except EventOptionUnavailable as error:
        return service.store.reject_before_post(action.request_id, candidate, str(error), {
            "event_option_unavailable": {"reason_code": error.reason_code, "reason_text": error.reason_text}})
    except (ValueError, OSError, SessionWriteDenied, NativeRuntimeError) as error:
        return service.store.reject_before_post(action.request_id, candidate, str(error))
    try:
        reply = service.client.select_player_event_option(
            request_id="event-post-" + hashlib.sha256(action.request_id.encode()).hexdigest(),
            **window["session"], **candidate.target, expected_binding=native)
    except Exception as error:
        # The durable reservation already exists; an absent reply is never replay permission.
        return service.store.finish(action.request_id, candidate,
                                    {"submitted": False, "uncertainty": str(error), **basis})
    if reply.outcome in {NativeRuntimeOutcome.REJECTED, NativeRuntimeOutcome.CONFLICT}:
        reason = ("event_post_blocked_before_submission" if reply.detail == "single_player_confirmed"
                  else reply.detail)
        evidence = {"native_runtime_result": reply.model_dump(mode="json")}
        if reason == "player_event_option_not_allowed_by_game" and reply.target_echo.startswith("{"):
            try:
                blocked = json.loads(reply.target_echo)
            except ValueError:
                blocked = {}
            if (blocked.get("schema") == "ogas.player_event_unavailable.v1"
                    and isinstance(blocked.get("reason_text"), str) and blocked["reason_text"]):
                reason = blocked["reason_text"]
                evidence["event_option_unavailable"] = {"reason_code": reply.detail, "reason_text": reason}
        return service.store.reject_before_post(action.request_id, candidate, reason, evidence)
    submitted = (reply.outcome == NativeRuntimeOutcome.CONFIRMED
                 and reply.detail == "native_postcondition_open_event_consumed") or (
                     reply.outcome == NativeRuntimeOutcome.PENDING and reply.detail in {
                         "open_event_still_open_after_post", "player_event_postcondition_scan_incomplete"})
    return service.store.finish(action.request_id, candidate, {
        "submitted": submitted, "native_runtime_result": reply.model_dump(mode="json"),
        "native_post": {"request_id": reply.request_id, "count": 1, "known_reply": submitted},
        "event_binding": {**proof, "human_id": native["human"]}, **basis})
