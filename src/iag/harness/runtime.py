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
from iag.harness.context_policy import leader_department_reports
from iag.harness.contracts import (
    APPLICATION_BY_ROLE,
    AgentRole,
    EmpireObservation,
    HarnessConfig,
    HarnessEvent,
    PlanNodeState,
    SubmissionReceipt,
    SubmissionRequest,
    TickResult,
    ToolDefinition,
    ToolProvider,
    VerificationResult,
)
from iag.harness.planner import HimaPlanningService, PlanningOutcome
from iag.harness.plans import GameDateScheduler, PlanBook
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
    ROLE_HISTORY_KEY = "context.role_summaries.v2"

    def __init__(
        self,
        db_path: str | Path,
        config: HarnessConfig | None = None,
        *,
        tool_provider: ToolProvider | None = None,
        submit_callback: SubmitCallback | None = None,
        reconcile_callback=None,
        verify_callback: VerifyCallback | None = None,
        dispatch_allowed: DispatchAllowed | None = None,
        application_resolver: ApplicationResolver | None = None,
        action_preparer=None,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
        recover_inflight_on_start: bool = True,
        scientific_executor=None,
        autonomy_allowed=None,
        read_only_planning: bool = False,
        rules_provider=None,
        department_delegate=None,
    ) -> None:
        self.store = HarnessStore(db_path)
        self.application_resolver = application_resolver
        self.read_only_planning = read_only_planning
        self.plan_book = PlanBook(self.store, self._resolve_application, action_preparer,
                                  read_only_planning=read_only_planning)
        self.scheduler = GameDateScheduler(self.store)
        self.base_config = config or HarnessConfig()
        self._configs: dict[tuple[str, str], HarnessConfig] = {}
        self._planners: dict[int, HimaPlanningService] = {}
        self._state_lock = threading.RLock()
        self._empire_locks: dict[tuple[str, str], threading.RLock] = {}
        self._completion_fn = completion_fn
        self._scientific_executor = scientific_executor
        self._rules_provider = rules_provider
        self._department_delegate = department_delegate
        self.registry = LazyToolRegistry(tool_provider)
        self.submit_callback = submit_callback
        self.reconcile_callback = reconcile_callback
        self.verify_callback = verify_callback
        self.dispatch_allowed = dispatch_allowed
        self.autonomy_allowed = autonomy_allowed
        self._autonomy_revoked = threading.Event()
        self._autonomy_reason = ""
        self.contexts = ObservationContextEngine(self.store)
        self.context_assembler = ContextAssembler()
        if recover_inflight_on_start and not self.read_only_planning:
            self.store.recover_inflight()

    def revoke_autonomy(self, session_id, reason):
        with self._state_lock:
            self._autonomy_reason = str(reason)
            self._autonomy_revoked.set()
            self.store.revoke_session_autonomy(session_id, reason=str(reason))

    @property
    def autonomy_revocation_reason(self) -> str | None:
        """Presentation only. The harness latch outlives the bound game process."""
        return self._autonomy_reason if self._autonomy_revoked.is_set() else None

    def _check_autonomy(self):
        if self._autonomy_revoked.is_set():
            raise RuntimeError("multiplayer_autonomy_revoked: " + self._autonomy_reason)
        if self.autonomy_allowed is not None and not self.autonomy_allowed():
            raise RuntimeError("multiplayer_autonomy_unavailable")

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
                    plan_preparer=self.plan_book.prepare,
                    evidence_store=self.store,
                    scientific_executor=self._scientific_executor,
                    read_only_planning=self.read_only_planning,
                    rules_provider=self._rules_provider,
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

    def _save_review_date(self, session_id, country_id, cadence, key, *, parallel=False):
        with self._state_lock:
            if parallel:
                current = self.store.get_state(session_id, country_id, self.CADENCE_KEY, {})
                cadence = {**current, key: cadence[key]}
            self._save_cadence(session_id, country_id, cadence)

    @staticmethod
    def _due_department_reviews(cadence, current):
        return [role for role in (AgentRole.DIPLOMACY, AgentRole.ECONOMY, AgentRole.MILITARY)
                if current >= GameDate.parse(cadence[f"{role.value}_next"])]

    def due_department_reviews(self, session_id, country_id, current, roles, *, delegates=()):
        current = GameDate.parse(current)
        config = self._config(session_id, country_id)
        cadence = self._cadence(session_id, country_id, current, config)
        return frozenset(role for role in self._due_department_reviews(cadence, current)
                         if role in roles and (config.role(role) is not None or role in delegates))

    def skip_department_reviews(self, session_id, country_id, current, roles):
        current = GameDate.parse(current)
        config = self._config(session_id, country_id)
        cadence = self._cadence(session_id, country_id, current, config)
        for role in self._due_department_reviews(cadence, current):
            if role in roles:
                cadence[f"{role.value}_next"] = str(current.add_months(config.review_months(role)))
        self._save_cadence(session_id, country_id, cadence)

    def _compressed_history(
        self, session_id: str, country_id: str, role: AgentRole | None = None,
    ) -> str:
        summaries = self.store.get_state(session_id, country_id, self.ROLE_HISTORY_KEY, {})
        selected = {
            author: value for author, value in summaries.items()
            if role in (None, AgentRole.SUPREME) or author == role.value
        }
        return json.dumps({
            "schema": "iag.harness.role_history.v2",
            "semantics": "Prior model opinions, not current observations or operator directives. "
                         "Old references are not executable offers; rediscover current parameters.",
            "summaries_by_role": selected,
            "unscoped_legacy_retained_not_used_as_guidance": bool(
                self.store.get_state(session_id, country_id, self.COMPRESSED_KEY, "")
            ),
        }, sort_keys=True)

    def _set_compressed_history(
        self,
        session_id: str,
        country_id: str,
        text: str,
        *,
        role: AgentRole | None = None,
        observation: EmpireObservation | None = None,
    ) -> None:
        if role is None:
            if text:
                raise ValueError("A model summary requires author and observation provenance")
            self.store.audit(session_id, country_id, "role_history_invalidated", {
                "previous": self.store.get_state(session_id, country_id, self.ROLE_HISTORY_KEY, {}),
            })
            self.store.set_state(session_id, country_id, self.ROLE_HISTORY_KEY, {})
            return
        if observation is None:
            raise ValueError("A model summary requires observation provenance")
        record = {
            "author_role": role.value, "game_date": observation.game_date,
            "world_id": observation.world_id, "session_epoch": observation.session_epoch,
            "snapshot_id": observation.snapshot_id, "source_revision": observation.source_revision,
            "evidence_kind": "model_opinion", "text": text[-3000:],
            "summary_truncated": len(text) > 3000,
        }
        with self._state_lock:
            summaries = dict(self.store.get_state(session_id, country_id, self.ROLE_HISTORY_KEY, {}))
            self.store.audit(session_id, country_id, "role_summary_recorded", {
                "previous": summaries.get(role.value), "summary": record, "original_text": text,
            })
            summaries[role.value] = record
            self.store.set_state(session_id, country_id, self.ROLE_HISTORY_KEY, summaries)

    def _record_planning_failure(
        self,
        result: TickResult,
        outcome: PlanningOutcome,
    ) -> None:
        result.model_calls += outcome.model_calls
        result.context_pruning.extend(outcome.context_pruning)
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
            return AgentRole.ECONOMY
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
        consultation_cycle: str | None = None,
        parallel=False,
    ) -> bool:
        empire = self.store.empire(session_id, country_id) or {}
        prior = self.store.get_state(session_id, country_id, self.LEADER_CONTEXT_KEY, {})
        directions = prior.get("operator_directions", [])
        planner = self._planner(config)
        tools = self._tools(
            session_id,
            country_id,
            AgentRole.SUPREME,
            config,
            empire.get("directive", ""),
        )
        previous_plans = self.store.current_plans(session_id, country_id)
        reports = leader_department_reports(
            previous_plans, self.store.intents(session_id, country_id) if previous_plans else (),
        )
        self._check_autonomy()
        outcome = planner.plan_leader(
            observation,
            baseline,
            str(empire.get("directive", "")),
            self._compressed_history(session_id, country_id, AgentRole.SUPREME),
            tools,
            event_payload=event_payload,
            department_reports=reports,
            metadata={**(empire.get("metadata") or {}), "operator_directions": directions,
                      "previous_strategy": prior.get("strategy_summary", "")},
        )
        self._check_autonomy()
        self._record_planning_failure(result, outcome)
        if outcome.player_text_audit.get("mode") == "free_text":
            if outcome.operator_direction:
                item = {**outcome.operator_direction, "source": "player_chat",
                        "event_id": event_payload["event_id"], "game_date": str(current)}
                directions = [*directions, item]
                self.store.set_state(session_id, country_id, self.LEADER_CONTEXT_KEY,
                                     {**prior, "operator_directions": directions})
            message = outcome.player_message
            self._set_compressed_history(session_id, country_id,
                f"Player: {event_payload['payload']['message']}\nLeader: {message}",
                role=AgentRole.SUPREME, observation=observation)
            result.planned_roles.append(AgentRole.SUPREME)
            result.role_responses.append({"role": AgentRole.SUPREME.value, "message": message,
                                          "ungrounded_claims": [], "player_text_audit": outcome.player_text_audit})
            self.store.audit(session_id, country_id, "leader_chat_completed", {
                "event_id": event_payload["event_id"], "operator_direction": outcome.operator_direction,
                "player_text_audit": outcome.player_text_audit,
            })
            return True
        if outcome.leader_directive is None:
            return False
        consultation = outcome.leader_directive.pop("expert_consultation", None)
        if consultation_cycle and event_payload and consultation is not None:
            from iag.harness.contracts import ExpertConsultationRequest
            from iag.harness.planner import consultation_scope

            request = ExpertConsultationRequest.model_validate(consultation)
            if all(getattr(request, k) == event_payload.get(k) for k in ("event_id", "event_chain_id")):
                grant = {**request.model_dump(), "cycle": consultation_cycle,
                         "scope": consultation_scope(observation), "author": "supreme", "status": "authorized"}
                self.store.set_state(session_id, country_id, "expert_consultation.v1", grant)
                self.store.audit(session_id, country_id, "expert_consultation_authorized", grant)
        self.store.set_state(
            session_id,
            country_id,
            self.LEADER_CONTEXT_KEY,
            {
                **outcome.leader_directive,
                "game_date": str(current),
                "event_chain_id": (event_payload or {}).get("event_chain_id"),
                **({"operator_directions": directions} if directions else {}),
                **({"player_text_audit": outcome.player_text_audit} if outcome.player_text_audit else {}),
            },
        )
        summary = str(outcome.leader_directive.get("strategy_summary", ""))
        self._set_compressed_history(session_id, country_id, summary,
                                     role=AgentRole.SUPREME, observation=observation)
        cadence["leader_next"] = str(
            current.add_months(config.review_months(AgentRole.SUPREME))
        )
        self._save_review_date(session_id, country_id, cadence, "leader_next", parallel=parallel)
        result.planned_roles.append(AgentRole.SUPREME)
        rejected = outcome.leader_directive.get("ungrounded_claims", [])
        message = outcome.player_message or summary
        if rejected and not outcome.player_text_audit:
            message += "\n\n未落地 · " + " | ".join(error for claim in rejected for error in claim["errors"])
        result.role_responses.append(
            {"role": AgentRole.SUPREME.value, "message": message, "ungrounded_claims": rejected,
             **({"player_text_audit": outcome.player_text_audit} if outcome.player_text_audit else {})}
        )
        self.store.audit(
            session_id,
            country_id,
            "leader_review_completed",
            {"summary": summary, "event_chain_id": (event_payload or {}).get("event_chain_id"),
             **({"player_text_audit": outcome.player_text_audit} if outcome.player_text_audit else {})},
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
        user_message: str | None = None,
        planning_instruction: str | None = None,
        event_payload: dict[str, Any] | None = None,
        consultation_cycle: str | None = None,
        persist_plan=None,
        on_task_ready=None,
        advance_periodic_review=True,
    ) -> bool:
        empire = self.store.empire(session_id, country_id) or {}
        leader = self.store.get_state(session_id, country_id, self.LEADER_CONTEXT_KEY, {})
        directive = str(empire.get("directive", ""))
        instructions = [item["text"] for item in leader.get("operator_directions", [])
                        if role.value in item["departments"]]
        if instructions:
            directive += "\nStanding player instructions, verbatim from Supreme Leader chat:\n" + "\n".join(instructions)
        model_guidance = ({**{k: v for k, v in leader.items() if k not in {"operator_directions", "player_text_audit"}},
                           "author_role": AgentRole.SUPREME.value,
                           "evidence_kind": "model_recommendation"}
                          if isinstance(leader, dict) and not leader.get("ungrounded_claims") else {})
        planner = self._planner(config)
        tools = self._tools(
            session_id,
            country_id,
            role,
            config,
            directive,
        )
        corrections = self.store.corrections(session_id, country_id, pending_only=True)
        corrections = [item for item in corrections if item["role"] == role.value]
        self._check_autonomy()
        external = self._department_delegate(
            role=role, observation=observation, config=config, directive=directive,
            guidance=model_guidance, user_message=user_message if user_message is not None else "",
            event_payload=event_payload, harness=self,
        ) if self._department_delegate else None
        outcome = external.outcome if external else planner.plan_department(
            role=role,
            observation=observation,
            baseline=baseline,
            directive=directive,
            model_guidance=model_guidance,
            compressed_history=self._compressed_history(session_id, country_id, role),
            tools=tools,
            corrections=corrections,
            movement_feedback=self.store.movement_feedback(session_id, country_id)
                if role == AgentRole.MILITARY else None,
            system_instruction=planning_instruction,
            user_message=user_message,
            event_payload=event_payload,
            metadata=dict(empire.get("metadata") or {}),
            consultation_cycle=consultation_cycle,
            **({"on_task_ready": on_task_ready} if on_task_ready is not None else {}),
        )
        try:
            self._check_autonomy()
        except RuntimeError:
            if external and external.fail:
                external.fail()
            raise
        self._record_planning_failure(result, outcome)
        result.tool_timings.extend(outcome.tool_timings)
        result.department_observations.extend(outcome.department_observations)
        if outcome.no_action_reason in {"department_model_request_budget_exhausted",
                                        "department_model_token_budget_exhausted"}:
            result.department_review_limits[role] = outcome.no_action_reason
        result.query_results.extend({"role": role.value, "action_type": row["action_type"],
                                     "plan_id": outcome.plan.plan_id if outcome.plan else None,
                                     "status": row.get("status"), "reason": row.get("reason"),
                                     **({"cost_assessment": row["cost_assessment"]} if "cost_assessment" in row else {}),
                                     "instances": [
                                         {**{k: offer[k] for k in (
                                             "parameters", "parameter_sources", "building", "colony", "zone",
                                             "construction_cost", "target_colony_queue") if k in offer},
                                          **({"construction_cost": offer["cost_assessment"]["definition_cost"],
                                              "cost_assessment": offer["cost_assessment"]}
                                             if "cost_assessment" in offer else {})}
                                         for offer in row.get("instances", [])[:8]]}
                                    for row in outcome.query_evidence)
        if outcome.plan is None and outcome.no_action_reason is None:
            return False
        try:
            if outcome.plan is not None:
                with self._state_lock:
                    self._check_autonomy()

                    def persist():
                        (persist_plan or self.plan_book.persist)(
                            session_id, country_id, outcome.plan, current_date=current,
                        )

                    if external:
                        external.persist(persist)
                    else:
                        persist()
        except Exception as error:  # noqa: BLE001 - invalid plan is surfaced
            if external and external.fail:
                external.fail()
            result.errors.append(
                f"plan_persist_failed:{type(error).__name__}: {error}"
            )
            return False
        conversational_reply = outcome.reply_kind in {"query", "status", "clarification"}
        if corrections and not conversational_reply:
            self.store.consume_corrections(
                [str(item["correction_id"]) for item in corrections]
            )
        if advance_periodic_review and not conversational_reply:
            key = f"{role.value}_next"
            cadence[key] = str(current.add_months(config.review_months(role)))
            self._save_review_date(session_id, country_id, cadence, key, parallel=persist_plan is not None)
        if not conversational_reply:
            result.planned_roles.append(role)
        message = outcome.player_message
        if message is None and outcome.department_brief is not None:
            message = str(outcome.department_brief.get("brief") or "")
        summary = (outcome.no_action_reason if outcome.plan is None else
                   outcome.plan.strategy_summary or outcome.plan.objective)
        if not message:
            message = summary
        ungrounded = [
            {"node_id": task.node_id, "title": task.title, "errors": task.grounding_errors}
            for task in (outcome.plan.tasks if outcome.plan else [])
            if task.state == PlanNodeState.UNGROUNDED
        ]
        if ungrounded and not outcome.player_text_audit:
            message += "\n\n" + "\n".join(
                f"未落地 · {item['title']} — {' | '.join(item['errors'])}" for item in ungrounded
            )
        result.role_responses.append({"role": role.value, "message": message, "ungrounded_tasks": ungrounded,
                                      **({"reply_kind": outcome.reply_kind} if outcome.reply_kind else {}),
                                      **({"intent_audit": outcome.intent_audit} if outcome.intent_audit else {}),
                                      **({"player_text_audit": outcome.player_text_audit} if outcome.player_text_audit else {})})
        self._set_compressed_history(
            session_id,
            country_id,
            summary,
            role=role,
            observation=observation,
        )
        self.store.audit(
            session_id,
            country_id,
            "department_reply_completed" if conversational_reply else "department_plan_completed",
            {
                "role": role.value,
                "plan_id": outcome.plan.plan_id if outcome.plan else None,
                **({"reply_kind": outcome.reply_kind} if outcome.reply_kind else {}),
                "no_action_reason": outcome.no_action_reason,
                **({"intent_audit": outcome.intent_audit} if outcome.intent_audit else {}),
                **({"player_text_audit": outcome.player_text_audit} if outcome.player_text_audit else {}),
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
        if self.reconcile_callback is not None:
            for raw in self.store.uncertain_submissions(session_id, country_id):
                try:
                    request = SubmissionRequest.model_validate(raw)
                    recovered = self.reconcile_callback(request)
                    if recovered is None:
                        continue
                    receipt = SubmissionReceipt.model_validate(recovered)
                    result.submitted.append(self.store.finish_accepted(raw, receipt))
                    obsolete = [row["correction_id"] for row in self.store.corrections(
                        session_id, country_id, pending_only=True)
                        if row["plan_id"] == request.plan_id and row["node_id"] == request.node_id
                        and row["observed"] == "submission_outcome_unknown"]
                    self.store.consume_corrections(obsolete)
                    self.store.audit(session_id, country_id, "submission_reconciled_read_only",
                                     {"intent_id": request.intent_id, "receipt": receipt.model_dump(mode="json")})
                except Exception as error:  # noqa: BLE001 - unknown intent must remain pending
                    result.errors.append(f"reconciliation_pending:{type(error).__name__}: {error}")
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
                if verification.state == "consumed":
                    # Consumption closes the request without an effect claim:
                    # terminal, never verified/failed, never corrective.
                    consumed = self.store.record_consumption(
                        request.intent_id,
                        evidence=verification.evidence,
                    )
                    result.consumed.append(consumed)
                    continue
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
        *,
        include=None,
        refill_plan_id=None,
    ) -> None:
        self._check_autonomy()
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
                        refill_plan_id=refill_plan_id,
                    )
                    if item["schedule_key"] not in attempted and (include is None or include(item))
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
                refill_plan_id=refill_plan_id,
            )
            if claim is None:
                continue
            request_document = claim["request"]
            try:
                request = SubmissionRequest.model_validate(request_document)
                self._check_autonomy()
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


    def _tick(
        self,
        session_id: str,
        country_id: str,
        observation: EmpireObservation | dict[str, Any],
        *,
        game_date: str | None,
        event: HarnessEvent | dict[str, Any] | None,
        run_models: bool,
        scheduled_roles: frozenset[AgentRole] | None = None,
        all_scheduled_departments: bool = False,
    ) -> TickResult:
        with self._empire_lock(session_id, country_id):
            return self._tick_locked(
                session_id,
                country_id,
                observation,
                game_date=game_date,
                event=event,
                run_models=run_models,
                scheduled_roles=scheduled_roles,
                all_scheduled_departments=all_scheduled_departments,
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
        review_cadence: bool = True,
        scheduled_roles: frozenset[AgentRole] | None = None,
        all_scheduled_departments: bool = False,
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
        baseline = self.contexts.observe(
            normalized,
            rebase_max_delta_chars=config.context_rebase_max_delta_chars,
        )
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
        if not self.read_only_planning:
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

        if event_inserted and event_model is not None and event_model.kind == "runtime_rebound":
            # Prior no-action reviews describe the old runtime's tool surface.
            # Reconsider once through normal scheduling, without replaying intents.
            cadence = self._cadence(session_id, country_id, current, config)
            previous = dict(cadence)
            for role in (AgentRole.ECONOMY, AgentRole.MILITARY, AgentRole.DIPLOMACY):
                cadence[f"{role.value}_next"] = str(current)
            self._save_cadence(session_id, country_id, cadence)
            self.store.audit(
                session_id, country_id, "runtime_rebound_planning_invalidated",
                {"event_id": event_model.event_id, "previous": previous,
                 "current": dict(cadence), "intents_replayed": False},
            )

        message_role: AgentRole | None = None
        user_message = None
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
            if message_role is None or not user_message.strip():
                self.store.audit(
                    session_id, country_id, "player_message_rejected",
                    {"event_id": event_model.event_id, "role": raw_role,
                     "errors": list(result.errors)},
                )
                return result

        consultation_cycle = uuid.uuid4().hex
        self.store.set_state(session_id, country_id, "expert_consultation.v1",
                             {"cycle": consultation_cycle, "status": "empty"})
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
            or (review_cadence and message_role is None and leader_due
                and (scheduled_roles is None or AgentRole.SUPREME in scheduled_roles)
                and not (event_model and event_model.requires_leader))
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
                consultation_cycle=consultation_cycle if leader_event else None,
            )

        cadence = self._cadence(session_id, country_id, current, config)
        event_role = self._event_department(event_model) if message_role is None else None
        grant = self.store.get_state(session_id, country_id, "expert_consultation.v1", {})
        if leader_event and grant.get("status") == "authorized" and grant.get("count", 0) > 0:
            event_role = AgentRole(grant["department"])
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
                    consultation_cycle=consultation_cycle,
                    event_payload=event_model.model_dump(mode="json") if event_model else None,
                )
        elif message_role is None and event_role is not None and run_models:
            if event_role in {AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.MILITARY}:
                self._run_department(
                    role=event_role,
                    consultation_cycle=consultation_cycle,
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
        elif message_role is None and run_models:
            cadence = self._cadence(session_id, country_id, current, config)
            due_departments = self._due_department_reviews(cadence, current)
            if scheduled_roles is not None:
                due_departments = [role for role in due_departments if role in scheduled_roles]
            limit = len(due_departments) if all_scheduled_departments else config.max_department_reviews_per_tick
            for role in due_departments[:limit]:
                if result.errors:
                    break
                self._run_department(
                    role=role,
                    consultation_cycle=consultation_cycle,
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
                if role.value in correction_roles and (scheduled_roles is None or role in scheduled_roles):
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

        if not self.read_only_planning:
            self._dispatch_due(session_id, country_id, current, result)
        grant = self.store.get_state(session_id, country_id, "expert_consultation.v1", {})
        if grant.get("status") == "authorized":
            grant["status"] = "expired"
            self.store.set_state(session_id, country_id, "expert_consultation.v1", grant)
        return result

    def next_wakeup_days(self, session_id: str, country_id: str,
                         current_date: GameDate | str, maximum_days: int) -> int:
        """Bound Headless pacing by existing reviews, plans and reconciliation."""
        if not 1 <= maximum_days <= 360:
            raise ValueError("Headless pacing must be between 1 and 360 game days")
        current = GameDate.parse(current_date)
        with self._empire_lock(session_id, country_id):
            if (self.store.uncertain_submissions(session_id, country_id)
                    or self.store.pending_verification(session_id, country_id)
                    or self.store.corrections(session_id, country_id, pending_only=True)):
                return 1
            cadence = self._cadence(session_id, country_id, current, self._config(session_id, country_id))
            dates = [GameDate.parse(value) for value in cadence.values()]
            for task in self.scheduler.tasks(session_id, country_id):
                if task["state"] == PlanNodeState.PLANNED.value:
                    dates.append(GameDate.parse(task["due_date"]))
                elif task["state"] in {PlanNodeState.CLAIMED.value, PlanNodeState.ACCEPTED.value,
                                       PlanNodeState.UNCERTAIN.value, PlanNodeState.CORRECTION_REQUIRED.value}:
                    return 1
            return min([maximum_days] + [max(1, current.days_until(date)) for date in dates])

    def tick(
        self,
        session_id: str,
        country_id: str,
        observation: EmpireObservation | dict[str, Any],
        *,
        event: HarnessEvent | dict[str, Any] | None = None,
        run_models: bool = True,
        scheduled_roles: frozenset[AgentRole] | None = None,
        all_scheduled_departments: bool = False,
    ) -> TickResult:
        return self._tick(
            session_id,
            country_id,
            observation,
            game_date=None,
            event=event,
            run_models=run_models,
            scheduled_roles=scheduled_roles,
            all_scheduled_departments=all_scheduled_departments,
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
        self, session_id: str, country_id: str, trigger: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Consume a political trigger through the normal department plan/executor."""
        event_id = str(trigger.get("event_id") or uuid.uuid4().hex)
        chain_id = str(trigger.get("event_chain_id") or f"diplomacy:{event_id}")
        key = f"diplomacy_trigger.response.{event_id}"
        cached = self.store.get_state(session_id, country_id, key, None)
        if isinstance(cached, dict):
            return {**cached, "already_processed": True}
        config = self._config(session_id, country_id)
        if config.diplomacy is None or not config.diplomacy.endpoint.enabled:
            return {"ok": False, "error": "model_not_configured:diplomacy", "retryable": True}
        observation = trigger.get("observation")
        if observation is None:
            if self.store.baseline(session_id, country_id) is None:
                return {"ok": False, "error": "diplomacy_trigger_requires_persisted_baseline", "retryable": True}
            observation = self._last_observation(session_id, country_id,
                game_date=str(trigger.get("game_date") or self._last_game_date(session_id, country_id)))
        # Persist before planning/dispatch. Interrupted execution requires receipt
        # reconciliation, never re-running an unknown political operation.
        self.store.set_state(session_id, country_id, key,
                             {"ok": False, "error": "diplomacy_trigger_interrupted_requires_reconciliation",
                              "event_id": event_id, "retryable": False})
        political_trigger = dict(trigger.get("context") or {})
        self.store.set_state(session_id, country_id, f"diplomacy_trigger.context.{event_id}", political_trigger)
        if trigger.get("event_kind") == "annual_review":
            political_trigger = {key: political_trigger[key] for key in ("year_window", "through_seq") if key in political_trigger}
            political_trigger["state_source"] = "Current pinned political workspace and runtime variables"
        if isinstance(political_trigger.get("mail"), dict):
            note = political_trigger.pop("mail")
            political_trigger["mail_id"] = note["id"]
            political_trigger["mail_source"] = "$DIPLOMATIC_MAIL; query full terms by id before deciding"
        if isinstance(political_trigger.get("meeting"), dict):
            meeting = political_trigger.pop("meeting")
            political_trigger["meeting_session_id"] = meeting["meeting_session_id"]
            political_trigger["meeting_source"] = "$DIPLOMATIC_MEETINGS; query the current invitation and participants"
        if "messages" in political_trigger:
            political_trigger["message_count"] = len(political_trigger.pop("messages"))
            political_trigger["messages_source"] = "$DIPLOMATIC_MESSAGES; query the indicated room and through_seq"
        dialogue_only = trigger.get("dialogue_only") is True
        if dialogue_only:
            political_trigger["authority"] = (
                "You may correspond and participate in Galaxy Meeting as your own empire. "
                "No game writes or formal in-game effects are permitted."
            )
            if political_trigger.get("mail_id"):
                political_trigger["reply_reference"] = "When replying to this note, set reply_to to mail_id."
        event = HarnessEvent(
            event_id=event_id, event_chain_id=chain_id,
            kind=str(trigger.get("event_kind") or "diplomacy_trigger"),
            severity=str(trigger.get("severity") or "medium"),
            requires_leader=not dialogue_only and bool(trigger.get("requires_leader", False)),
            payload={"role": "diplomacy", "message": str(trigger.get("message") or ""),
                     "political_trigger": political_trigger},
        )
        result = self._tick_locked(session_id, country_id, observation, game_date=None,
                                   event=event, run_models=True, review_cadence=False,
                                   scheduled_roles=frozenset({AgentRole.DIPLOMACY}) if dialogue_only else None)
        value = {"ok": not result.errors, "event_id": event_id, "event_chain_id": chain_id,
                 "planning": result.model_dump(mode="json"), "model_calls": result.model_calls,
                 "retryable": False, "already_processed": False}
        if result.errors:
            value["error"] = "; ".join(result.errors)
        self.store.set_state(session_id, country_id, key, value)
        self.store.audit(session_id, country_id, "diplomacy_trigger_planned", value)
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

    def inspect_empire(self, session_id: str, country_id: str, *, wait=True) -> dict[str, Any]:
        lock = self._empire_lock(session_id, country_id)
        acquired = lock.acquire(blocking=wait)
        try:
            # A developer observer must remain responsive during long model calls.
            # Every section comes from one committed, read-only WAL snapshot.
            with self.store.read_snapshot():
                result = self._inspect_empire_locked(session_id, country_id)
            if not wait:
                result["runtime_busy"] = not acquired
            return result
        finally:
            if acquired:
                lock.release()

    def _inspect_empire_locked(
        self,
        session_id: str,
        country_id: str,
    ) -> dict[str, Any]:
        empire = self.store.empire(session_id, country_id)
        config = self._config(session_id, country_id)
        return {
            "schema": "iag.harness.empire.v1",
            "read_only_planning": self.read_only_planning,
            "empire": empire,
            "config_setup_errors": config.setup_errors(),
            "config": {
                "leader_review_interval_years": config.leader_review_interval_years,
                "diplomacy_interval_years": config.diplomacy_interval_years,
                "department_review_interval_years": config.department_review_interval_years,
                "effective_review_months": {role.value: config.review_months(role) for role in (
                    AgentRole.SUPREME, AgentRole.DIPLOMACY, AgentRole.ECONOMY, AgentRole.MILITARY)},
                "max_department_reviews_per_tick": config.max_department_reviews_per_tick,
                "expert_ids": [item.expert_id for item in config.experts],
                "expert_provenance": config.expert_provenance(),
                "reasoning_effort": {
                    role.value: config.role(role).reasoning_effort
                    for role in (
                        AgentRole.SUPREME,
                        AgentRole.ECONOMY,
                        AgentRole.DIPLOMACY,
                        AgentRole.MILITARY,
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
