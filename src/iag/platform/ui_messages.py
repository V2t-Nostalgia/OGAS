"""Presentation metadata for Bridge-owned text; raw API text stays unchanged."""

from __future__ import annotations

import re


def message(key: str, **params) -> dict:
    return {"key": key, "params": params}


def tagged(value: dict, **fields: dict) -> dict:
    return {**value, "_messages": {**value.get("_messages", {}), **fields}}


def setup_message(code: str) -> dict | str:
    if code.startswith("model_not_configured:"):
        role = code.split(":", 1)[1]
        if role in {"supreme", "economy", "military", "diplomacy"}:
            return message("setup.model_not_configured", role=message("role." + ("supreme_leader" if role == "supreme" else role)))
    match = re.fullmatch(r"hima_experts_not_configured:need_(\d+)_got_(\d+)", code)
    if match:
        return message("platform.expert_count", required=int(match[1]), actual=int(match[2]))
    return code


IDENTITY_REASONS = {
    "identity matches the current observation": "matches",
    "the bound game session changed": "session_changed",
    "no current observation of the save": "no_observation",
    "the empire is absent from the current save": "empire_absent",
    "the empire is no longer the save's human player": "not_player",
}

ERROR_KEYS = {
    "Authentication required.": "authentication",
    "Unknown route.": "route",
    "Request body is too large.": "body_size",
    "Save has no gamestate.": "no_gamestate",
    "Choose an existing Stellaris .sav file.": "save_file",
    "follow_latest must be a boolean.": "follow_latest",
    "Inspect a save before confirming the player's empire.": "inspect_first",
    "Confirm the save's human-player empire; other countries are not your viewpoint.": "human_player",
    "Confirm your empire before opening the bridge.": "confirm_first",
    "Private empire state is only available for your own empire; other managed empires expose configuration and health only.": "private_scope",
    "No game observation is available.": "no_observation",
    "Load the current save before selecting managed empires.": "load_first",
    "An AI empire can be selected only once.": "duplicate_empire",
    "Country ID is out of range.": "country_range",
    "The active game session changed.": "session_changed",
    "Empire is not registered in this session.": "empire_missing",
    "Choose a valid role and a message of 1–12000 characters.": "chat_input",
    "Rules query requires a non-empty key or query.": "rules_query",
    "Configure the game installation path before indexing rules.": "rules_game_installation",
    "Rules configuration changed during indexing; retry the query.": "rules_index_changed",
    "Military status is disabled for this empire.": "military_disabled",
    "Military operations are disabled for this empire.": "military_disabled",
    "Unknown military operation.": "military_operation",
    "Diplomacy is disabled for this empire.": "diplomacy_disabled",
    "Only OGAS-owned diplomacy is supported": "diplomacy_owned",
    "Session ID cannot be empty.": "session_empty",
    "poll_seconds must be a number between 1 and 60.": "poll_interval",
    "rules must be a configuration object.": "rules_object",
    "native_capabilities must be a configuration object.": "capabilities_object",
}


def is_decision_window_hold(reason: str | None) -> bool:
    # The old Harness generic denial had no evidence of multiplayer.
    return reason in {"game_not_paused", "decision_window_unavailable", "multiplayer_autonomy_unavailable"}


def multiplayer_revocation_text(reason: str, language: str) -> str:
    """Plain-text counterpart of Bridge's execution.revoked.* for stored chat replies."""
    zh = language == "zh-CN"
    if reason == "multiplayer_host_attempt":
        detail = "尝试主持多人游戏" if zh else "attempted to host a multiplayer game"
    elif reason in {"multiplayer_join_attempt", "multiplayer_connect_attempt", "multiplayer_matchmaking_connect"}:
        detail = "尝试加入多人游戏" if zh else "attempted to join a multiplayer game"
    else:
        detail = "检测到多人活动或无法确认单人状态" if zh else "multiplayer activity detected or single-player status unconfirmed"
    if zh:
        return f"多人保护已锁定（{detail}）。本次运行期间不会恢复。请关闭并重新启动 OGAS。"
    return f"Multiplayer protection is locked ({detail}). It will stay locked for this run. Close and restart OGAS."


