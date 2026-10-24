"""Public persistent multi-empire Agent Harness runtime."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from iag.harness.calendar import GameDate
from iag.harness.context import (
    BaselineResult,
    ContextAssembler,
    ObservationContextEngine,
    normalize_observation,
)
from iag.harness.contracts import (
    APPLICATION_BY_ROLE,
    AgentRole,
    EmpireObservation,
    HarnessConfig,
    HarnessEvent,
    SubmissionReceipt,
    SubmissionRequest,
    TickResult,
    ToolDefinition,
    ToolProvider,
    VerificationResult,
)
from iag.harness.planner import HimaPlanningService, PlanningOutcome
from iag.harness.plans import GameDateScheduler, PlanBook
from iag.harness.research import deterministic_research_plan
from iag.harness.storage import HarnessStore
from iag.harness.tools import (
    LazyToolRegistry,
    ModelToolSession,
    MontyReadOnlySandbox,
    SandboxQueryResult,
)
from iag.infrastructure.llm.model_client import chat_completion_message

SubmitCallback = Callable[[SubmissionRequest], SubmissionReceipt | Mapping[str, Any]]
VerifyCallback = Callable[
    [SubmissionRequest, SubmissionReceipt],
    VerificationResult | Mapping[str, Any] | None,
]
DispatchAllowed = Callable[[str, str, dict[str, Any]], bool | Mapping[str, Any] | None]
ApplicationResolver = Callable[
    [str, str, str, AgentRole, dict[str, Any]],
    str | None,
]


class AgentHarness:
    """Own durable per-empire context, plans, schedules, and model routing."""

    CADENCE_KEY = "cadence.v1"
    LEADER_CONTEXT_KEY = "leader_context.v1"
    COMPRESSED_KEY = "context.compressed.v1"

    def __init__(
        self,
        db_path: str | Path,
        config: HarnessConfig | None = None,
        *,
        tool_provider: ToolProvider | None = None,
        submit_callback: SubmitCallback | None = None,
        verify_callback: VerifyCallback | None = None,
        dispatch_allowed: DispatchAllowed | None = None,
        application_resolver: ApplicationResolver | None = None,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
        recover_inflight_on_start: bool = True,
    ) -> None:
        self.store = HarnessStore(db_path)
        self.application_resolver = application_resolver
        self.plan_book = PlanBook(self.store, self._resolve_application)
        self.scheduler = GameDateScheduler(self.store)
        self.base_config = config or HarnessConfig()
        self._configs: dict[tuple[str, str], HarnessConfig] = {}
        self._planners: dict[int, HimaPlanningService] = {}
        self._state_lock = threading.RLock()
        self._empire_locks: dict[tuple[str, str], threading.RLock] = {}
        self._completion_fn = completion_fn
        self.registry = LazyToolRegistry(tool_provider)
        self.submit_callback = submit_callback
        self.verify_callback = verify_callback
        self.dispatch_allowed = dispatch_allowed
        self.contexts = ObservationContextEngine(self.store)
        self.context_assembler = ContextAssembler()
        if recover_inflight_on_start:
            self.store.recover_inflight()

    def _config(self, session_id: str, country_id: str) -> HarnessConfig:
        with self._state_lock:
            return self._configs.get((session_id, country_id), self.base_config)

    def _empire_lock(self, session_id: str, country_id: str) -> threading.RLock:
        key = (str(session_id), str(country_id))
        with self._state_lock:
            return self._empire_locks.setdefault(key, threading.RLock())

    def _resolve_application(
        self,
        session_id: str,
        country_id: str,
        action_type: str,
        role: AgentRole,
        arguments: dict[str, Any],
    ) -> str | None:
        if self.application_resolver is not None:
            resolved = self.application_resolver(
                session_id,
                country_id,
                action_type,
                role,
                arguments,
            )
            if resolved:
                return str(resolved)
        owner = self.registry.application_owner(
            session_id=session_id,
            country_id=country_id,
            name=action_type,
        )
        return owner or APPLICATION_BY_ROLE.get(role)

    def _planner(self, config: HarnessConfig) -> HimaPlanningService:
        key = id(config)
        with self._state_lock:
            planner = self._planners.get(key)
            if planner is None or planner.config is not config:
                planner = HimaPlanningService(
                    config,
                    completion_fn=self._completion_fn,
                    context_assembler=self.context_assembler,
                    tool_registry=self.registry,
                )
                self._planners[key] = planner
            return planner

    def register_empire(
        self,
        session_id: str,
        country_id: str,
        *,
        directive: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        with self._empire_lock(session_id, country_id):
            return self.store.register_empire(
                session_id,
                country_id,
                directive=directive,
                metadata=metadata or {},
            )

    def configure_empire(
        self,
        session_id: str,
        country_id: str,
        *,
        directive: str | None = None,
        metadata_patch: dict[str, Any] | None = None,
        config: HarnessConfig | None = None,
    ) -> dict[str, Any]:
        with self._empire_lock(session_id, country_id):
            if config is not None:
                with self._state_lock:
                    self._configs[(session_id, country_id)] = config
            value = self.store.configure_empire(
                session_id,
                country_id,
                directive=directive,
                metadata_patch=metadata_patch,
            )
            value["config_setup_errors"] = self._config(
                session_id,
                country_id,
            ).setup_errors()
            return value

    def _last_observation(
        self,
        session_id: str,
        country_id: str,
        *,
        game_date: str,
    ) -> EmpireObservation:
        last = self.store.get_state(
            session_id,
            country_id,
            ObservationContextEngine.LAST_KEY,
            {},
        )
        state = last.get("state", {}) if isinstance(last, dict) else {}
        return normalize_observation(
            {
                **(state if isinstance(state, dict) else {}),
                "session_id": session_id,
                "country_id": country_id,
                "game_date": game_date,
                "revision": last.get("source_revision", 0) if isinstance(last, dict) else 0,
                "snapshot_id": last.get("snapshot_id", "") if isinstance(last, dict) else "",
            },
            session_id=session_id,
            country_id=country_id,
            game_date=game_date,
        )

    def _tools(
        self,
        session_id: str,
        country_id: str,
        role: AgentRole,
        config: HarnessConfig,
        directive: str,
    ) -> list[ToolDefinition]:
        initial = self.registry.initial(role)
        del session_id, country_id, config, directive
        return initial

    def _cadence(
        self,
        session_id: str,
        country_id: str,
        current: GameDate,
        config: HarnessConfig,
    ) -> dict[str, str]:
        value = self.store.get_state(session_id, country_id, self.CADENCE_KEY, None)
        if not isinstance(value, dict):
            value = {
                "leader_next": str(current),
                "diplomacy_next": str(current),
                "economy_next": str(current),
                "military_next": str(current),
            }
            self.store.set_state(session_id, country_id, self.CADENCE_KEY, value)
        return {str(key): str(item) for key, item in value.items()}

    def _save_cadence(
        self,
        session_id: str,
        country_id: str,
        cadence: dict[str, str],
    ) -> None:
        self.store.set_state(session_id, country_id, self.CADENCE_KEY, cadence)

    def _compressed_history(self, session_id: str, country_id: str) -> str:
        value = self.store.get_state(session_id, country_id, self.COMPRESSED_KEY, "")
        return str(value or "")

    def _set_compressed_history(
        self,
        session_id: str,
        country_id: str,
        text: str,
    ) -> None:
        self.store.set_state(session_id, country_id, self.COMPRESSED_KEY, text[-12_000:])

    def _record_planning_failure(
        self,
        result: TickResult,
        outcome: PlanningOutcome,
    ) -> None:
        result.model_calls += outcome.model_calls
        result.errors.extend(outcome.errors)

    @staticmethod
    def _event_department(event: HarnessEvent | None) -> AgentRole | None:
        if event is None:
            return None
        payload_role = str(event.payload.get("role") or "").strip().lower()
        if payload_role:
            try:
                return AgentRole(payload_role)
            except ValueError:
                pass
        kind = event.kind.lower()
        if any(token in kind for token in ("war", "fleet", "military", "army")):
            return AgentRole.MILITARY
        if any(token in kind for token in ("diplom", "treaty", "meeting", "embassy")):
            return AgentRole.DIPLOMACY
        if any(token in kind for token in ("research", "technology")):
            return AgentRole.RESEARCH
        if any(token in kind for token in ("economy", "building", "planet", "market")):
            return AgentRole.ECONOMY
        return None

    def _run_leader(
        self,
        *,
        session_id: str,
        country_id: str,
        observation: EmpireObservation,
        baseline: BaselineResult,
        config: HarnessConfig,
        current: GameDate,
        cadence: dict[str, str],
        result: TickResult,
        event_payload: dict[str, Any] | None,
    ) -> bool:
        empire = self.store.empire(session_id, country_id) or {}
        planner = self._planner(config)
        tools = self._tools(
            session_id,
            country_id,
            AgentRole.SUPREME,
            config,
            empire.get("directive", ""),
        )
        outcome = planner.plan_leader(
            observation,
            baseline,
            str(empire.get("directive", "")),
            self._compressed_history(session_id, country_id),
            tools,
            event_payload=event_payload,
            metadata=dict(empire.get("metadata") or {}),
        )
        self._record_planning_failure(result, outcome)
        if outcome.leader_directive is None:
            return False
        self.store.set_state(
            session_id,
            country_id,
            self.LEADER_CONTEXT_KEY,
            {
                **outcome.leader_directive,
                "game_date": str(current),
                "event_chain_id": (event_payload or {}).get("event_chain_id"),
            },
        )
        summary = str(outcome.leader_directive.get("strategy_summary", ""))
        self._set_compressed_history(session_id, country_id, summary)
        cadence["leader_next"] = str(
            current.add_months(config.leader_review_interval_years * 12)
        )
        self._save_cadence(session_id, country_id, cadence)
        result.planned_roles.append(AgentRole.SUPREME)
        result.role_responses.append(
            {"role": AgentRole.SUPREME.value, "message": summary}
        )
        self.store.audit(
            session_id,
            country_id,
            "leader_review_completed",
            {"summary": summary, "event_chain_id": (event_payload or {}).get("event_chain_id")},
        )
        return True

    def _run_department(
        self,
        *,
        role: AgentRole,
        session_id: str,
        country_id: str,
        observation: EmpireObservation,
        baseline: BaselineResult,
        config: HarnessConfig,
        current: GameDate,
        cadence: dict[str, str],
        result: TickResult,
        user_message: str = "",
        event_payload: dict[str, Any] | None = None,
    ) -> bool:
        empire = self.store.empire(session_id, country_id) or {}
        leader = self.store.get_state(session_id, country_id, self.LEADER_CONTEXT_KEY, {})
        directive_parts = [str(empire.get("directive", ""))]
        if isinstance(leader, dict):
            requests = leader.get("department_requests", {})
            if isinstance(requests, dict) and requests.get(role.value):
                directive_parts.append(str(requests[role.value]))
        planner = self._planner(config)
        tools = self._tools(
            session_id,
            country_id,
            role,
            config,
            "\n".join(directive_parts),
        )
        corrections = self.store.corrections(session_id, country_id, pending_only=True)
        corrections = [item for item in corrections if item["role"] == role.value]
        outcome = planner.plan_department(
            role=role,
            observation=observation,
            baseline=baseline,
            directive="\n".join(item for item in directive_parts if item),
            compressed_history=self._compressed_history(session_id, country_id),
            tools=tools,
            corrections=corrections,
            user_message=user_message,
            event_payload=event_payload,
            metadata=dict(empire.get("metadata") or {}),
        )
        self._record_planning_failure(result, outcome)
        if outcome.plan is None:
            return False
        try:
            self.plan_book.persist(
                session_id,
                country_id,
                outcome.plan,
                current_date=current,
            )
        except Exception as error:  # noqa: BLE001 - invalid plan is surfaced
            result.errors.append(
                f"plan_persist_failed:{type(error).__name__}: {error}"
            )
            return False
        if corrections:
            self.store.consume_corrections(
                [str(item["correction_id"]) for item in corrections]
            )
        key = f"{role.value}_next"
        years = (
            config.diplomacy_interval_years
            if role == AgentRole.DIPLOMACY
            else config.department_review_interval_years
        )
        cadence[key] = str(current.add_months(years * 12))
        self._save_cadence(session_id, country_id, cadence)
        result.planned_roles.append(role)
        message = ""
        if outcome.department_brief is not None:
            message = str(outcome.department_brief.get("brief") or "")
        if not message and outcome.plan.strategy_summary:
            message = outcome.plan.strategy_summary
        result.role_responses.append({"role": role.value, "message": message})
        self._set_compressed_history(
            session_id,
            country_id,
            outcome.plan.strategy_summary or outcome.plan.objective,
        )
        self.store.audit(
            session_id,
            country_id,
            "department_plan_completed",
            {
                "role": role.value,
                "plan_id": outcome.plan.plan_id,
                "expert_ids": [
                    item.get("expert_id") for item in outcome.expert_proposals
                ],
            },
        )
        return True

    def _poll_verifications(
        self,
        session_id: str,
        country_id: str,
        result: TickResult,
    ) -> None:
        if self.verify_callback is None:
            return
        for item in self.store.pending_verification(session_id, country_id):
            try:
                request = SubmissionRequest.model_validate(item["request"])
                receipt = SubmissionReceipt.model_validate(item["receipt"])
                raw = self.verify_callback(request, receipt)
                if raw is None:
                    continue
                verification = (
                    raw
                    if isinstance(raw, VerificationResult)
                    else VerificationResult.model_validate(raw)
                )
                if verification.state == "pending":
                    continue
                if (
                    verification.state is None
                    and not verification.verified
                    and not verification.error
                ):
                    # Absence of proof is not proof of failure.
                    continue
                verified = verification.state == "verified" or verification.verified
                recorded = self.store.record_verification(
                    request.intent_id,
                    verified=verified,
                    evidence=verification.evidence,
                    error=verification.error,
                )
                result.verified.append(recorded)
                if not verified:
                    result.corrections.append(
                        {
                            "intent_id": request.intent_id,
                            "role": request.role.value,
                            "error": verification.error,
                        }
                    )
            except Exception as error:  # noqa: BLE001 - pending must remain pending
                result.errors.append(
                    f"verification_pending:{type(error).__name__}: {error}"
                )

    def _dispatch_due(
        self,
        session_id: str,
        country_id: str,
        current: GameDate,
        result: TickResult,
    ) -> None:
        if self.submit_callback is None:
            if self.store.next_due_task(session_id, country_id, current) is not None:
                result.errors.append("submit_callback_not_configured")
            return
        attempted: set[str] = set()
        for _ in range(32):
            due = next(
                (
                    item
                    for item in self.store.due_tasks(
                        session_id,
                        country_id,
                        current,
                    )
                    if item["schedule_key"] not in attempted
                ),
                None,
            )
            if due is None:
                return
            schedule_key = due["schedule_key"]
            attempted.add(schedule_key)
            try:
                gate = (
                    self.dispatch_allowed(session_id, country_id, due)
                    if self.dispatch_allowed is not None
                    else True
                )
            except Exception as error:  # noqa: BLE001 - gate failure is non-destructive
                result.deferred.append(
                    {
                        **self._deferred_identity(due),
                        "reason": "dispatch_gate_error",
                        "detail": f"{type(error).__name__}: {error}",
                    }
                )
                result.errors.append(
                    f"dispatch_gate_error:{type(error).__name__}: {error}"
                )
                continue
            allowed, reason = self._gate_decision(gate)
            if not allowed:
                result.deferred.append(
                    {**self._deferred_identity(due), "reason": reason}
                )
                continue
            claim = self.store.claim_task(
                session_id,
                country_id,
                schedule_key,
                current,
            )
            if claim is None:
                continue
            request_document = claim["request"]
            try:
                request = SubmissionRequest.model_validate(request_document)
                raw = self.submit_callback(request)
                receipt = (
                    raw
                    if isinstance(raw, SubmissionReceipt)
                    else SubmissionReceipt.model_validate(raw)
                )
                if not receipt.accepted and self._is_write_gate_denial(
                    receipt.error or ""
                ):
                    reason = receipt.error or "session_write_denied"
                    self.store.defer_claim(request_document, reason)
                    result.deferred.append(
                        {
                            **self._deferred_identity(claim["schedule"]),
                            "reason": "session_write_denied",
                            "detail": reason,
                        }
                    )
                    continue
                finished = self.store.finish_accepted(request_document, receipt)
                result.submitted.append(finished)
            except Exception as error:  # noqa: BLE001 - ambiguous side effect
                if self._is_write_gate_denial(error):
                    reason = f"{type(error).__name__}: {error}"
                    self.store.defer_claim(request_document, reason)
                    result.deferred.append(
                        {
                            **self._deferred_identity(claim["schedule"]),
                            "reason": "session_write_denied",
                            "detail": reason,
                        }
                    )
                    continue
                message = f"{type(error).__name__}: {error}"
                self.store.mark_uncertain(request_document, message)
                result.errors.append(f"submission_uncertain:{message}")
                result.submitted.append(
                    {
                        "intent_id": request_document["intent_id"],
                        "accepted": False,
                        "verified": False,
                        "state": "uncertain",
                        "error": message,
                    }
                )

    @staticmethod
    def _deferred_identity(task: dict[str, Any]) -> dict[str, Any]:
        return {
            "plan_id": task.get("plan_id"),
            "node_id": task.get("node_id"),
            "role": task.get("role"),
            "due_date": task.get("due_date"),
            "action_type": (task.get("action") or {}).get("action_type"),
            "state": "planned",
        }

    @staticmethod
    def _gate_decision(value: bool | Mapping[str, Any] | None) -> tuple[bool, str]:
        if isinstance(value, bool):
            return value, "allowed" if value else "dispatch_gate_denied"
        if isinstance(value, Mapping):
            for key in ("allowed", "dispatch_allowed", "ok"):
                if key in value:
                    allowed = bool(value[key])
                    return allowed, str(
                        value.get("reason") or ("allowed" if allowed else "dispatch_gate_denied")
                    )
            return False, "dispatch_gate_unknown_shape"
        if value is None:
            return False, "dispatch_gate_returned_none"
        return False, "dispatch_gate_unknown_shape"

    @staticmethod
    def _is_write_gate_denial(error: BaseException | str) -> bool:
        name = type(error).__name__ if isinstance(error, BaseException) else ""
        code = str(getattr(error, "code", "")) if isinstance(error, BaseException) else ""
        rendered = f"{name} {code} {error}".lower()
        return any(
            marker in rendered
            for marker in (
                "sessionwritedenied",
                "session_write_denied",
                "write_denied",
                "session write denied",
                "requires sp",
                "not single player",
            )
        )

    def _run_research(
        self,
        *,
        session_id: str,
        country_id: str,
        observation: EmpireObservation,
        config: HarnessConfig,
        current: GameDate,
        result: TickResult,
    ) -> None:
        plan = deterministic_research_plan(
            observation.state,
            priorities=config.research_priorities,
        )
        if plan is None:
            return
        signature = plan.tasks[0].action.target_id if plan.tasks else ""
        previous = self.store.get_state(
            session_id,
            country_id,
            "research.last_plan_signature",
            "",
        )
        if previous == signature:
            return
        try:
            self.plan_book.persist(session_id, country_id, plan, current_date=current)
        except Exception as error:  # noqa: BLE001 - research plan is surfaced
            result.errors.append(
                f"research_plan_persist_failed:{type(error).__name__}: {error}"
            )
            return
        self.store.set_state(
            session_id,
            country_id,
            "research.last_plan_signature",
            signature,
        )
        result.planned_roles.append(AgentRole.RESEARCH)
        result.role_responses.append(
            {
                "role": AgentRole.RESEARCH.value,
                "message": f"Deterministically selected {signature}.",
            }
        )

    def _tick(
        self,
        session_id: str,
        country_id: str,
        observation: EmpireObservation | dict[str, Any],
        *,
        game_date: str | None,
        event: HarnessEvent | dict[str, Any] | None,
        run_models: bool,
    ) -> TickResult:
        with self._empire_lock(session_id, country_id):
            return self._tick_locked(
                session_id,
                country_id,
                observation,
                game_date=game_date,
                event=event,
                run_models=run_models,
            )

    def _tick_locked(
        self,
        session_id: str,
        country_id: str,
        observation: EmpireObservation | dict[str, Any],
        *,
        game_date: str | None,
        event: HarnessEvent | dict[str, Any] | None,
        run_models: bool,
    ) -> TickResult:
        # A broker capability installed between turns must be discoverable now.
        self.registry.invalidate_catalog(session_id, str(country_id))
        if self.store.empire(session_id, country_id) is None:
            self.register_empire(session_id, country_id)
        normalized = normalize_observation(
            observation,
            session_id=session_id,
            country_id=country_id,
            game_date=game_date,
        )
        current = GameDate.parse(normalized.game_date)
        config = self._config(session_id, country_id)
        result = TickResult(
            session_id=session_id,
            country_id=country_id,
            game_date=str(current),
        )
        baseline = self.contexts.observe(normalized)
        if baseline.stale_context_invalidated:
            self.plan_book.cancel(
                session_id,
                country_id,
                reason=baseline.invalidation_reason or "context_invalidated",
            )
            self._set_compressed_history(session_id, country_id, "")
            result.errors.append(
                f"context_invalidated:{baseline.invalidation_reason}"
            )
        self._poll_verifications(session_id, country_id, result)

        event_model: HarnessEvent | None = None
        event_inserted = False
        if event is not None:
            event_model = (
                event if isinstance(event, HarnessEvent) else HarnessEvent.model_validate(event)
            )
            event_inserted = self.store.record_event(
                session_id,
                country_id,
                event_model.model_dump(mode="json"),
            )
            if not event_inserted:
                result.errors.append(f"duplicate_event:{event_model.event_id}")

        message_role: AgentRole | None = None
        user_message = ""
        if event_model is not None and event_model.kind == "player_message":
            raw_role = str(event_model.payload.get("role") or "").strip().lower()
            raw_role = {
                "supreme_leader": "supreme",
                "main": "supreme",
                "domestic": "economy",
            }.get(raw_role, raw_role)
            try:
                message_role = AgentRole(raw_role)
            except ValueError:
                result.errors.append(f"unknown_player_message_role:{raw_role}")
            user_message = str(event_model.payload.get("message") or "")
            if not user_message.strip():
                result.errors.append("player_message_requires_message")

        leader_due = current >= GameDate.parse(
            self._cadence(session_id, country_id, current, config)["leader_next"]
        )
        leader_event = False
        if event_model is not None and event_model.requires_leader and event_inserted:
            leader_event = self.store.claim_leader_chain(
                session_id,
                country_id,
                event_model.event_chain_id,
                event_model.event_id,
            )
        if (
            leader_event
            or message_role == AgentRole.SUPREME
            or (message_role is None and leader_due)
        ) and run_models:
            cadence = self._cadence(session_id, country_id, current, config)
            self._run_leader(
                session_id=session_id,
                country_id=country_id,
                observation=normalized,
                baseline=baseline,
                config=config,
                current=current,
                cadence=cadence,
                result=result,
                event_payload=event_model.model_dump(mode="json") if event_model else None,
            )

        cadence = self._cadence(session_id, country_id, current, config)
        event_role = self._event_department(event_model) if message_role is None else None
        if message_role in {AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.MILITARY}:
            if run_models:
                self._run_department(
                    role=message_role,
                    session_id=session_id,
                    country_id=country_id,
                    observation=normalized,
                    baseline=baseline,
                    config=config,
                    current=current,
                    cadence=cadence,
                    result=result,
                    user_message=user_message,
                    event_payload=event_model.model_dump(mode="json") if event_model else None,
                )
        elif message_role == AgentRole.RESEARCH:
            self._run_research(
                session_id=session_id,
                country_id=country_id,
                observation=normalized,
                config=config,
                current=current,
                result=result,
            )
        elif message_role == AgentRole.COORDINATOR:
            result.errors.append("coordinator_is_not_a_direct_chat_department")
        elif message_role is None and event_role is not None and run_models:
            if event_role in {AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.MILITARY}:
                self._run_department(
                    role=event_role,
                    session_id=session_id,
                    country_id=country_id,
                    observation=normalized,
                    baseline=baseline,
                    config=config,
                    current=current,
                    cadence=cadence,
                    result=result,
                    event_payload=event_model.model_dump(mode="json") if event_model else None,
                )
            elif event_role == AgentRole.RESEARCH:
                self._run_research(
                    session_id=session_id,
                    country_id=country_id,
                    observation=normalized,
                    config=config,
                    current=current,
                    result=result,
                )
        elif message_role is None and run_models:
            cadence = self._cadence(session_id, country_id, current, config)
            due_departments: list[AgentRole] = []
            if current >= GameDate.parse(cadence["diplomacy_next"]):
                due_departments.append(AgentRole.DIPLOMACY)
            for role in (AgentRole.ECONOMY, AgentRole.MILITARY):
                if current >= GameDate.parse(cadence[f"{role.value}_next"]):
                    due_departments.append(role)
            if due_departments:
                self._run_department(
                    role=due_departments[0],
                    session_id=session_id,
                    country_id=country_id,
                    observation=normalized,
                    baseline=baseline,
                    config=config,
                    current=current,
                    cadence=cadence,
                    result=result,
                    event_payload=event_model.model_dump(mode="json") if event_model else None,
                )
            pending_corrections = self.store.corrections(
                session_id,
                country_id,
                pending_only=True,
            )
            correction_roles = {
                item["role"] for item in pending_corrections
            } - {role.value for role in result.planned_roles}
            for role in (
                AgentRole.ECONOMY,
                AgentRole.MILITARY,
                AgentRole.DIPLOMACY,
            ):
                if role.value in correction_roles:
                    self._run_department(
                        role=role,
                        session_id=session_id,
                        country_id=country_id,
                        observation=normalized,
                        baseline=baseline,
                        config=config,
                        current=current,
                        cadence=cadence,
                        result=result,
                    )
                    break

        self._run_research(
            session_id=session_id,
            country_id=country_id,
            observation=normalized,
            config=config,
            current=current,
            result=result,
        )
        self._dispatch_due(session_id, country_id, current, result)
        return result

    def tick(
        self,
        session_id: str,
        country_id: str,
        observation: EmpireObservation | dict[str, Any],
        *,
        event: HarnessEvent | dict[str, Any] | None = None,
        run_models: bool = True,
    ) -> TickResult:
        return self._tick(
            session_id,
            country_id,
            observation,
            game_date=None,
            event=event,
            run_models=run_models,
        )

    def tick_game_date(
        self,
        session_id: str,
        country_id: str,
        game_date: str | GameDate,
        observation: EmpireObservation | dict[str, Any] | None = None,
        *,
        event: HarnessEvent | dict[str, Any] | None = None,
        run_models: bool = True,
    ) -> TickResult:
        with self._empire_lock(session_id, country_id):
            return self._tick_game_date_locked(
                session_id,
                country_id,
                game_date,
                observation,
                event=event,
                run_models=run_models,
            )

    def _tick_game_date_locked(
        self,
        session_id: str,
        country_id: str,
        game_date: str | GameDate,
        observation: EmpireObservation | dict[str, Any] | None,
        *,
        event: HarnessEvent | dict[str, Any] | None,
        run_models: bool,
    ) -> TickResult:
        rendered = str(GameDate.parse(game_date))
        if observation is None:
            last = self.store.get_state(
                session_id,
                country_id,
                ObservationContextEngine.LAST_KEY,
                None,
            )
            baseline = self.store.baseline(session_id, country_id)
            if isinstance(last, dict):
                value = self._last_observation(
                    session_id,
                    country_id,
                    game_date=rendered,
                )
            elif baseline is not None:
                value = normalize_observation(
                    {
                        **dict(baseline["state"]),
                        "session_id": session_id,
                        "country_id": country_id,
                        "game_date": rendered,
                        "revision": baseline["source_revision"],
                        "timeline": baseline["world_id"],
                        "snapshot_id": baseline.get("snapshot_id", ""),
                    },
                    session_id=session_id,
                    country_id=country_id,
                    game_date=rendered,
                )
            else:
                value = normalize_observation(
                    {
                        "session_id": session_id,
                        "country_id": country_id,
                        "game_date": rendered,
                        "revision": 0,
                        "timeline": "default",
                    },
                    session_id=session_id,
                    country_id=country_id,
                    game_date=rendered,
                )
        else:
            value = observation
        return self._tick(
            session_id,
            country_id,
            value,
            game_date=rendered,
            event=event,
            run_models=run_models,
        )

    def handle_event(
        self,
        session_id: str,
        country_id: str,
        event: HarnessEvent | dict[str, Any],
        observation: EmpireObservation | dict[str, Any] | None = None,
        *,
        run_models: bool = True,
    ) -> TickResult:
        with self._empire_lock(session_id, country_id):
            return self._handle_event_locked(
                session_id,
                country_id,
                event,
                observation,
                run_models=run_models,
            )

    def _handle_event_locked(
        self,
        session_id: str,
        country_id: str,
        event: HarnessEvent | dict[str, Any],
        observation: EmpireObservation | dict[str, Any] | None,
        *,
        run_models: bool,
    ) -> TickResult:
        event_model = (
            event if isinstance(event, HarnessEvent) else HarnessEvent.model_validate(event)
        )
        if observation is None:
            observation = self._last_observation(
                session_id,
                country_id,
                game_date=self._last_game_date(session_id, country_id),
            )
        return self._tick(
            session_id,
            country_id,
            observation,
            game_date=None,
            event=event_model,
            run_models=run_models,
        )

    def _last_game_date(self, session_id: str, country_id: str) -> str:
        last = self.store.get_state(
            session_id,
            country_id,
            ObservationContextEngine.LAST_KEY,
            {},
        )
        value = last.get("game_date") if isinstance(last, dict) else None
        if not value:
            raise ValueError("No prior game_date; pass an observation or call tick first")
        return str(value)

    def record_verification(
        self,
        intent_id: str,
        *,
        verified: bool,
        evidence: dict[str, Any] | None = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        return self.store.record_verification(
            intent_id,
            verified=verified,
            evidence=evidence,
            error=error,
        )

    def run_diplomacy_trigger(
        self,
        session_id: str,
        country_id: str,
        trigger: Mapping[str, Any],
    ) -> dict[str, Any]:
        with self._empire_lock(session_id, country_id):
            return self._run_diplomacy_trigger_locked(
                session_id,
                country_id,
                trigger,
            )

    def _run_diplomacy_trigger_locked(
        self,
        session_id: str,
        country_id: str,
        trigger: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Run one durable diplomacy decision through the configured model.

        Accepted trigger fields are ``system_prompt``, ``context``,
        ``output_contract``, ``message``, ``event_id``, ``event_chain_id``,
        ``observation``, ``game_date``, ``metadata``, and ``severity``. The
        response is returned for the caller's finish-trigger workflow; model
        tools are read-only and cannot mutate the game.
        """
        self.registry.invalidate_catalog(session_id, str(country_id))
        config = self._config(session_id, country_id)
        role_config = config.diplomacy
        if role_config is None or not role_config.endpoint.enabled:
            return {
                "ok": False,
                "error": "model_not_configured:diplomacy",
                "setup_errors": config.setup_errors(),
            }
        event_id = str(trigger.get("event_id") or uuid.uuid4().hex)
        chain_id = str(trigger.get("event_chain_id") or f"diplomacy:{event_id}")
        cache_key = f"diplomacy_trigger.response.{event_id}"
        cached = self.store.get_state(session_id, country_id, cache_key, None)
        if isinstance(cached, dict):
            return {**cached, "already_processed": True}

        raw_observation = trigger.get("observation")
        if raw_observation is None:
            game_date = trigger.get("game_date")
            if game_date is None:
                try:
                    game_date = self._last_game_date(session_id, country_id)
                except ValueError:
                    return {
                        "ok": False,
                        "error": "diplomacy_trigger_requires_observation_or_prior_tick",
                    }
            observation = self._last_observation(
                session_id,
                country_id,
                game_date=str(game_date),
            )
            baseline_record = self.store.baseline(session_id, country_id)
            if baseline_record is None:
                return {
                    "ok": False,
                    "error": "diplomacy_trigger_requires_persisted_baseline",
                }
            baseline = BaselineResult(
                baseline=baseline_record,
                full_snapshot_required=False,
                baseline_cutoff=baseline_record.get("game_date"),
            )
        else:
            observation = normalize_observation(
                raw_observation,
                session_id=session_id,
                country_id=country_id,
                game_date=(
                    str(trigger.get("game_date"))
                    if trigger.get("game_date")
                    else None
                ),
            )
            baseline = self.contexts.observe(observation)
            if baseline.stale_context_invalidated:
                self.plan_book.cancel(
                    session_id,
                    country_id,
                    reason=(
                        baseline.invalidation_reason
                        or "diplomacy_context_invalidated"
                    ),
                )

        event = HarnessEvent(
            event_id=event_id,
            event_chain_id=chain_id,
            kind=str(trigger.get("event_kind") or "diplomacy_trigger"),
            severity=str(trigger.get("severity") or "medium"),
            requires_leader=bool(trigger.get("requires_leader", False)),
            payload={
                "message": str(trigger.get("message") or ""),
                "metadata": dict(trigger.get("metadata") or {}),
            },
        )
        pending_actions = trigger.get("pending_actions")
        if pending_actions is None:
            pending_actions = trigger.get("actions", [])

        system_prompt = str(
            trigger.get("system_prompt") or role_config.system_prompt or ""
        )
        trigger_context = trigger.get("context")
        context_text = (
            trigger_context
            if isinstance(trigger_context, str)
            else json.dumps(trigger_context or {}, ensure_ascii=False, sort_keys=True)
        )
        output_contract = trigger.get("output_contract") or {
            "decision": "string",
            "reason": "string",
            "actions": [],
        }
        assembled = self.context_assembler.build(
            role=AgentRole.DIPLOMACY,
            system_prompt=system_prompt,
            observation=observation,
            baseline=baseline,
            directive=str(
                trigger.get("message") or "Handle this diplomacy trigger."
            ),
            compressed_history=self._compressed_history(session_id, country_id),
            tools=self.registry.initial(AgentRole.DIPLOMACY),
            metadata=dict((self.store.empire(session_id, country_id) or {}).get("metadata") or {}),
            extra_instruction=(
                "Diplomacy trigger context:\n"
                + context_text
                + "\nEvent chain: "
                + chain_id
            ),
        )
        planner = self._planner(config)
        tool_session = ModelToolSession(
            self.registry,
            session_id=session_id,
            country_id=country_id,
            role=AgentRole.DIPLOMACY,
            query_timeout_seconds=config.query_timeout_seconds,
            query_memory_bytes=config.query_memory_bytes,
            query_max_suspensions=config.query_max_suspensions,
            query_max_output_chars=config.query_max_output_chars,
        )
        messages = list(assembled.messages)
        messages.append(
            {
                "role": "user",
                "content": (
                    "Return exactly one JSON object satisfying this output contract.\n"
                    + json.dumps(output_contract, ensure_ascii=False, sort_keys=True)
                ),
            }
        )
        before = planner.invoker.calls
        try:
            response = planner.invoker.invoke(
                role_config,
                messages,
                role_name="diplomacy_trigger",
                tool_session=tool_session,
                max_rounds=10,
            )
        except Exception as error:  # noqa: BLE001 - returned to caller
            self.store.audit(
                session_id,
                country_id,
                "diplomacy_trigger_failed",
                {
                    "event_id": event_id,
                    "error": f"{type(error).__name__}: {error}",
                },
            )
            return {
                "ok": False,
                "error": f"{type(error).__name__}: {error}",
                "event_id": event_id,
                "event_chain_id": chain_id,
                "model_calls": planner.invoker.calls - before,
                "pending_actions": pending_actions,
                "retryable": True,
            }
        value = {
            "ok": True,
            "event_id": event_id,
            "event_chain_id": chain_id,
            "response": response,
            "model_calls": planner.invoker.calls - before,
            "tools_used": sorted(set(tool_session.query_tools_used)),
            "already_processed": False,
            "pending_actions": pending_actions,
            "retryable": False,
        }
        inserted = self.store.record_event_with_state(
            session_id,
            country_id,
            event.model_dump(mode="json"),
            state_key=cache_key,
            state_value=value,
        )
        if not inserted:
            return {
                "ok": False,
                "error": "diplomacy_trigger_concurrently_completed_without_cache",
                "event_id": event_id,
                "event_chain_id": chain_id,
                "pending_actions": pending_actions,
                "retryable": True,
            }
        self.store.audit(
            session_id,
            country_id,
            "diplomacy_trigger_completed",
            {
                "event_id": event_id,
                "event_chain_id": chain_id,
                "tools_used": value["tools_used"],
            },
        )
        return value

    def run_readonly_query(
        self,
        session_id: str,
        country_id: str,
        *,
        role: AgentRole | str,
        code: str,
        tools: list[str] | None = None,
        inputs: dict[str, Any] | None = None,
    ) -> SandboxQueryResult:
        resolved_role = role if isinstance(role, AgentRole) else AgentRole(role)
        config = self._config(session_id, country_id)
        sandbox = MontyReadOnlySandbox(
            self.registry,
            timeout_seconds=config.query_timeout_seconds,
            memory_bytes=config.query_memory_bytes,
            max_suspensions=config.query_max_suspensions,
            max_output_chars=config.query_max_output_chars,
        )
        return sandbox.execute(
            session_id=session_id,
            country_id=country_id,
            role=resolved_role,
            code=code,
            tool_names=tools,
            inputs=inputs,
        )

    def inspect_empire(self, session_id: str, country_id: str) -> dict[str, Any]:
        with self._empire_lock(session_id, country_id):
            return self._inspect_empire_locked(session_id, country_id)

    def _inspect_empire_locked(
        self,
        session_id: str,
        country_id: str,
    ) -> dict[str, Any]:
        empire = self.store.empire(session_id, country_id)
        config = self._config(session_id, country_id)
        return {
            "schema": "iag.harness.empire.v1",
            "empire": empire,
            "config_setup_errors": config.setup_errors(),
            "config": {
                "leader_review_interval_years": config.leader_review_interval_years,
                "diplomacy_interval_years": config.diplomacy_interval_years,
                "department_review_interval_years": config.department_review_interval_years,
                "expert_ids": [item.expert_id for item in config.experts],
                "reasoning_effort": {
                    role.value: config.role(role).reasoning_effort
                    for role in (
                        AgentRole.SUPREME,
                        AgentRole.ECONOMY,
                        AgentRole.DIPLOMACY,
                        AgentRole.MILITARY,
                        AgentRole.COORDINATOR,
                    )
                    if config.role(role) is not None
                },
            },
            "baseline": self.store.baseline(session_id, country_id),
            "leader_context": self.store.get_state(
                session_id,
                country_id,
                self.LEADER_CONTEXT_KEY,
                {},
            ),
            "compressed_history": self._compressed_history(session_id, country_id),
            "plans": self.store.current_plans(session_id, country_id),
            "schedule": self.store.schedule(session_id, country_id),
            "intents": self.store.intents(session_id, country_id),
            "corrections": self.store.corrections(session_id, country_id),
            "cadence": self.store.get_state(session_id, country_id, self.CADENCE_KEY, {}),
            "recent_audit": self.store.recent_audit(session_id, country_id),
        }
