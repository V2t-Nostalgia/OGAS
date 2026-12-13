"""One internal intent, one bounded quote window, at most one send right.

This coordinator never calls a model, pauses a game, or dispatches an old offer.
Production ports currently expose quotes only. Their Native atomic comparison
must be qualified separately before any production port can consume a send right.
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from iag.harness.calendar import GameDate
from iag.harness.intent_ledger import IntentLedger
from iag.stellaris.execution.intent_contract import (
    FrozenIntent,
    IntentError,
    compare_quote,
)
from iag.stellaris.execution.intent_ports import ExecutionPort
from iag.stellaris.execution.intent_receipts import project_intent_receipt

_BINDING_FIELDS = (
    "campaign_id",
    "timeline_id",
    "controller_country_id",
    "actor_country_id",
    "scope_id",
    "scope_generation",
)
_REJECTIONS = frozenset(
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


class IntentExecutor:
    """Use one ledger CAS for both concurrent callers and process restarts."""

    def __init__(
        self,
        ledger: IntentLedger,
        port: ExecutionPort,
        *,
        monotonic: Callable[[], float] = time.monotonic,
        fault: Callable[[str], None] | None = None,
    ) -> None:
        self.ledger = ledger
        self.port = port
        self.monotonic = monotonic
        self.fault = fault or (lambda _: None)

    def execute(self, intent: FrozenIntent) -> dict[str, Any]:
        """A repeat observes the original execution; it cannot buy a new window."""
        registration = self.ledger.register(intent.to_dict())
        record = registration["record"]
        if record["state"] != "received":
            return self._result(record)
        owner = uuid.uuid4().hex
        if not self.ledger.claim(intent.intent_id, owner):
            return self._result(self.ledger.get(intent.intent_id))
        window = None
        try:
            self.fault("claimed_before_window")
            normalized = intent.to_dict()
            window = self.port.open(normalized)
            self._window(intent, window)
            self._run(intent, owner, window)
        except Exception as error:  # noqa: BLE001 - every post-boundary failure is unknown
            # The database, not a Python flag, says whether reserve_dispatch
            # committed before an exception or a lost return from that method.
            record = self.ledger.get(intent.intent_id)
            if record["send_right_reserved"]:
                if record["status"] not in _REJECTIONS:
                    self._finish(
                        intent,
                        owner,
                        "dispatch_unknown",
                        "dispatch_boundary_exception",
                        evidence={"error_type": type(error).__name__},
                        release=False,
                    )
            else:
                status = (
                    error.reason
                    if isinstance(error, IntentError)
                    else "quote_unavailable"
                )
                if status not in _REJECTIONS:
                    status = "quote_unavailable"
                self._finish(
                    intent,
                    owner,
                    status,
                    (error.detail or error.reason)
                    if isinstance(error, IntentError)
                    else "quote_execution_exception",
                    evidence={"error_type": type(error).__name__},
                )
        finally:
            if window is not None:
                # Returning the borrowed window never changes an execution's
                # outcome or reopens its send right.
                try:
                    self.port.close(window)
                except Exception as error:  # noqa: BLE001 - release cannot restore a send right
                    self.ledger.audit(
                        intent.intent_id,
                        owner,
                        "window_release_error",
                        {
                            "error_type": type(error).__name__,
                        },
                    )
                    record = self.ledger.get(intent.intent_id)
                    if record["send_right_reserved"] and record["status"] in {
                        "dispatch_unknown",
                        "posted_pending_observation",
                    }:
                        self._finish(
                            intent,
                            owner,
                            "dispatch_unknown",
                            "window_release_exception_after_dispatch",
                            evidence={"error_type": type(error).__name__},
                            release=False,
                        )
        return self._result(self.ledger.get(intent.intent_id))

    def _window(self, intent: FrozenIntent, window: Mapping[str, Any]) -> None:
        value = intent.to_dict()
        origin = value["origin"]
        binding = window["scope_binding"]
        if any(binding.get(key) != origin[key] for key in _BINDING_FIELDS):
            raise IntentError("scope_denied", "execution_scope_or_timeline_changed")
        if (
            window.get("build_id") != origin["build_id"]
            or window.get("sdk_fingerprint") != origin["sdk_fingerprint"]
        ):
            raise IntentError("build_unqualified", "execution_build_or_sdk_changed")
        current = GameDate.parse(window["game_day"])
        if current < GameDate.parse(origin["decision_game_day"]):
            raise IntentError("scope_denied", "game_day_rolled_back")
        if current > GameDate.parse(value["valid_through_game_day"]):
            raise IntentError("intent_expired", "intent_expired")

    def _run(
        self, intent: FrozenIntent, owner: str, window: dict[str, Any]
    ) -> dict[str, Any]:
        started = self.monotonic()
        deadline = min(started + 2.0, window["deadline_monotonic"])
        last_reason = "quote_not_acquired"
        for attempt in range(1, 3):
            self._window(intent, window)
            if self.monotonic() > deadline:
                return self._exhausted(intent, owner, "execution_deadline_expired")
            attempt_id = f"{intent.intent_id}:quote:{attempt}"
            self.ledger.begin_quote(
                intent.intent_id, owner, attempt_id, self.monotonic()
            )
            self.fault("before_quote")
            try:
                reply = self.port.quote(
                    intent.to_dict(),
                    window,
                    attempt_id=attempt_id,
                    deadline=deadline,
                )
            except Exception as error:
                self.ledger.record_quote(
                    intent.intent_id,
                    owner,
                    attempt_id,
                    {
                        "status": "quote_unavailable",
                        "reason": "readonly_quote_exception",
                        "error_type": type(error).__name__,
                    },
                )
                raise
            recorded_reply = dict(reply)
            if reply["status"] == "quoted":
                recorded_reply["server_mapping"] = self.port.server_mapping(
                    reply["quote"]["quote_id"]
                )
            self.ledger.record_quote(
                intent.intent_id, owner, attempt_id, recorded_reply
            )
            if self.monotonic() > deadline:
                return self._exhausted(intent, owner, "late_readonly_quote")
            if reply["status"] == "refreshable":
                if (
                    reply.get("reason") != "quote_expired"
                    or reply.get("post_invoked") is not False
                ):
                    return self._finish(
                        intent, owner, "quote_unavailable", "unproved_refreshable_quote"
                    )
                last_reason = reply["reason"]
                continue
            if reply["status"] != "quoted":
                return self._reject_reply(intent, owner, reply)
            quote = reply["quote"]
            self._quote_window(intent, window, quote)
            comparison = compare_quote(intent, quote)
            self.ledger.audit(intent.intent_id, owner, "comparison", comparison)
            if not comparison["ok"]:
                return self._finish(
                    intent,
                    owner,
                    comparison["status"],
                    comparison["reason"],
                    evidence={"comparison": comparison, "quote": quote},
                )
            check = self.port.check(intent.to_dict(), window, quote)
            self.ledger.audit(intent.intent_id, owner, "pre_dispatch_check", check)
            if self.monotonic() > deadline:
                return self._exhausted(intent, owner, "pre_dispatch_deadline_expired")
            if check["status"] == "refreshable":
                if (
                    check.get("reason") != "quote_expired"
                    or check.get("post_invoked") is not False
                ):
                    return self._finish(
                        intent, owner, "quote_unavailable", "unproved_refreshable_quote"
                    )
                self.ledger.release_budget(intent.intent_id, owner)
                last_reason = check["reason"]
                continue
            if check["status"] != "quoted":
                return self._reject_reply(intent, owner, check)
            if not self.port.write_enabled:
                return self._finish(
                    intent,
                    owner,
                    "quoted",
                    "conditional_submit_unqualified",
                    evidence={
                        "quote": quote,
                        "comparison": comparison,
                        "budget_status": "not_reserved_display_only",
                    },
                )
            balances = quote.get("balances_fixed")
            if balances is None:
                return self._finish(
                    intent,
                    owner,
                    "quote_unavailable",
                    "current_budget_unknown",
                    evidence={"quote": quote, "comparison": comparison},
                )
            if not self.ledger.reserve_budget(
                intent.intent_id,
                owner,
                comparison["requirements"],
                balances,
                intent.to_dict()["bounds"].get("minimum_stocks", {}),
            ):
                return self._finish(intent, owner, "budget_exceeded", "budget_exceeded")
            self.fault("budget_reserved_before_dispatch")
            # Recheck after taking the shared-budget reservation. This remains
            # pre-send; only submit_if may prove the final atomic conditions.
            check = self.port.check(intent.to_dict(), window, quote)
            self.ledger.audit(
                intent.intent_id, owner, "reserved_pre_dispatch_check", check
            )
            if self.monotonic() > deadline:
                return self._exhausted(intent, owner, "reserved_deadline_expired")
            if check["status"] == "refreshable":
                if (
                    check.get("reason") != "quote_expired"
                    or check.get("post_invoked") is not False
                ):
                    return self._finish(
                        intent, owner, "quote_unavailable", "unproved_refreshable_quote"
                    )
                self.ledger.release_budget(intent.intent_id, owner)
                last_reason = check["reason"]
                continue
            if check["status"] != "quoted":
                return self._reject_reply(intent, owner, check)
            conditions = self._conditions(intent, window, quote, deadline)
            final_quote = {
                **quote,
                "server_mapping": self.port.server_mapping(quote["quote_id"]),
            }
            if not self.ledger.reserve_dispatch(
                intent.intent_id, owner, final_quote, conditions
            ):
                return self._result(self.ledger.get(intent.intent_id))
            self.fault("send_right_persisted_before_submit")
            if self.monotonic() > deadline:
                return self._finish(
                    intent,
                    owner,
                    "quote_refresh_exhausted",
                    "dispatch_reservation_exceeded_deadline",
                    evidence={"request_id": intent.request_id, "post_invoked": False},
                )
            result = self.port.submit_if(conditions)
            self.fault("submit_returned_before_finish")
            self.ledger.audit(intent.intent_id, owner, "submit_if_result", result)
            if (
                result.get("post_invoked") is False
                and self._already_in_effect(intent, result)
                and result["evidence"].get("request_id") == intent.request_id
            ):
                return self._finish(
                    intent,
                    owner,
                    "already_in_effect",
                    "already_en_route",
                    evidence={**result["evidence"], "post_invoked": False},
                )
            if (
                result.get("post_invoked") is False
                and result.get("status") in _REJECTIONS
            ):
                # One conditional call consumed the right even when Native
                # proves it refused before Post. Never call submit_if again.
                return self._finish(
                    intent,
                    owner,
                    result["status"],
                    result["reason"],
                    evidence={
                        **result.get("evidence", {}),
                        "request_id": intent.request_id,
                        "post_invoked": False,
                    },
                )
            if (
                result.get("post_invoked") is True
                and result.get("status") == "posted_pending_observation"
            ):
                return self._finish(
                    intent,
                    owner,
                    "posted_pending_observation",
                    result.get("reason", "post_observed"),
                    evidence=result.get("evidence", {}),
                    release=False,
                )
            return self._finish(
                intent,
                owner,
                "dispatch_unknown",
                "submit_result_not_attributable",
                evidence=result.get("evidence", {}),
                release=False,
            )
        return self._exhausted(intent, owner, last_reason)

    def _quote_window(self, intent, window, quote):
        if (
            quote.get("window_id") != window["window_id"]
            or quote.get("build_id") != window["build_id"]
            or quote.get("sdk_fingerprint") != window["sdk_fingerprint"]
        ):
            raise IntentError("quote_unavailable", "current_quote_window_mismatch")
        self._window(intent, {**window, "game_day": quote["game_day"]})

    @staticmethod
    def _conditions(intent, window, quote, deadline):
        value = intent.to_dict()
        return {
            "intent_id": intent.intent_id,
            "request_id": intent.request_id,
            "action_type": value["action_type"],
            "action_version": value["action_version"],
            "semantic_fingerprint": intent.semantic_fingerprint,
            "targets": value["targets"],
            "amount": value["amount"],
            "bounds": value["bounds"],
            "move": value.get("move"),
            "valid_through_game_day": value["valid_through_game_day"],
            "scope_binding": window["scope_binding"],
            "authorization_scope": {
                "application_id": value["origin"]["application_id"],
                "department": value["origin"]["department"],
                "action_type": value["action_type"],
                "actor_country_id": value["origin"]["actor_country_id"],
                "controller_country_id": value["origin"]["controller_country_id"],
                "scope_id": value["origin"]["scope_id"],
                "scope_generation": value["origin"]["scope_generation"],
            },
            "build_id": window["build_id"],
            "sdk_fingerprint": window["sdk_fingerprint"],
            "permit_id": window["permit_id"],
            "window_id": window["window_id"],
            "quote_id": quote["quote_id"],
            "execution_frame_id": quote["execution_frame_id"],
            "game_day": quote["game_day"],
            "deadline_monotonic": deadline,
            "debits_fixed": quote["debits_fixed"],
            "credits_fixed": quote["credits_fixed"],
            "monthly_upkeep_fixed": quote["monthly_upkeep_fixed"],
        }

    @staticmethod
    def _already_in_effect(intent, reply):
        value = intent.to_dict()
        evidence = reply.get("evidence")
        if not isinstance(evidence, Mapping):
            return False
        order = evidence.get("current_order")
        if not isinstance(order, Mapping):
            return False
        # JSON equality retains integer/bool and integer/float distinctions in
        # the same full references and amount used by the immutable intent.
        return (
            value["action_type"] == "move_fleet"
            and reply.get("status") == "already_in_effect"
            and reply.get("reason") == "already_en_route"
            and evidence.get("source") == "native_runtime"
            and isinstance(evidence.get("witness_id"), str)
            and bool(evidence["witness_id"].strip())
            and order.get("state") == "moving"
            and json.dumps(order.get("targets"), sort_keys=True)
            == json.dumps(value["targets"], sort_keys=True)
            and json.dumps(order.get("amount"), sort_keys=True)
            == json.dumps(value["amount"], sort_keys=True)
        )

    def _reject_reply(self, intent, owner, reply):
        status = reply["status"]
        if status == "already_in_effect":
            if self._already_in_effect(intent, reply):
                return self._finish(
                    intent,
                    owner,
                    status,
                    "already_en_route",
                    evidence=reply["evidence"],
                )
            status = "quote_unavailable"
        if status not in _REJECTIONS:
            status = "quote_unavailable"
        return self._finish(
            intent,
            owner,
            status,
            reply.get("reason", "invalid_quote_reply"),
            evidence=reply.get("evidence", {}),
        )

    def _exhausted(self, intent, owner, reason):
        return self._finish(intent, owner, "quote_refresh_exhausted", reason)

    def _finish(self, intent, owner, status, reason, *, evidence=None, release=True):
        self.ledger.finish(
            intent.intent_id,
            owner,
            status,
            reason,
            evidence=evidence or {},
            release_budget=release,
        )
        return self._result(self.ledger.get(intent.intent_id))

    def _result(self, record):
        return {
            **record,
            "receipt": project_intent_receipt(record),
            "mode": "conditional_execution"
            if record["send_right_reserved"] or self.port.write_enabled
            else "quote_only",
            "write_enabled": self.port.write_enabled,
        }