def error_message(text: str) -> dict | None:
    code = text.split(":", 1)[0]
    if code in {"multiplayer_locked", "multiplayer_autonomy_revoked"}:
        return message("execution.grant.multiplayer_locked")
    if code in {"adapter_required", "read_only", "campaign_identity_required",
                "single_player_required", "governance_required"}:
        return message("execution.grant." + code)
    if code == "campaign_mismatch":
        return message("execution.grant.campaign_identity_required")
    if code == "game_not_paused":
        return message("dept.state.waiting_pause")
    if code in {"decision_window_unavailable", "multiplayer_autonomy_unavailable"}:
        return message("platform.error.decision_window")
    if code == "Content symlink escapes layer root":
        return message("rules.index.recovery_linked")
    if code == "chat_interrupted":
        return message("chat.delivery.interrupted")
    key = ERROR_KEYS.get(text)
    if key:
        return message("platform.error." + key)
    for prefix, suffix in (("Missing or unknown field: ", "field"), ("Unknown setting: ", "setting")):
        if text.startswith(prefix):
            return message("platform.error." + suffix, name=text[len(prefix):])
    if text.endswith(" must be a boolean."):
        return message("platform.error.boolean", name=text.removesuffix(" must be a boolean."))
    return None


def identity_messages(value: dict) -> dict:
    key = IDENTITY_REASONS.get(value["reason"])
    return tagged(value, reason=message("platform.identity." + key)) if key else value


def attention_messages(item: dict) -> dict:
    kind = item["kind"]
    titles = {
        "observation_error": "observation_error", "war": "war", "config_error": "config_error",
        "execution_uncertain": "uncertain", "correction_required": "correction",
        "meeting_invitation": "meeting", "draft_awaiting_signature": "signature", "delivery_uncertain": "delivery",
    }
    if kind not in titles:
        return item
    params = {}
    if kind == "config_error":
        params["role"] = message("role." + item["refs"]["role"])
    fields = {"title": message("platform.attention." + titles[kind], **params)}
    if kind == "config_error":
        fields["detail"] = message("platform.configure_model")
    elif kind == "execution_uncertain":
        fields["detail"] = message("platform.no_resend")
    return tagged(item, **fields)


