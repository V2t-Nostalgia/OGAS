"""Project the durable intent truth tiers into the desktop task-card vocabulary.

Only IntentLedger-validated records are input. This is a projection, never an
effect verifier, and it does not add intent records to the old execution feed.
"""

from copy import deepcopy

_REFUSALS = frozenset(
    {
        "scope_denied",
        "multiplayer_locked",
        "build_unqualified",
        "target_gone",
        "ownership_changed",
        "route_invalid",
        "existing_order_conflict",
        "missing_decision_bound",
        "quote_unavailable",
        "price_out_of_bounds",
        "budget_exceeded",
        "intent_expired",
        "window_unavailable",
        "quote_refresh_exhausted",
    }
)


def project_intent_receipt(record):
    """No quote or bare Post return is promoted to an observed effect."""
    status = record["status"]
    stage = record["receipt_stage"]
    reserved = record["send_right_reserved"]
    phase, raw, tier = "unknown", status, None
    if reserved and status == "save_confirmed" and stage == "save_confirmed":
        phase, raw, tier = "verified", "confirmed_by_save", "save"
    elif (
        reserved
        and status == "posted_pending_observation"
        and stage == "observed_pending_save"
    ):
        phase, raw = "accepted", "provisional_pending_save"
    elif status == "dispatch_unknown":
        phase, raw = "uncertain", "uncertain"
    elif reserved and status == "posted_pending_observation":
        phase, raw = "submitted", "dispatching"
    elif status == "already_in_effect":
        phase = "response"
    elif status == "quoted":
        phase = "quoted"
    elif status in {"received", "quoting"}:
        phase = "planned"
    elif status in _REFUSALS:
        phase, raw = "rejected", "rejected_before_post"
    evidence = record.get("evidence") or {}
    return {
        "schema": "iag.intent_receipt.v1",
        "intent_id": record["intent_id"],
        "request_id": record["request_id"],
        "decision_frame_id": record["intent"]["decision_frame_id"],
        "status": status,
        "reason": record["reason"],
        "phase": phase,
        "raw_state": raw,
        "receipt_stage": stage,
        "verification_tier": tier,
        "native_effect_verified": tier == "save",
        "send_right_reserved": reserved,
        "evidence_refs": {
            key: deepcopy(evidence[key])
            for key in (
                "source",
                "witness_id",
                "observed_game_day",
                "after_game_day",
                "save_sha256",
                "save_captured_at",
                "existing_request_id",
            )
            if key in evidence
        },
    }
