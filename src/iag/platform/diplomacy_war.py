"""Drain formal diplomatic decisions through the shared Execution Broker.

Galaxy Meeting owns the decisions. This coordinator binds each decision to one
observed timeline and one immutable execution ID; it never sends diplomatic mail or
replays an ambiguous game write. CB grant and declaration are separate actions.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import UTC, datetime
from types import SimpleNamespace

from .war_observation import war_state

WAR_GOAL = "wg_ogas_enforce_demands"
ACTIONS = frozenset({"grant_diplomatic_dispute_cb", "declare_war"})
TERMINAL = frozenset({"confirmed_by_save", "failed", "rejected", "cancelled"})
FAILED_DEPENDENCY = frozenset({"failed", "rejected", "cancelled"})
ACK_CONFLICT = "ack_conflict"


def game_day(value):
    if isinstance(value, dict):
        parts = (value["year"], value["month"], value["day"])
    else:
        parts = str(value).split(".")
    year, month, day = map(int, parts)
    if year < 0 or not 1 <= month <= 12 or not 1 <= day <= 30:
        raise ValueError("Invalid diplomatic action GameDate.")
    return year * 360 + (month - 1) * 30 + day - 1


class DiplomacyWarCoordinator:
    def __init__(self, service):
        self.service = service
        self._lock = threading.RLock()

    def _namespace(self):
        return f"diplomacy_game_actions/{self.service.session_id}"

    def _quarantine_namespace(self):
        return f"diplomacy_game_action_quarantine/{self.service.session_id}"

    def records(self, country_id):
        return [
            row for row in self.service.store.items(self._namespace()).values()
            if row["intent"]["actor_country_id"] == str(country_id)
        ]

    @staticmethod
    def _intent(raw, session, country):
        kind = raw["system_action_type"]
        if kind not in ACTIONS:
            raise ValueError("Only the reviewed diplomacy war actions are executable.")
        actor, target = str(raw["actor_country_id"]), str(raw["target_country_id"])
        if raw["session_id"] != session or actor != str(country):
            raise PermissionError("Diplomatic action is outside this session/empire.")
        if not actor.isdecimal() or not target.isdecimal() or actor == target:
            raise ValueError("A war action requires two distinct native country IDs.")
        if any(int(v) >= 0xFFFFFFFF for v in (actor, target)):
            raise ValueError("Invalid native country reference.")
        params = dict(raw.get("parameters") or {})
        if kind == "declare_war":
            if params.get("war_goal_id") != WAR_GOAL or not raw.get("dependency_id"):
                raise ValueError("War declaration requires the dispute goal and CB dependency.")
            arguments = {"target_country_id": int(target), "war_goal_id": WAR_GOAL}
        else:
            days = params.get("duration_days", 360)
            if type(days) is not int or days != 360:
                raise ValueError("The dispute bridge grants exactly 360 game days.")
            arguments = {"target_country_id": int(target), "duration_days": days}
        action_id = str(raw["id"])
        if not action_id or not raw.get("source_mail_id"):
            raise ValueError("A stable action ID and formal source note are required.")
        return {
            "id": action_id, "session_id": session,
            "actor_country_id": actor, "target_country_id": target,
            "system_action_type": kind, "source_mail_id": str(raw["source_mail_id"]),
            "dependency_id": raw.get("dependency_id"),
            "effectiveAfter": raw.get("effectiveAfter"), "arguments": arguments,
        }

    @staticmethod
    def _action_id(raw):
        if not isinstance(raw, dict) or "id" not in raw:
            return None
        try:
            return str(raw["id"])
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _canonical_envelope(raw):
        try:
            return json.dumps(
                raw, sort_keys=True, separators=(",", ":"), allow_nan=False
            )
        except (TypeError, ValueError):
            return repr(raw)

    def _quarantine_key(self, country_id, raw):
        canonical = self._canonical_envelope(raw)
        return hashlib.sha256(
            f"{self.service.session_id}\0{country_id}\0{canonical}".encode()
        ).hexdigest()

    def _quarantine_for(self, country_id, raw):
        return self.service.store.get(
            self._quarantine_namespace(), self._quarantine_key(country_id, raw)
        )

    def _quarantine(self, country_id, raw, error):
        canonical = self._canonical_envelope(raw)
        key = self._quarantine_key(country_id, raw)
        record = {
            "schema": "iag.platform_diplomacy_quarantine.v1",
            "session_id": str(self.service.session_id),
            "country_id": str(country_id),
            "action_id": self._action_id(raw),
            "payload_sha256": hashlib.sha256(canonical.encode("utf-8")).hexdigest(),
            "reason": f"{type(error).__name__}: {error}",
            "created_at": datetime.now(UTC).isoformat(),
        }
        existing = self.service.store.get(self._quarantine_namespace(), key)
        if existing:
            return existing
        self.service.store.put(self._quarantine_namespace(), key, record)
        return record

    @staticmethod
    def _quarantine_result(raw, record):
        return {
            "action_id": DiplomacyWarCoordinator._action_id(raw),
            "status": "rejected",
            "verified": False,
            "quarantined": True,
            "error": str(record.get("reason") or "Invalid diplomatic action envelope."),
        }

    def _existing_row_for(self, intent):
        row = self.service.store.get(self._namespace(), intent["id"])
        if row is not None and row.get("intent") != intent:
            raise ValueError("Diplomatic action ID was reused with different content.")
        return row

    def _row_for(self, intent):
        namespace = self._namespace()
        row = self._existing_row_for(intent)
        if row is not None:
            return row
        row = {
            "intent": intent,
            "timeline": self.service.observations.timeline,
            "request_id": "diplomacy-" + hashlib.sha256(
                json.dumps(
                    [self.service.session_id, intent["actor_country_id"], intent["id"]],
                    separators=(",", ":"),
                ).encode()
            ).hexdigest(),
        }
        self.service.store.put(namespace, intent["id"], row)
        return row

    def _put_row(self, intent, row):
        self.service.store.put(self._namespace(), intent["id"], row)

    @staticmethod
    def _conflict_from_raw(raw):
        if not isinstance(raw, dict):
            return None
        status = str(raw.get("status") or "")
        result = raw.get("result")
        if not isinstance(result, dict):
            return None
        if (
            status != "confirmed_by_save"
            and result.get("requested_status") == "confirmed_by_save"
        ):
            return {
                "module_status": status or None,
                "module_result": result,
                "reason": str(
                    result.get("confirmation_error")
                    or "Module rejected confirmed-by-save evidence."
                ),
            }
        return None

    def _mark_ack_conflict(self, intent, *, requested, acknowledged, reason=None):
        row = self._row_for(intent)
        module_result = acknowledged.get("result") if isinstance(acknowledged, dict) else None
        record = {
            "schema": "iag.platform_diplomacy_ack_conflict.v1",
            "requested_status": (
                requested.get("status") if isinstance(requested, dict) else None
            ),
            "module_status": (
                acknowledged.get("status") if isinstance(acknowledged, dict) else None
            ),
            "module_result": module_result if isinstance(module_result, dict) else None,
            "reason": str(
                reason
                or (module_result or {}).get("confirmation_error")
                or "Module acknowledgement downgraded confirmed-by-save evidence."
            ),
            "created_at": datetime.now(UTC).isoformat(),
        }
        row["ack_conflict"] = record
        self._put_row(intent, row)
        return record

    def _record_ack_error(self, intent, error):
        row = self._row_for(intent)
        row["last_ack_error"] = {
            "message": f"{type(error).__name__}: {error}",
            "created_at": datetime.now(UTC).isoformat(),
        }
        self._put_row(intent, row)

    @staticmethod
    def _ack_conflict_result(intent, conflict):
        return {
            "action_id": intent["id"],
            "status": ACK_CONFLICT,
            "verified": False,
            "error": str(conflict.get("reason") or "Acknowledgement conflict."),
            "ack_conflict": conflict,
        }

    @staticmethod
    def _ack_downgraded(requested, acknowledged):
        if not isinstance(requested, dict):
            return False
        if requested.get("status") != "confirmed_by_save":
            return False
        return not isinstance(acknowledged, dict) or (
            acknowledged.get("status") != "confirmed_by_save"
        )

    @staticmethod
    def _cb_has_time_remaining(cb, game_date):
        """Return true only for a live CB; the 4.5.2 save uses days_left."""

        if not isinstance(cb, dict):
            return False
        if "days_left" in cb:
            try:
                return int(cb["days_left"]) > 0
            except (TypeError, ValueError):
                return False
        # Older or transitional save layouts may expose an explicit date.
        expiration = cb.get("expiration_date")
        if expiration is None:
            return False
        try:
            return game_day(expiration) > game_day(game_date)
        except (KeyError, TypeError, ValueError):
            return False

    def tick(self, country_id):
        service = self.service
        with self._lock:
            service.require_scope(service.session_id, country_id)
            if not service.empire_enabled(country_id):
                return []
            adapter = service.diplomacy()
            pending = service.async_runtime.run(adapter.pending_game_actions(country_id))
            results = []
            for raw in pending:
                quarantined = self._quarantine_for(country_id, raw)
                if quarantined:
                    results.append(self._quarantine_result(raw, quarantined))
                    continue

                try:
                    intent = self._intent(raw, service.session_id, country_id)
                except Exception as error:  # noqa: BLE001 - envelope is untrusted
                    record = self._quarantine(country_id, raw, error)
                    results.append(self._quarantine_result(raw, record))
                    continue

                try:
                    reported = self._conflict_from_raw(raw)
                    if reported:
                        conflict = self._mark_ack_conflict(
                            intent,
                            requested={"status": "confirmed_by_save"},
                            acknowledged={
                                "status": reported["module_status"],
                                "result": reported["module_result"],
                            },
                            reason=reported["reason"],
                        )
                        results.append(self._ack_conflict_result(intent, conflict))
                        continue

                    row = self._existing_row_for(intent)
                    if row and row.get("ack_conflict"):
                        results.append(
                            self._ack_conflict_result(intent, row["ack_conflict"])
                        )
                        continue

                    result = self._advance(intent)
                    if result.get("status") == ACK_CONFLICT:
                        results.append({"action_id": intent["id"], **result})
                        continue
                    try:
                        acknowledged = service.async_runtime.run(
                            adapter.record_game_action_result(
                                country_id, intent["id"], result
                            )
                        )
                    except Exception as error:  # noqa: BLE001 - isolate one action
                        self._record_ack_error(intent, error)
                        results.append({
                            "action_id": intent["id"], **result,
                            "ack_error": f"{type(error).__name__}: {error}",
                            "ack_pending": True,
                        })
                        continue

                    if self._ack_downgraded(result, acknowledged):
                        conflict = self._mark_ack_conflict(
                            intent, requested=result, acknowledged=acknowledged
                        )
                        results.append(self._ack_conflict_result(intent, conflict))
                    else:
                        results.append({"action_id": intent["id"], **result})
                except (KeyError, ValueError, PermissionError) as error:
                    record = self._quarantine(country_id, raw, error)
                    results.append(self._quarantine_result(raw, record))
                except Exception as error:  # noqa: BLE001 - isolate one action
                    results.append({
                        "action_id": intent["id"], "status": "blocked",
                        "verified": False, "error": f"{type(error).__name__}: {error}",
                    })
            return results

    def _advance(self, intent):
        service = self.service
        row = self._existing_row_for(intent)
        if row and row.get("ack_conflict"):
            return self._ack_conflict_result(intent, row["ack_conflict"])
        if service.observations.snapshot is None or not service.observations.game_date:
            return {
                "status": "blocked", "verified": False,
                "error": "No current game observation.",
            }
        row = self._row_for(intent)

        def finish(result):
            row["result"] = result
            self._put_row(intent, row)
            return result

        if row["timeline"] != service.observations.timeline:
            return finish({"status": "blocked", "verified": False,
                           "error": "Save timeline changed; this decision will not be replayed."})
        request_id = row["request_id"]
        recorded = service.store.execution(request_id)
        if recorded:
            receipt = recorded.get("result") or {
                "status": "uncertain", "accepted": False, "verified": False,
                "run_id": request_id,
            }
            if receipt.get("status") not in TERMINAL:
                request = SimpleNamespace(
                    session_id=service.session_id,
                    country_id=int(intent["actor_country_id"]), idempotency_key=request_id,
                )
                service.executor.verify(request, SimpleNamespace(run_id=request_id))
                receipt = service.store.execution(request_id).get("result") or receipt
            return finish(receipt)
        effective = intent.get("effectiveAfter")
        if effective and game_day(service.observations.game_date) < game_day(effective):
            return finish({"status": "scheduled", "verified": False})
        dependency = intent.get("dependency_id")
        if dependency:
            previous = service.store.get(self._namespace(), str(dependency))
            previous_intent = (previous or {}).get("intent", {})
            if not previous:
                return finish({"status": "waiting_for_cb", "verified": False})
            if (
                previous_intent.get("system_action_type") != "grant_diplomatic_dispute_cb"
                or any(previous_intent.get(k) != intent[k] for k in (
                    "actor_country_id", "target_country_id", "session_id",
                ))
            ):
                return finish({
                    "status": "rejected", "verified": False,
                    "error": "Dependency is not the matching CB grant.",
                })
            if previous.get("ack_conflict"):
                return finish({
                    "status": "rejected", "verified": False,
                    "error": "Dependency CB grant has a persistent acknowledgement conflict.",
                    "dependency_status": ACK_CONFLICT,
                })
            previous_result = previous.get("result") or {}
            previous_status = str(previous_result.get("status") or "")
            if previous_status in FAILED_DEPENDENCY:
                return finish({
                    "status": "rejected", "verified": False,
                    "error": "Dependency CB grant ended as " + previous_status + ".",
                    "dependency_status": previous_status,
                })
            if previous_status == ACK_CONFLICT:
                return finish({
                    "status": "rejected", "verified": False,
                    "error": "Dependency CB grant has an acknowledgement conflict.",
                    "dependency_status": previous_status,
                })
            if previous_status != "confirmed_by_save" or not previous_result.get("verified"):
                return finish({"status": "waiting_for_cb", "verified": False})
            try:
                snapshot = service.observations.snapshot
                state = war_state(
                    snapshot, int(intent["actor_country_id"]),
                    int(intent["target_country_id"]),
                )
            except (KeyError, TypeError, ValueError) as error:
                return finish({
                    "status": "blocked", "verified": False,
                    "error": f"CB revalidation failed: {type(error).__name__}: {error}",
                })
            if not any(
                self._cb_has_time_remaining(cb, service.observations.game_date)
                for cb in state.get("casus_belli") or ()
            ):
                return finish({
                    "status": "rejected", "verified": False,
                    "error": "The confirmed diplomacy CB has no remaining lifetime.",
                })
        actor = int(intent["actor_country_id"])
        allowed, reason = service.autonomous_domain_allowed(actor, intent["system_action_type"])
        if not allowed:
            return finish({"status": "blocked", "verified": False, "error": reason})
        try:
            service.gate.check("game_write", actor_country_id=actor)
            tools = service.executor.capabilities()["tools"]
            matches = [tool for tool in tools if (
                tool["action_type"] == intent["system_action_type"]
                and tool["execution_ready"]
                and actor in tool.get("allowed_actor_country_ids", [])
                and set(intent["arguments"]).issubset({p["name"] for p in tool["parameters"]})
            )]
            if len(matches) != 1:
                return finish({"status": "blocked", "verified": False,
                               "error": "Exact war/CB capability is not ready for this empire."})
            receipt = service.executor.submit({
                "session_id": service.session_id, "country_id": actor,
                "application_id": matches[0]["application_id"],
                "action_type": intent["system_action_type"],
                "arguments": intent["arguments"], "idempotency_key": request_id,
            })
        except (RuntimeError, ValueError, PermissionError, KeyError) as error:
            # Before dispatch this remains retryable with the SAME immutable ID.
            # Once the executor claims it, its durable ledger decides recovery.
            return finish({"status": "blocked", "verified": False, "error": str(error)})
        return finish(receipt)