def event_messages(event: dict, payload: dict, original_kind: str) -> dict:
    fields = {}
    if original_kind == "automatic_turn":
        fields["title"] = message("pause.event.generic")
    elif original_kind == "department_reply":
        fields["title"] = message("platform.event.reply", role=message("role." + str(payload.get("role"))))
    elif original_kind == "harness_tick":
        fields["title"] = message("platform.event.progress")
        # Counts are presentation only; native receipts and raw errors are retained.
        fields["detail"] = message("platform.event.progress_detail", roles=[message("role." + ("supreme_leader" if role == "supreme" else role)) for role in payload.get("planned_roles") or []],
                                  submitted=len(payload.get("submitted") or []), verified=len(payload.get("verified") or []),
                                  corrections=len(payload.get("corrections") or []), errors=[error_message(str(error)) or message("platform.api.job_failed")
                                          for error in (payload.get("errors") or [])[:3]])
    elif original_kind == "proposal_observed":
        fields["title"] = message("obs." + event["refs"]["stage"])
        fields["detail"] = message("obs.proposalTarget", proposal=message("gdip.operation." + payload["target"]["proposal"]),
                                   id=payload["target"]["target_country_id"])
    elif original_kind in {"diplomatic_mail_archived", "diplomatic_mail_settled"}:
        delivered = payload.get("reply_id") and payload.get("received_event_id")
        fields["title"] = message("obs.replyDelivered" if delivered else "obs." + original_kind)
    elif original_kind == "execution_finished":
        tier = "recorded" if event.get("verification_tier") == "domain_state" else event["phase"]
        action = payload.get("action_type")
        label = message("execution.action." + action) if action in {"start_research", "move_fleet", "build_building"} else (action or message("platform.action"))
        fields["title"] = message("platform.event.execution", action=label, state=message(
            "execution.receipt.confirmed_by_live_read" if event.get("verification_tier") == "live_read" else "tier." + tier))
        if payload.get("error"):
            fields["detail"] = error_message(str(payload["error"])) or message("tier." + tier)
        if payload.get("error") == "event_post_blocked_before_submission":
            fields["detail"] = message("obs.notPosted")
    elif original_kind == "job_failed":
        job = payload.get("job_kind")
        title = message("platform.job." + job) if job in {"governance", "chat"} else message("platform.background")
        fields["title"] = message("platform.event.job_failed", job=title)
        fields["detail"] = error_message(str(payload.get("error") or "")) or message("platform.api.job_failed")
    elif original_kind == "observation_changed":
        fields = {"title": message("platform.event.observation"), "detail": message("platform.event.observed_date", date=payload.get("game_date"))}
    elif original_kind in {"campaign_mismatch", "campaign_binding_restored"}:
        bound = (payload.get("bound") or {}).get("campaign")
        actual = payload.get("actual") or {}
        name = actual.get("campaign_name") or actual.get("campaign") or bound or "—"
        if original_kind == "campaign_mismatch":
            fields["title"] = message("platform.event.campaign_mismatch")
            source = "save" if payload.get("source") == "save" else "runtime"
            key = "uuid" if payload.get("reason") == "galaxy_uuid_mismatch" else "mismatch_" + source
            fields["detail"] = message("platform.event.campaign_" + key, actual=name, bound=bound or "—")
        else:
            fields["title"] = message("platform.event.campaign_verified")
            previous = (payload.get("previous_bound") or {}).get("campaign")
            source = "save" if payload.get("source") == "save" else "runtime"
            evidence = message("launch.campaign.source_" + source)
            key = "campaign_switched" if previous and previous != bound else "campaign_restored"
            fields["detail"] = message("platform.event." + key, previous=previous, bound=bound or name,
                                       actual=name, evidence=evidence)
    elif original_kind == "identity_confirmed":
        fields["title"] = message("platform.event.identity")
    elif original_kind.startswith("diplomacy_"):
        keys = {"diplomacy_inbound": "note", "diplomacy_meeting_invitation": "meeting", "diplomacy_draft_awaiting_signature": "signature",
                "diplomacy_published": "published", "diplomacy_delivery": "delivery", "diplomacy_trigger_error": "dip_error", "diplomacy_trigger_terminal_failure": "dip_failed"}
        fields["title"] = message("platform.event." + keys.get(original_kind, "diplomacy"))
        if original_kind == "diplomacy_trigger_planning_hold":
            fields["title"] = message("platform.diplomacy_planning_hold")
    return tagged(event, **fields) if fields else event


def startup_messages(step: dict) -> dict:
    fields = {"label": message("platform.startup." + step["id"])}
    text = step.get("detail")
    detail_keys = {
        "no optional modules": "no_modules", "waiting for the first observation": "waiting_observation",
        "no empire confirmed": "no_identity", "operations ledger open": "ledger_open",
        "all departments configured": "configured", "waiting for empire identity": "waiting_identity",
        "not attached; game writes are disabled": "native_absent", "manual ticks only": "manual_ticks",
        "The Galaxy Meeting module is disabled.": "dip_disabled",
        "No other OGAS-managed empire takes part in diplomacy yet.": "dip_no_peer",
    }
    if text in detail_keys:
        fields["detail"] = message("platform." + detail_keys[text])
    return tagged(step, **fields)
