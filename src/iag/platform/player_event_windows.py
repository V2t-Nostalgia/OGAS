"""Session-bound event observation and exact candidate preparation.

The normal Edition has no event writer. This module never sends a selection.
"""

from uuid import uuid4
import hashlib
import json

from iag.stellaris.execution.event_product import CATEGORIES
from iag.stellaris.execution.player_event_choices import disabled_event_option, match_runtime_choices, runtime_event_rows
from iag.stellaris.execution.native_runtime import NativeRuntimeError
from iag.stellaris.game_knowledge import normalized_version, SUPPORTED_46_SAVE_RULE_VERSIONS

from .session_policy import SessionWriteDenied


class EventFrameChanged(SessionWriteDenied):
    """The simulation advanced between the window read and the predicate check."""

    def __init__(self, native):
        self.native = native
        super().__init__("Paused event window changed. Refresh the current options.")


class EventOptionUnavailable(SessionWriteDenied):
    def __init__(self, reason_code, reason_text):
        self.reason_code = reason_code
        self.reason_text = reason_text
        super().__init__(reason_text or reason_code)


def granted_categories(service, country):
    """The saved choice, or every category.

    The irreversible grant stays separate and off.
    """
    stored = service.store.get("player_event_categories/" + service.session_id, str(country), None)
    return tuple(CATEGORIES) if stored is None else tuple(stored)


def _require_event_grant_scope(service, country, *, before_governance=False):
    # save_desktop_execution refreshed the campaign and guard before dispatching
    # the action, category or irreversible grant under the same lock.
    reason = service._desktop_execution_reason(country)
    if reason and not (before_governance and reason == "governance_required"):
        raise SessionWriteDenied(reason)
    if normalized_version(service._selected_edition()["game_version"]) not in SUPPORTED_46_SAVE_RULE_VERSIONS:
        raise SessionWriteDenied("edition_action_unavailable")


def irreversible_granted(service, country):
    return service.store.get("player_event_irreversible/" + service.session_id, str(country), False) is True


def change_irreversible_grant(service, country, enabled):
    if type(enabled) is not bool:
        raise ValueError("Choose a boolean irreversible-event grant.")
    if not service._desktop_player_matches(country):
        raise SessionWriteDenied("campaign_identity_required")
    if enabled:
        _require_event_grant_scope(service, country)
    service.store.put("player_event_irreversible/" + service.session_id, str(country), enabled)


def change_category(service, country, category, enabled):
    if not isinstance(category, str) or category not in CATEGORIES or type(enabled) is not bool:
        raise ValueError("Choose an event category and a boolean grant.")
    current = set(granted_categories(service, country))
    if enabled:
        _require_event_grant_scope(service, country)
        current.add(category)
    else:
        current.discard(category)
    service.store.put("player_event_categories/" + service.session_id, str(country), sorted(current))


def paired_event_state(before, options, after):
    """Join pause provenance to the dedicated option query."""
    first, last = before.get("open_events"), after.get("open_events")
    if first is None or last is None:
        raise ValueError("The bound Runtime did not return player-event provenance.")

    def ids(rows):
        values = [(row["open_event_id"], row["event_key"]) for row in rows]
        if len(set(values)) != len(values):
            raise ValueError("Duplicate event provenance.")
        return set(values)

    keys = ("country_id", "process_start_ticks", "epoch")
    if (any(first.get(key) != last.get(key) for key in keys)
            or ids(first["events"]) != ids(last["events"])
            or (not any(state["truncated"] for state in (first, last, options))
                and ids(last["events"]) != ids(options["events"]))):
        raise ValueError("The current event window changed during observation.")
    return {**after, "event_epoch": last["epoch"], "open_events": {**options, "truncated": any(
        state["truncated"] for state in (first, last, options))}}


