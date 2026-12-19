"""Private desktop projection of the local player's explicitly named AI claims."""
from __future__ import annotations

import hashlib
import json

from .session_policy import SessionWriteDenied


def selected(service):
    """Keep acknowledged desktop claims separate from the diplomacy experiment."""
    return {int(key) for key, row in service.store.items("managed_empires/" + service.session_id).items()
            if row.get("desktop_selected") and row.get("desired")}


def participant(service, country):
    row = service.store.get("managed_empires/" + service.session_id, str(country), {})
    if not row.get("desktop_selected") or not row.get("desired") or row.get("state") != "active":
        return False
    if service.gate.status().sticky_locked or not service.empire_enabled(country):
        return False
    try:
        return service._managed_actor_ready(country)
    except (RuntimeError, ValueError, OSError):
        return False


def inspect_persisted(service, country_id):
    """The desktop toggle permits just the acknowledged AI empires, never an operator write."""
    from .agents import ROLE_OF

    try:
        prefs = json.loads(service.desktop_preferences.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        prefs = {}
    dev = prefs.get("developer") if isinstance(prefs, dict) else None
    if not isinstance(dev, dict) or dev.get("enabled") is not True:
        raise PermissionError("Developer observation is disabled.")
    guard = service._require_own_runtime()
    if guard.get("sticky_locked") or guard.get("write_allowed") is not True:
        raise SessionWriteDenied("single_player_required")
    session = service.session_id
    galaxy = service._observed_galaxy_uuid()
    claimed = service.store.items("managed_empires/" + session)
    allowed = {int(key) for key, row in claimed.items() if galaxy and row.get("galaxy_uuid") == galaxy
               and row.get("desktop_selected") and row.get("desired") and not row.get("pending_operation")
               and row.get("state") in {"active", "decision_paused"} and service.empire_enabled(int(key))}
    if country_id is not None and country_id not in allowed:
        raise PermissionError("Managed empire required.")
    names = {row["country_id"]: row["name"] for row in service.empires()}
    rows = []
    for country in sorted(allowed if country_id is None else {country_id}):
        # What its ministers said and did, what they asked to be woken for, and when each last reviewed.
        wake = service.store.items("agent_wake/" + service.agent_history.scope)
        notes = service.store.items("agent_reminders/" + service.agent_history.scope)
        rows.append({"country_id": country, "name": names.get(country),
                     "chat": {role: service.agents.transcript(country, role)["items"] for role in ROLE_OF},
                     "plans": {role: notes.get(f"{country}/{role}", []) for role in ROLE_OF},
                     "state": {"control": claimed[str(country)]["state"],
                               "last_review": {role: wake.get(f"{country}/{role}") for role in ROLE_OF}}})
    if service.gate.status().sticky_locked or service.session_id != session:
        raise SessionWriteDenied("campaign_identity_required")
    return {"schema": "ogas.platform.developer_empires.v1", "read_only": True, "session_id": session,
            "empires": rows}


def _pause_controls(pause):
    result = {key: pause[key] for key in (
        "supported", "campaign_id", "enabled", "pause_on_submit", "capability", "permission_issue")}
    external = pause.get("external_pause")
    if external:
        result["external_pause"] = {"game_date": external.get("game_date"),
                                    "event_popup": (external.get("cause") or {}).get("kind") == "event_popup"}
    window = pause.get("window") or {}
    result["phase"] = window.get("phase")
    for key in ("observation_date", "decision_date"):
        if window.get(key):
            result[key] = window[key]
    return result


def _execution_controls(execution):
    # GET and both setting acknowledgements expose the same controls, not private plans.
    result = {key: execution[key] for key in ("session_id", "country_id", "reason", "granted_actions")}
    result["actions"] = [a for a in execution["actions"] if a["supported"] or a["action_type"] in result["granted_actions"]]
    pause = execution.get("automatic_pause")
    if pause:
        result["automatic_pause"] = _pause_controls(pause)
    return result


def settings_response(service, country, result, *, pause_only=False):
    if (service._session_launch or {}).get("test_instance") or service._desktop_player_matches(country):
        return result
    return _pause_controls(result) if pause_only else _execution_controls(result)


def _view(service):
    if not service._desktop_native or service.read_only_planning:
        raise SessionWriteDenied("read_only")
    revoked = bool(service._autonomy_revocation_reason())
    if service.gate.status().sticky_locked:
        raise SessionWriteDenied("multiplayer_locked")
    player = service.bridge.require_player()
    guard = service._require_own_runtime()
    service.gate.observe_native_guard(guard)
    reason = service._desktop_execution_reason(player, guard=guard, release_only=revoked)
    if reason and reason != "governance_required":
        raise SessionWriteDenied(reason)
    controller = service._managed_controller(release_only=revoked)
    capabilities = controller.capabilities()
    control = capabilities["control"]
    if control.get("multiplayer_admission_open") is not True:
        raise SessionWriteDenied("single_player_required")
    galaxy = service._observed_galaxy_uuid()
    if not galaxy or control.get("campaign_uuid") != galaxy:
        raise SessionWriteDenied("campaign_identity_required")
    generation = capabilities["world_generation"]
    scope = hashlib.sha256(str((service.session_id, galaxy, player, guard["process_start_ticks"],
                                generation)).encode()).hexdigest()
    saved = controller.saved()
    native = {row["country_id"]: row for row in control["claimed"] if row["generation"] == generation}
    _, paused = service.desktop_window_state(player, release_only=revoked)
    rows = []
    for country in service.observations.countries():
        ident = country["country_id"]
        if ident == player or not country.get("ai_selectable") or country.get("human_player") or not country["normal"]:
            continue
        local = saved.get(str(ident), {})
        current = native.get(ident)
        sequence = current["claim_sequence"] if current else None
        managed = bool(local.get("desktop_selected") and local.get("desired"))
        if revoked and not (managed and current and local.get("galaxy_uuid") == galaxy):
            continue
        if capabilities.get("restore_blocked") and managed:
            state, operations = "restore_blocked", ["retry_restore", "release"]
        elif current and current["state"] in {"active", "decision_paused"} and managed and local.get("world_generation") == generation and (
                local.get("claim_sequence") == sequence and not local.get("pending_operation")
                and current["state"] == local.get("state")):
            state = current["state"]
            operations = ["pause", "release"] if state == "active" else ["resume", "release"]
        elif (not current and local.get("desired") and local.get("world_generation") is not None
                and local.get("world_generation") != generation):
            state, operations = "expired", ["claim"]
        elif current or local.get("desired"):
            # A restored claim must be explicitly adopted before it can resume decisions.
            state, operations = "reconcile", ["claim", "release"]
        else:
            state, operations = "released", ["claim"]
        if capabilities.get("restore_blocked"):
            operations = [op for op in operations if op not in ("claim", "resume")]
        if revoked:
            operations = ["release"]
        row = {"country_id": ident, "name": country["name"], "state": state, "selected": managed,
               "operations": operations, "claim_sequence": sequence}
        if not revoked and state == "active" and service.empire_enabled(ident):
            row["execution"] = _execution_controls(service.desktop_execution(ident))
        if managed and ident in getattr(service.observations, "failed_countries", {}):
            row["observation_failed"] = True
        rows.append(row)
    if not revoked:
        present = {row["country_id"] for row in rows}
        for key, local in saved.items():
            if (local.get("state") == "extinct" and local.get("desktop_selected")
                    and local.get("galaxy_uuid") == galaxy and local["ended_branch"] == service.observations.timeline
                    and int(key) not in present):
                rows.append({"country_id": int(key), "name": local.get("name") or "", "state": "extinct",
                             "ended_at": local["ended_at"], "selected": False, "operations": [], "claim_sequence": None})
    if revoked and not rows:
        raise SessionWriteDenied("multiplayer_locked")
    return {"session_id": service.session_id, "player_country_id": player, "scope": scope,
            **({"release_only": True} if revoked else {}),
            "available": True, "paused": paused, "empires": rows}


def view(service):
    try:
        return _view(service)
    except (OSError, ValueError, RuntimeError, PermissionError) as error:
        reason = str(error).split(":", 1)[0]
        if reason not in {"multiplayer_locked", "read_only", "campaign_identity_required", "bound_controller_session_required",
                          "adapter_required", "single_player_required", "native_runtime_not_owned"}:
            reason = "control_unavailable"
        return {"available": False, "reason": reason, "empires": []}


def change(service, payload):
    country = payload.get("country_id")
    operation = payload.get("operation")
    if type(country) is not int or not isinstance(operation, str):
        raise ValueError("Choose an AI empire and operation.")
    with service._lock:
        if operation != "release" and service._autonomy_revocation_reason():
            raise SessionWriteDenied("multiplayer_locked")
        current = _view(service)
        if any(current[key] != payload.get(key) for key in ("session_id", "player_country_id", "scope")):
            raise SessionWriteDenied("campaign_identity_required")
        row = next((r for r in current["empires"] if r["country_id"] == country), None)
        if not row or row["claim_sequence"] != payload.get("claim_sequence") or operation not in row["operations"]:
            raise SessionWriteDenied("managed_empire_state_changed")
        # require_scope needs a registered identity. Do not enable any authority before the acknowledgement.
        empires = "empires/" + service.session_id
        key = str(country)
        entry = service.store.get(empires, key)
        if entry is None:
            service.store.put(empires, key, {"country_id": country, "name": row["name"], "enabled": False})
        state = service.managed_empire_control({"session_id": service.session_id, "country_id": country,
                                                "operation": operation})
        enabled = state["state"] in {"active", "decision_paused"}
        service.store.put("managed_empires/" + service.session_id, key, {**state, "desktop_selected": enabled})
        service.store.put(empires, key, {**(entry or {}), "country_id": country, "name": row["name"], "enabled": enabled})
        if state["state"] == "released":
            automatic = service.automatic_turn
            campaign = automatic.scope(country)
            if campaign and automatic.settings(campaign)["enabled"]:
                service.store.put("automatic_turn_settings", campaign, {**automatic.settings(campaign), "enabled": False})
            service.store.put("byoa_action_grants/" + service.session_id, key, [])
        if state["state"] == "active" and service.store.get("modules", "galaxy_meeting", {}).get("enabled") is not False:
            try:
                service._sync_meeting_participants()
                service.errors.pop("diplomacy", None)
            except Exception as error:  # optional module failure cannot undo an acknowledged claim
                service.errors["diplomacy"] = f"{type(error).__name__}: {error}"
                return {"country_id": country, "state": state["state"], "operation": operation,
                        "meeting_error": "meeting_unavailable"}
    if operation in {"pause", "resume", "release"}:
        service.automatic_turn.sync_permission()
    return {"country_id": country, "state": state["state"], "operation": operation}
