"""Durable, empire-authorized submission through the existing execution broker."""

from __future__ import annotations

import hashlib
import json
import threading
from collections.abc import Callable, Mapping
from typing import Any

from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import ActionRisk
from iag.stellaris.execution.broker import (
    CandidateIdentity,
    ExecutionBroker,
    ReadOnlyPlanningDenied,
    ExecutionAuthority,
    PreparedAction,
    SourceSnapshot,
    build_execution_broker,
)

from .observation import ObservationSource
from .store import PlatformStore
from .war_observation import WAR_ACTIONS, changed_postcondition, war_state


class PlatformExecutor:
    def __init__(
        self,
        store: PlatformStore,
        observations: ObservationSource,
        gate: Any,
        settings: Callable[[], dict],
        empire_config: Callable[[int], dict],
        *,
        native_capability_provider: Any = None,
        read_only_planning: bool = False,
        edition_actions: Callable[[], frozenset[str] | None] | None = None,
    ):
        self.store, self.observations, self.gate = store, observations, gate
        self.settings, self.empire_config = settings, empire_config
        self._lock = threading.RLock()
        self._read_only_planning = read_only_planning
        self._broker = (ExecutionBroker(
            backends=(), application_action_types={},
            snapshot_validator=self._validate_source, candidate_validator=self._validate_snapshot,
            read_only_planning=True,
        ) if read_only_planning else None)
        self._config_key = None
        self._native_capability_key = None
        self._native_capabilities = None
        self._trusted_native_provider = native_capability_provider
        self._edition_actions = edition_actions

    def _capability_provider(self, config: Mapping[str, Any]):
        if self._trusted_native_provider is not None:
            self._native_capability_key = str(id(self._trusted_native_provider))
            return self._trusted_native_provider
        raw = config.get("native_capabilities")
        if raw in (None, {}, ""):
            self._native_capability_key = None
            self._native_capabilities = None
            return None
        if not isinstance(raw, Mapping):
            raise ValueError(  # noqa: TRY004 - public configuration validation contract
                "native_capabilities must be a configuration object."
            )
        path = raw.get("store_path") or raw.get("path")
        context = raw.get("context")
        if not isinstance(path, str) or not path.strip():
            raise ValueError("native_capabilities.store_path is required.")
        if not isinstance(context, Mapping):
            raise ValueError(  # noqa: TRY004 - public configuration validation contract
                "native_capabilities.context is required for an exact "
                "process, world and SDK binding."
            )
        raise ValueError(
            "A ledger path is not a live capability provider. Supply the current "
            "mainline provider through the trusted application composition root."
        )

    @property
    def broker(self):
        if self._read_only_planning:
            return self._broker
        config = self.settings()
        capability_provider = self._capability_provider(config)
        native = {
            "native_runtime_enabled": True,
            "session_proxy_enabled": False,
            "native_runtime_endpoint": config.get("native_endpoint"),
            "native_runtime_socket": config.get("native_endpoint"),
            "native_runtime_pipe": config.get("native_endpoint"),
        }
        native = {k: v for k, v in native.items() if v is not None}
        key = json.dumps(
            {
                "native": native,
                "capabilities": self._native_capability_key,
            },
            sort_keys=True,
        )
        if self._broker is None or key != self._config_key:
            from iag.applications.registry import builtin_application_registry

            # Runtime manifests add newly recovered capabilities to these domain assignments.
            assignments = {
                app.application_id: frozenset(app.action_types)
                for app in builtin_application_registry().all()
            }
            self._broker = build_execution_broker(
                native,
                application_action_types=assignments,
                snapshot_validator=self._validate_source,
                candidate_validator=self._validate_snapshot,
                native_capabilities=capability_provider,
            )
            self._config_key = key
        return self._broker

    def _validate_snapshot(self, action: PreparedAction) -> None:
        self._validate_source(action.source_snapshot)
        snapshot = self.observations.snapshot
        if action.authority.actor_country_id not in snapshot.index.numeric_map(
            "country"
        ):
            raise ValueError("Action country is absent from the current game.")

    def _validate_source(self, source: SourceSnapshot) -> None:
        snapshot = self.observations.snapshot
        digest = source.native_state_sha256 if source.source_kind == "native_state" else source.save_sha256
        if snapshot is None or digest != snapshot.identity.sha256:
            raise ValueError("Action was prepared from a stale world observation.")
        if source.campaign_id != snapshot.identity.campaign_id:
            raise ValueError("Action belongs to another game session.")

    @staticmethod
    def _ledger_action(payload: dict) -> dict:
        """Read both the current wrapped ledger payload and old raw actions."""
        if (
            isinstance(payload, dict)
            and payload.get("schema") == "iag.platform_execution_ledger.v1"
            and isinstance(payload.get("action"), dict)
        ):
            return payload["action"]
        return payload

    @staticmethod
    def _ledger_observation(payload: dict) -> dict:
        if (
            isinstance(payload, dict)
            and payload.get("schema") == "iag.platform_execution_ledger.v1"
            and isinstance(payload.get("observation"), dict)
        ):
            return payload["observation"]
        return {}

    def _ledger_payload(self, action: PreparedAction) -> dict:
        snapshot = self.observations.snapshot
        payload = {
            "schema": "iag.platform_execution_ledger.v1",
            "action": action.model_dump(mode="json"),
            "observation": {
                "session_id": str(action.source_snapshot.campaign_id),
                "country_id": int(action.authority.actor_country_id),
                "revision": int(self.observations.revision),
                "timeline": int(self.observations.timeline),
                "snapshot_sha256": str(snapshot.identity.sha256),
                "game_date": self.observations.game_date,
            },
        }
        if action.action_type in WAR_ACTIONS:
            payload["observation"]["war_before"] = war_state(
                snapshot, int(action.authority.actor_country_id),
                int(action.target.model_dump()["target_country_id"]),
            )
        return payload

    def native_client(self):
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        from iag.stellaris.execution.native_runtime import NativeRuntimeClient

        return NativeRuntimeClient(
            self.settings().get("native_endpoint"),
            timeout_seconds=2,
        )

    def native_status(self):
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        client = self.native_client()
        guard = client.inspect_multiplayer_guard()
        describe = getattr(client, "describe_session", None)
        status = describe() if callable(describe) and client.available() else None
        values = status.model_dump(mode="json") if hasattr(status, "model_dump") else dict(status or {})
        values["multiplayer_guard"] = guard
        return values

    def connect(self):
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        client = self.native_client()
        if not client.available():
            raise RuntimeError(
                "Native runtime could not connect. Check the installed runtime and game build."
            )
        status = self.native_status()
        return status if status is not None else {
            "connected": True, "write_allowed": False,
            "reason": "Mainline session authority must be supplied by its existing provider",
        }

    def authority(self, country_id: int, application_id: str) -> ExecutionAuthority:
        config = self.empire_config(country_id)
        allowed = tuple(config.get("allowed_actions", []))
        if "*" in allowed:
            allowed = tuple(
                self.broker.application_action_types.get(application_id, ())
            )
        return ExecutionAuthority(
            application_id=application_id,
            actor_country_id=country_id,
            execution_authorized=bool(config.get("execution_authorized", False)),
            granted_action_types=allowed,
            allowed_risk_classes=tuple(ActionRisk),
            permission_revision=int(config.get("permission_revision", 0)),
        )

    def capabilities(self) -> dict:
        with self._lock:
            self.broker.refresh_native_capabilities()
            manifest = self.broker.capabilities().model_dump(mode="json")
            actions = self._edition_actions() if self._edition_actions is not None else None
            if actions is not None:
                manifest["tools"] = [tool for tool in manifest["tools"] if tool["action_type"] in actions]
            return manifest

    def validate_native_action(self, **arguments):
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        validator = getattr(self.broker, "validate_native_action", None)
        if not callable(validator):
            raise NotImplementedError("Use the mainline NativePlay candidate provider for native validation")
        return validator(**arguments)

    def submit(self, request: Any) -> dict:
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        if hasattr(request, "model_dump"):
            request = request.model_dump(mode="json")
        request = dict(request)
        with self._lock:
            self.broker.refresh_native_capabilities()
            snapshot = self.observations.snapshot
            if snapshot is None:
                raise ValueError("No source world observation.")
            country_id = int(request["country_id"])
            action_type = request["action_type"]
            spec = self.broker.registry.get(action_type)
            application_id = request.get("application_id", "etc")
            arguments = dict(request.get("arguments") or {})
            # Actor identity comes only from the selected empire's authorization.
            for actor_key in ("country_id", "actor_country_id", "context_822c"):
                if (
                    actor_key in arguments
                    and int(arguments.pop(actor_key)) != country_id
                ):
                    raise ValueError("A model cannot change the execution actor.")
            target = spec.validate_target(arguments)
            request_id = str(
                request.get("idempotency_key") or request.get("intent_id") or ""
            )
            if not request_id:
                raise ValueError("Persistent action identity is required.")
            if len(request_id) > 96:
                request_id = "ogas-" + hashlib.sha256(request_id.encode()).hexdigest()
            action = PreparedAction(
                request_id=request_id,
                action_intent_id=request_id,
                application_id=application_id,
                action_type=action_type,
                target=target,
                candidate=CandidateIdentity.for_target(request_id, target),
                source_snapshot=SourceSnapshot(
                    campaign_id=str(snapshot.identity.campaign_id),
                    revision=self.observations.revision,
                    save_sha256=snapshot.identity.sha256,
                    game_date=self.observations.game_date,
                ),
                authority=self.authority(country_id, application_id),
            )
            return self.submit_prepared(action)

    def submit_prepared(self, action: PreparedAction) -> dict:
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        with self._lock:
            existing = self.store.execution(action.request_id)
            if existing:
                previous = self._ledger_action(existing["payload"])
                incoming = action.model_dump(mode="json")
                for key in (
                    "application_id",
                    "action_type",
                    "action_version",
                    "target",
                    "action_intent_id",
                ):
                    if previous.get(key) != incoming.get(key):
                        raise ValueError(
                            "Request ID belongs to a different immutable action."
                        )
                if (
                    existing["session_id"] != action.source_snapshot.campaign_id
                    or existing["country_id"] != action.authority.actor_country_id
                ):
                    raise ValueError(
                        "Request ID belongs to another empire or game session."
                    )
                return existing["result"] or {
                    "accepted": False,
                    "verified": False,
                    "status": "uncertain",
                    "run_id": action.request_id,
                    "error": "Dispatch outcome is unknown; this action will not be resent.",
                }
            edition_actions = self._edition_actions() if self._edition_actions is not None else None
            if edition_actions is not None and action.action_type not in edition_actions:
                raise SessionWriteDenied("edition_action_unavailable: action is outside the selected adapter's support.")
            current_authority = self.authority(
                int(action.authority.actor_country_id), action.application_id
            )
            action = action.model_copy(update={"authority": current_authority})
            self.gate.check(
                "game_write", actor_country_id=action.authority.actor_country_id
            )
            # Pin validation and the baseline to the same immutable observation.
            # The broker rechecks the snapshot again immediately before dispatch.
            with self.observations._lock:
                self._validate_snapshot(action)
                payload = self._ledger_payload(action)
            fresh, existing = self.store.claim_execution(
                action.request_id,
                action.source_snapshot.campaign_id,
                int(action.authority.actor_country_id),
                payload,
            )
            if not fresh:
                if existing["result"]:
                    return json.loads(existing["result"])
                return {
                    "accepted": False,
                    "verified": False,
                    "status": "uncertain",
                    "run_id": action.request_id,
                    "error": "Previous dispatch has an unknown outcome; it will not be resent.",
                }
            try:
                result = self.broker.execute(action)
                raw = result.model_dump(mode="json")
                status = raw["status"]
                accepted = status in {
                    "confirmed_by_packet",
                    "confirmed_by_save",
                    "provisional_pending_save",
                }
                receipt = {
                    "accepted": accepted,
                    "verified": status in {"confirmed_by_save", "confirmed_by_packet"},
                    "status": status,
                    "run_id": action.request_id,
                    "evidence": raw.get("evidence", {}),
                }
                from iag.stellaris.execution.live_receipts import receipt_fields
                live = receipt_fields(receipt["evidence"])
                if live and accepted:
                    receipt.update(live, verified=True, status="confirmed_by_live_read")
                    status = "confirmed_by_live_read"
                elif status == "confirmed_by_save":
                    receipt["verification_tier"] = "save"
                if action.action_type in WAR_ACTIONS and accepted:
                    # Native acceptance/dispatch alone does not prove CB/war state.
                    receipt.update(verified=False, status="provisional_pending_save")
                    status = "provisional_pending_save"
                if not accepted:
                    receipt["error"] = raw.get("summary_zh") or status
                self.store.finish_execution(action.request_id, receipt, status)
                return receipt
            except Exception as error:  # noqa: BLE001 - persist ambiguous transport outcomes
                # A transport exception may happen after submission. Never issue a new ID.
                receipt = {
                    "accepted": False,
                    "verified": False,
                    "status": "uncertain",
                    "run_id": action.request_id,
                    "error": str(error),
                }
                self.store.finish_execution(action.request_id, receipt, "uncertain")
                return receipt

    def verify(self, request, receipt):
        """Poll only a recorded attempt; a missing or still pending result is not failure."""
        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        request_id = str(receipt.run_id or request.idempotency_key)
        row = self.store.execution(request_id)
        if row is None:
            return None
        if row["session_id"] != request.session_id or row["country_id"] != int(
            request.country_id
        ):
            raise PermissionError("Verification scope mismatch.")
        stored = row.get("result") or {}
        if stored.get("verified") and stored.get("status") == "confirmed_by_live_read":
            return {"verified": True, "evidence": stored.get("evidence") or {}, "error": None,
                    "phase": "verified", "raw_state": "confirmed_by_live_read", "verification_tier": "live_read"}
        if stored.get("verified") and stored.get("status") == "confirmed_by_save":
            return {
                "verified": True,
                "evidence": stored.get("evidence") or {},
                "error": None,
            }
        if stored.get("status") in {"rejected", "failed", "cancelled"}:
            return {
                "verified": False,
                "evidence": stored.get("evidence") or {},
                "error": stored.get("error") or stored.get("status"),
            }
        action = self._ledger_action(row["payload"])
        if action.get("action_type") in WAR_ACTIONS:
            reconciled = self._reconcile_later_save(row)
            if reconciled is None:
                try:
                    result = self.broker.poll_pending(request_id)
                except (RuntimeError, OSError):
                    result = None
                if result is not None and result.status in {"rejected", "failed", "cancelled"}:
                    value = {"accepted": False, "verified": False,
                             "status": result.status, "run_id": request_id,
                             "evidence": result.evidence,
                             "error": str(getattr(result, "error", None) or result.status)}
                    self.store.finish_execution(request_id, value, result.status)
                    return {"verified": False, "evidence": result.evidence, "error": value["error"]}
                # A pending or ambiguous write may already have reached the game;
                # never resend it or report success merely from a transport ack.
                return None
            value = {"accepted": True, "verified": True, "status": "confirmed_by_save",
                     "run_id": request_id, "evidence": reconciled, "verification_tier": "save"}
            self.store.finish_execution(request_id, value, "confirmed_by_save")
            return {"verified": True, "evidence": reconciled, "error": None}
        try:
            action = self._ledger_action(row["payload"])
            reader = getattr(self.broker, "native_candidate_result", None)
            result = (
                reader(
                    request_id,
                    action_type=action["action_type"],
                    country_id=int(row["country_id"]),
                    target=action["target"],
                )
                if reader is not None
                else None
            )
            if result is None:
                result = self.broker.poll_pending(request_id)
        except SessionWriteDenied:
            # Gate loss is not a domain failure. Leave the durable row pending;
            # a later read-only observation can still reconcile it.
            return None
        if result is None or result.status == "provisional_pending_save":
            reconciled = self._reconcile_later_save(row)
            if reconciled is None:
                return None
            value = {
                "accepted": True,
                "verified": True,
                "status": "confirmed_by_save",
                "run_id": request_id,
                "evidence": reconciled,
                "verification_tier": "save",
            }
            self.store.finish_execution(request_id, value, "confirmed_by_save")
            return {"verified": True, "evidence": reconciled, "error": None}
        verified = result.status in {"confirmed_by_packet", "confirmed_by_save"}
        value = {
            "accepted": verified,
            "verified": verified,
            "status": result.status,
            "run_id": request_id,
            "evidence": result.evidence,
        }
        from iag.stellaris.execution.live_receipts import receipt_fields
        live = receipt_fields(result.evidence)
        if verified and live:
            value.update(live, status="confirmed_by_live_read")
        elif result.status == "confirmed_by_save":
            value["verification_tier"] = "save"
        if not verified:
            value["error"] = str(result.error or result.status)
        self.store.finish_execution(request_id, value, value["status"])
        return {
            "verified": verified,
            "evidence": result.evidence,
            "error": value.get("error"),
            **live,
        }

    def _reconcile_later_save(self, row: dict) -> dict | None:
        with self.observations._lock:
            return self._reconcile_locked_save(row)

    def _reconcile_locked_save(self, row: dict) -> dict | None:
        """Read-only exact-postcondition recovery from a later save.

        This function never dispatches. It accepts only a later revision and a
        different save hash in the same session/country/timeline. If the action
        type is not safely observable, it returns None and leaves the row
        pending.
        """
        snapshot = self.observations.snapshot
        if snapshot is None:
            return None
        payload = row.get("payload") or {}
        action = self._ledger_action(payload)
        observation = self._ledger_observation(payload)
        timeline = observation.get("timeline")
        if not isinstance(timeline, int):
            return None
        source = action.get("source_snapshot") or {}
        original_revision = int(source.get("revision", -1))
        original_hash = str(source.get("save_sha256") or "")
        original_campaign = str(source.get("campaign_id") or "")
        country_id = int(row.get("country_id", -1))
        if int(self.observations.timeline) != timeline:
            return None
        if int(self.observations.revision) <= original_revision:
            return None
        current_hash = str(snapshot.identity.sha256 or "")
        if not current_hash or current_hash == original_hash:
            return None
        if str(snapshot.identity.campaign_id or "") != original_campaign:
            return None
        if str(row.get("session_id") or "") != original_campaign:
            return None
        if int(action.get("authority", {}).get("actor_country_id", -1)) != country_id:
            return None
        action_type = str(action.get("action_type") or "")
        target = action.get("target") or {}
        observed: dict[str, Any]
        if action_type in WAR_ACTIONS:
            from iag.harness.calendar import GameDate

            after = war_state(snapshot, country_id, int(target.get("target_country_id", -1)))
            elapsed = GameDate.parse(observation["game_date"]).days_until(self.observations.game_date)
            observed = changed_postcondition(
                observation.get("war_before"), after, action_type, elapsed_days=elapsed,
            )
            if observed is None:
                return None
        elif action_type == "move_fleet":
            fleet_id = int(target.get("fleet_id", -1))
            destination = int(target.get("destination_system_id", -1))
            profile = snapshot.fleet_profile(owner=country_id)
            fleet = next(
                (
                    item
                    for item in profile.get("fleets", [])
                    if int(item.get("fleet_id", -1)) == fleet_id
                ),
                None,
            )
            if fleet is None:
                return None
            movement = fleet.get("movement") or {}
            current_system = movement.get("current_system_id")
            next_target = movement.get("target_system_id")
            if current_system != destination:
                return None
            if next_target not in (None, destination):
                return None
            observed = {
                "fleet_id": fleet_id,
                "current_system_id": current_system,
                "target_system_id": next_target,
                "movement_state": movement.get("state"),
            }
        elif action_type in {"start_research", "stop_research"}:
            area = str(target.get("area") or "")
            technology_id = str(target.get("technology_id") or "")
            profile = snapshot.research_profile(owner=country_id)
            field = (profile.get("fields") or {}).get(area)
            if not isinstance(field, dict) or "current" not in field:
                return None
            current = field.get("current")
            current_id = (
                current.get("technology_id") if isinstance(current, dict) else None
            )
            if action_type == "start_research":
                if current_id != technology_id:
                    return None
            else:
                if current is not None or current_id is not None:
                    return None
            observed = {
                "area": area,
                "current_technology_id": current_id,
                "current": current,
            }
        else:
            return None
        return {
            "verification": "later_save_exact_postcondition",
            "action_type": action_type,
            "observed_revision": int(self.observations.revision),
            "observed_timeline": int(self.observations.timeline),
            "observed_snapshot_sha256": current_hash,
            "observed": observed,
        }