def prepare_event_window(state, *, rules, locale, country, categories, role=None, irreversible_granted=None):
    """Build display and preparation targets in either running or paused state."""
    if state.get("schema") != "ogas.pause_control.v1" or type(state.get("paused")) is not bool:
        raise ValueError("Event preparation requires a verified pause state.")
    rows, truncated = runtime_event_rows(state["open_events"], country)
    report, offers = match_runtime_choices(
        rows, country_id=country, rules=rules, locale=locale, categories=categories, role=role,
        truncated=truncated, paused=state["paused"], irreversible_granted=irreversible_granted,
    )
    binding = {"game_date": state.get("game_date"), "event_epoch": state.get("event_epoch")}
    # A second managed popup can close while this one is being handled.
    # Freeze all options of this event, independent of its neighbours.
    digests = {}
    if "managed_event_digest" in state:
        digests = {row["open_event_id"]: hashlib.sha256(json.dumps(
            row, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            for row in state["open_events"]["events"]}
    prepared = []
    for target, proof in offers:
        evidence = {**proof, **binding}
        if digests:
            evidence["managed_event_digest"] = digests[target["open_event_id"]]
        prepared.append((target, evidence))
    return {**report, "game_date": binding["game_date"], "paused": state["paused"]}, prepared


def exact_event_choice(state, *, rules, locale, country, categories, role, quoted, irreversible_granted=None):
    """Recheck a prepared selector, its rule binding and the category grant."""
    report, eligible = prepare_event_window(state, rules=rules, locale=locale, country=country,
                                           categories=categories, role=role, irreversible_granted=irreversible_granted)
    target, evidence = quoted
    match = next(((current, proof) for current, proof in eligible
                  if current == target and proof == {**evidence, "game_date": proof["game_date"]}), None)
    if match is None:
        if blocked := disabled_event_option(report, target):
            raise EventOptionUnavailable(blocked["reason_code"] or "player_event_option_not_allowed_by_game",
                                         blocked["reason_text"])
        raise SessionWriteDenied("The current event or selected option is no longer eligible.")
    return match



def validate_prepared_event_choice(client, session, state, *, rules, locale, country, categories, role, quoted,
                                   irreversible_granted=None):
    """Quote a category-routed eligible selector without a writer or execution handle."""
    target, proof = exact_event_choice(state, rules=rules, locale=locale, country=country,
                                      categories=categories, role=role, quoted=quoted,
                                      irreversible_granted=irreversible_granted)
    from iag.stellaris.execution.event_product import choice_department
    if choice_department(proof) != role:
        raise SessionWriteDenied("The selected event belongs to another department.")
    native = client.validate_player_event_option(
        request_id="event-quote-" + uuid4().hex, **session, **target)
    if state["paused"] and native["game_date"] != state["game_date"]:
        raise EventFrameChanged(native)
    proof = {**proof, "game_date": native["game_date"]}
    if native["native_is_valid"] is not True:
        raise EventOptionUnavailable(native.get("reason_code") or "native_event_is_valid_false",
                                     native["native_reason"] or None)
    return {"target": target, "proof": proof, "department": role,
            "native_validation": native, "execution_available": False}


def revalidate_prepared_event_choice(client, session, state, *, quote, **context):
    """Re-evaluate category grant, rule effects and the game predicate before a later writer."""
    current = validate_prepared_event_choice(
        client, session, state, quoted=(quote["target"], quote["proof"]), **context)
    if any(current["native_validation"][key] != quote["native_validation"][key]
           for key in ("sdk_fingerprint", "human")):
        raise SessionWriteDenied("The event runtime changed after quotation.")
    return current


def _event_context(service, country):
    host = service._windows_native_session
    if host and host["country_id"] == country:
        return host
    if not host:
        return None
    try:
        context, _ = service._managed_controller().bind(country, read_only=True)
        return context
    except (NativeRuntimeError, OSError, ValueError, KeyError, SessionWriteDenied):
        return None


def _capture_event_state(service, client, context):
    session = {key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")}
    from iag.stellaris.execution.execution_scope import is_managed_session
    managed = is_managed_session(context)
    pause_context = service._windows_native_session if managed else context
    pause_session = {key: pause_context[key] for key in session}
    before = client.pause_control_status(request_id="event-frame-" + uuid4().hex, **pause_session)
    options = client.player_events(request_id="event-options-" + uuid4().hex, **session)
    if not managed:
        after = client.pause_control_status(request_id="event-check-" + uuid4().hex, **pause_session)
        return paired_event_state(before, options, after)
    # Pause ownership belongs to the host. The inbox belongs to the scoped empire.
    checked = client.player_events(request_id="managed-event-check-" + uuid4().hex, **session)
    after = client.pause_control_status(request_id="event-frame-check-" + uuid4().hex, **pause_session)
    if options != checked or options.get("country_id") != context["country_id"]:
        raise ValueError("The managed event window changed during observation.")
    digest = hashlib.sha256(json.dumps(options, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {**after, "open_events": options, "event_epoch": None, "managed_event_digest": digest}


def execution_event_window(service, country):
    """Trusted platform capture shared by event quotation and pre-Post validation."""
    context = _event_context(service, country)
    if not context or service._desktop_execution_reason(country) is not None:
        raise SessionWriteDenied("Event execution requires a bound authorized empire.")
    service._require_own_runtime()
    client = service.executor.native_client()
    session = {key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")}
    state = _capture_event_state(service, client, context)
    rules = service._rules
    event_rules = (rules.event_choices if rules and rules.package.status == "ready"
                   and normalized_version(rules.package.game_version) in SUPPORTED_46_SAVE_RULE_VERSIONS
                   and normalized_version(rules.package.game_version) == normalized_version(service._selected_edition()["game_version"]) else None)
    return {"state": state, "session": session, "rules": event_rules,
            "country": country, "locale": service.settings().get("player_language", "en"),
            "categories": granted_categories(service, country),
            "irreversible_granted": (irreversible_granted(service, country)
                                     if service._desktop_player_matches(country) else None)}


def observe_live_events(service, country, locale):
    context = _event_context(service, country) if service._desktop_native else None
    if not context:
        return None
    from iag.stellaris.execution.execution_scope import is_managed_session
    if (not is_managed_session(context)
            and service._desktop_execution_reason(country) not in {None, "governance_required"}):
        return None
    edition = service._selected_edition()
    if normalized_version(edition["game_version"]) not in SUPPORTED_46_SAVE_RULE_VERSIONS:
        return None

    rules = service._rules
    event_rules = (rules.event_choices if rules and rules.package.status == "ready"
                   and normalized_version(rules.package.game_version) in SUPPORTED_46_SAVE_RULE_VERSIONS
                   and normalized_version(rules.package.game_version) == normalized_version(edition["game_version"]) else None)
    try:
        service._require_own_runtime()
        client = service.executor.native_client()
        session = {key: context[key] for key in ("country_id", "world_identity", "instance_id", "token")}
        from iag.stellaris.execution.execution_scope import is_managed_session
        if is_managed_session(context):
            snapshot = _capture_event_state(service, client, context)
        else:
            before = client.pause_control_status(request_id="event-view-" + uuid4().hex, **session)
            provenance = before.get("open_events")
            if provenance is None:
                return None
            if not provenance["events"] and not provenance["truncated"]:
                return {"events": [], "game_date": before["game_date"], "paused": before["paused"], "truncated": False}
            options = client.player_events(request_id="event-options-" + uuid4().hex, **session)
            after = client.pause_control_status(request_id="event-check-" + uuid4().hex, **session)
            snapshot = paired_event_state(before, options, after)
        report, _ = prepare_event_window(snapshot, rules=event_rules, locale=locale, country=country,
                                         categories=granted_categories(service, country),
                                         irreversible_granted=(irreversible_granted(service, country)
                                                               if not is_managed_session(context) else None))
        return report
    except (NativeRuntimeError, OSError, ValueError, KeyError, SessionWriteDenied):
        # Save evidence remains available and tagged as such after a failed live query.
        return None
