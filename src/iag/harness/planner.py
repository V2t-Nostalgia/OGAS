"""HIMA proposer ensemble and provider-neutral role model calls."""

from __future__ import annotations

import json
import re
import threading
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any

from pydantic import ValidationError

from iag.harness.context import BaselineResult, ContextAssembler
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
    ExpertConsultationRequest,
    HarnessConfig,
    ModelRoleConfig,
    PlanTask,
    StructuredPlan,
    ToolDefinition,
)
from iag.harness.tools import LazyToolRegistry, ModelToolSession
from iag.infrastructure.llm.model_client import chat_completion_message
from iag.infrastructure.llm.model_pool import ModelPool
from iag.infrastructure.llm.model_pool_runtime import ModelPoolRuntime


class PlanningError(RuntimeError):
    pass


def consultation_scope(observation):
    return observation.model_dump(mode="json", exclude={"state", "domains", "errors"})


def economic_construction_instruction(limit: int) -> str:
    return (
        "\nEconomic implementation mandate: inherit the supplied long-term empire plan "
        "and 3-5-year strategic guidance; do not rewrite empire strategy each review. "
        "If no such guidance was supplied, say so rather than inventing it, and use "
        "the current Human Operator goal and observed economy; a missing strategic "
        "document is not a prerequisite for independent legal construction. Select this "
        "cycle's construction priority and objective from that guidance and the current "
        "economy. Start with one justified resource/objective search, not a Cartesian "
        "scan of all resources and objectives. Reuse returned evidence; search another "
        "focus only for a specific unresolved decision or economic constraint. "
        f"Choose at most {limit} build_building tasks in the final plan, not {limit} per "
        "resource or per expert. This is a ceiling, not a quota. Compare base costs "
        "componentwise against current stocks and the combined planned commitments; "
        "forecast future income is not spendable stock for tasks due now. Trace each "
        "claimed resource benefit to the candidate's declared output channel: job "
        "inputs and upkeep consume resources, not produce them. Colony profit and "
        "empire balance are different accounting scopes. "
        "consider recurring inputs and known constraints. Conditional job capacity is "
        "a possible benefit, not guaranteed staffed output. Explicitly distinguish "
        "known costs, conditional opportunities and unproved actual increments. "
        "Do not require certainty of every future income to recognize a supported "
        "opportunity, or assume unknown costs are affordable. Justified waiting is "
        "allowed. Partial search coverage limits optimality claims, not the legality "
        "of returned offers; do not require exhaustive search or proof of future "
        "realized income before considering a conditional development opportunity. "
        "A wait should identify a specific decision-changing gap or strategic reason. "
        "Keep model guidance distinct from verified game rules and Human "
        "constraints. Only fresh returned handles may become executable tasks."
    )


def validate_construction_limit(document, limit):
    tasks = document.get("tasks", [])
    if isinstance(tasks, list) and sum(
        isinstance(t, dict) and isinstance(t.get("action"), dict)
        and t["action"].get("action_type") == "build_building" for t in tasks
    ) > limit:
        raise ValueError(f"Construction ceiling is {limit} tasks for the whole plan; select a subset or wait.")


def military_navigation_instruction() -> str:
    return (
        '\nMilitary movement implementation: inherit strategic goals and choose destinations yourself. '
        'For a concrete destination, inspect_fleet_navigation compares current native routes and active FTL availability; '
        'use fleet_ids to compare up to eight controlled fleets in one frozen observation. '
        'Ordinary navigation may combine hyperlanes, gateways, wormholes, L-gates and relays; do not replace it with '
        'a hyperlane-only reachability assumption or assume every unlocked bypass is usable. '
        'Jump and catapult are separately selected actions that replace current orders. Compare known travel time, '
        'native readiness, cooldown and scatter against the objective. Unknown risk, active-move duration and combat '
        'effects remain unknown, not zero. A catapult can complete at its native-selected system rather than the requested one. '
        'Resolve chosen semantic targets through inspect_native_instances, without paging; only fresh returned handles enter tasks. '
        'Use existing PlanTask.due dates for chosen departure timing and depends_on for operations requiring verified arrival. '
        'Dispatch is not arrival. Do not send another movement to a fleet with an unresolved OGAS submission or effect. '
        'An observed in-game order is not by itself an unresolved OGAS intent. Replacing a known existing order is '
        'a deliberate departmental choice, requiring current native legality, not an automatic prohibition. '
        'Multi-fleet rendezvous estimates are optional scheduling guidance, not synchronized-arrival guarantees. '
        'Do not assume success, force a mode, or substitute targets on refusal; use the actual execution feedback.'
    )


def plan_output_schema() -> dict[str, Any]:
    """Derive model-editable fields from the same contracts PlanBook validates."""
    task = PlanTask.model_json_schema()
    action = task["$defs"]["HarnessAction"]
    action["properties"].pop("application_id", None)
    task_fields = ("node_id", "title", "objective", "action", "due", "depends_on")
    properties = {key: task["properties"][key] for key in task_fields}
    properties["action"] = action
    task = {"type": "object", "properties": properties,
            "required": ["node_id", "title", "action"], "additionalProperties": False}
    plan = StructuredPlan.model_json_schema()["properties"]
    schema = {"type": "object", "properties": {
        **{key: plan[key] for key in ("title", "objective", "strategy_summary")},
        "tasks": {"type": "array", "items": task, "maxItems": 256},
    }, "required": ["title", "objective", "tasks"], "additionalProperties": False}
    # llama.cpp expands string maxima into bounded grammar repetitions and
    # rejects the larger Pydantic limits. Keep those limits in local validation.
    def wire_strings(value):
        if isinstance(value, dict):
            maximum = value.pop("maxLength", None)
            if maximum is not None:
                value["description"] = f"Executor validates at most {maximum} characters."
            for child in value.values():
                wire_strings(child)
        elif isinstance(value, list):
            for child in value:
                wire_strings(child)
    wire_strings(schema)
    return schema


@dataclass(slots=True)
class PlanningOutcome:
    plan: StructuredPlan | None = None
    leader_directive: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    model_calls: int = 0
    expert_proposals: list[dict[str, Any]] = field(default_factory=list)
    department_brief: dict[str, Any] | None = None
    no_action_reason: str | None = None


def _json_object(content: Any) -> dict[str, Any]:
    text = str(content or "").strip()
    if text.startswith("```"):
        first = text.find("\n")
        text = text[first + 1 :] if first >= 0 else text
        if text.rstrip().endswith("```"):
            text = text.rstrip()[:-3]
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise PlanningError("Model did not return a JSON object")
        try:
            value = json.loads(text[start : end + 1])
        except json.JSONDecodeError as error:
            raise PlanningError(f"Model returned invalid JSON: {error}") from error
    if not isinstance(value, dict):
        raise PlanningError("Model output must be a JSON object")
    return value


class RoleModelInvoker:
    """Use the platform's ModelPoolRuntime and ModelEndpoint contracts."""

    def __init__(
        self,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
    ) -> None:
        self.completion_fn = completion_fn
        self._count_lock = threading.Lock()
        self._local = threading.local()
        self._total_calls = 0

    def _record_call(self) -> None:
        with self._count_lock:
            self._total_calls += 1
            self._local.calls = int(getattr(self._local, "calls", 0)) + 1

    @property
    def calls(self) -> int:
        """Calls made by the current worker thread."""
        return int(getattr(self._local, "calls", 0))

    def invoke(
        self,
        config: ModelRoleConfig,
        messages: list[dict[str, Any]],
        *,
        role_name: str,
        tool_session: ModelToolSession | None = None,
        max_rounds: int = 8,
        max_corrections: int = 2,
        validate_result: Callable[[dict[str, Any]], None] | None = None,
        final_schema: dict[str, Any] | None = None,
        presentation=None,
    ) -> dict[str, Any]:
        if not config.endpoint.enabled:
            raise PlanningError(f"{role_name}: endpoint is disabled")
        pool = ModelPool(
            pool_id=f"harness-{role_name}-{config.endpoint.endpoint_id}",
            display_name=f"Harness {role_name}",
            endpoints=[config.endpoint],
        )
        runtime = ModelPoolRuntime(pool)
        options = config.options()
        conversation = [dict(item) for item in messages]
        if presentation is None and isinstance(tool_session, ModelToolSession):
            presentation = getattr(tool_session, "presentation", None)
        if tool_session is not None:
            directory = (
                "Authorized responsibility capability directory (not current legal instances):\n"
                + json.dumps(tool_session.capability_directory(), ensure_ascii=False, sort_keys=True))
            if conversation and conversation[0].get("role") == "system":
                conversation[0]["content"] += "\n\n" + directory
            else:
                conversation.insert(0, {"role": "system", "content": directory})
        if final_schema is not None:
            final_schema = deepcopy(final_schema)
            if presentation is not None:
                final_schema = presentation.final_schema(final_schema)
            if isinstance(tool_session, ModelToolSession) and tool_session.registry.provider is not None:
                names = sorted(a['action_type'] for a in tool_session.capability_directory()['actions'])
                tasks_schema = final_schema['properties']['tasks']
                if names:
                    tasks_schema['items']['properties']['action']['properties']['action_type']['enum'] = names
                else:
                    tasks_schema['maxItems'] = 0
            conversation.append({"role": "user", "content": (
                "After read-only discovery, return your final plan using finalize_plan. "
                "It only returns a proposed plan to validation; it does not execute game actions. "
                "Use the exact nested action schema. Keep explanations concise. "
                "Every task is an instruction to execute its action when due. Prose such as 'wait', "
                "'do not transact', 'candidate only', or priority=0 does not disable execution. "
                "For a decision to wait, return tasks=[] and put the reason in objective; do not "
                "encode evidence notes, alternatives or unrepresented conditions as executable tasks. "
                "Do not call other tools in the same response as finalize_plan."
            )})
        invalid_results = 0
        correction_limit = max(0, min(int(max_corrections), 2))
        correction_pending = False
        recovery_query = False
        round_limit = max(1, min(int(max_rounds), 16))
        if tool_session is not None:
            conversation.append({"role": "user", "content": (
                f"This response has at most {round_limit - 1} read-only discovery rounds, "
                "followed by one reserved final-answer round within the same request budget. "
                "Use returned evidence rather than repeating an unchanged query. "
                "Partial pages remain partial; follow their continuation when needed. "
                "Missing evidence is unknown, not proof that an action is illegal."
            )})
        _round = 0
        while _round < round_limit or correction_pending:
            correcting = correction_pending
            if correcting:
                correction_pending = False
            else:
                _round += 1
            final_only = (correcting and not recovery_query) or (not correcting and tool_session is not None and _round == round_limit)
            if final_only and not correcting:
                conversation.append({"role": "user", "content": (
                    "The read-only discovery budget is now exhausted. No more queries will run. "
                    "Return your final answer from the evidence already returned, using the "
                    "originally requested schema. State uncertainty or an honest wait reason "
                    "where evidence is missing; do not invent observations, actions or handles. "
                    + ("Use finalize_plan only; it proposes a plan, not execution."
                       if final_schema is not None else "Return one complete JSON object.")
                )})
            schemas = tool_session.schemas() if tool_session is not None and not final_only else None
            if final_schema is not None:
                schemas = [*(schemas or []), {"type": "function", "function": {
                    "name": "finalize_plan", "description": "Return a proposed plan for validation, not execution.",
                    "parameters": final_schema,
                }}]
            try:
                wire_messages, wire_schemas = (presentation.request(conversation, schemas, stable_prefix=getattr(tool_session, 'runtime_binding', None) is not None)
                    if presentation is not None else (conversation, schemas))
                raw = runtime.execute(
                    lambda endpoint, _schemas=wire_schemas, _messages=wire_messages: self.completion_fn(
                        endpoint,
                        _messages,
                        request_options=options,
                        tools=_schemas,
                    ),
                    require_tools=bool(schemas),
                )
            except Exception as error:
                raise PlanningError(
                    f"{role_name}: {type(error).__name__}: {error}"
                ) from error
            self._record_call()
            if not isinstance(raw, dict):
                raise PlanningError(f"{role_name}: completion returned no object")
            if raw.get("finish_reason") == "length":
                # Even valid-looking JSON or tool arguments may be an incomplete
                # intent. Nothing from this response may reach a tool or plan.
                if invalid_results >= correction_limit:
                    raise PlanningError(f"{role_name}: output token limit reached repeatedly")
                invalid_results += 1
                correction_pending = True
                recovery_query = False
                conversation.append({"role": "user", "content": (
                    "Your previous response reached the output token limit and was not accepted. "
                    "No tool calls or actions from that response were executed. "
                    "Return a concise complete response in the requested schema within the output budget. "
                    "Use only observed actions and parameters; do not invent missing information."
                )})
                continue
            calls = raw.get("tool_calls")
            final_calls = [c for c in calls if isinstance(c, dict)
                           and (c.get("function") or {}).get("name") == "finalize_plan"] if isinstance(calls, list) else []
            if final_calls or not isinstance(calls, list) or not calls:
                try:
                    if final_calls:
                        if final_schema is None or len(calls) != 1:
                            raise PlanningError("finalize_plan must be enabled and the only tool call; no calls executed")
                        arguments = final_calls[0]["function"].get("arguments")
                        value = _json_object(arguments) if isinstance(arguments, str) else arguments
                        if not isinstance(value, dict):
                            raise PlanningError("finalize_plan arguments must be an object")
                    else:
                        value = _json_object(raw.get("content"))
                    if presentation is not None:
                        value = presentation.validate_result(value, require_basis=final_schema is not None)
                    issues = []
                    if isinstance(tool_session, ModelToolSession) and tool_session.registry.provider is not None:
                        issues = tool_session.plan_action_errors(value)
                    if validate_result is not None:
                        try:
                            validate_result(value)
                        except (ValueError, PlanningError) as error:
                            if issues:
                                raise PlanningError(str(error) + '\n' + json.dumps({'action_errors': issues}, ensure_ascii=False)) from error
                            raise
                    if issues:
                        raise PlanningError(json.dumps({'action_errors': issues}, ensure_ascii=False))
                    return value
                except (ValueError, PlanningError) as error:
                    if invalid_results >= correction_limit:
                        raise
                    invalid_results += 1
                    correction_pending = True
                    recovery_query = bool(tool_session is not None and
                        re.search(r'instance|handle|offer', str(error), re.IGNORECASE))
                    # Only ask the model to repair an unsubmitted plan. Never
                    # retry a game operation or silently rewrite model intent.
                    conversation.extend([
                        {"role": "assistant", "content": (json.dumps(final_calls) if final_calls
                                                              else str(raw.get("content") or ""))},
                        {"role": "user", "content": (
                            "Plan validation failed before any submission: " + str(error)
                            + ("\nInvalid instance evidence: never guess or edit an instance_id. One bounded read-only "
                               "query round is available in this correction, then return a complete corrected plan. "
                               "Fetch current instances through your authorized queries; if evidence cannot be "
                               "obtained, return tasks=[] with a wait reason. No operation is retried."
                               if recovery_query else "\nThis correction is final-answer-only; no additional discovery is authorized.")
                            + "\nUse only authorized actions and evidenced parameters. "
                            "Return a corrected plan in the requested schema, or tasks=[] with an honest "
                            "wait reason. Do not invent replacement commands."
                            if validate_result is not None else
                            "Response validation failed before any submission: " + str(error)
                            + "\nReturn one concise complete JSON object in the originally requested schema. "
                            "Preserve your intended assessment; do not invent actions or parameters. "
                            "No actions from the invalid response were executed."
                        )},
                    ])
                    continue
            if tool_session is None:
                raise PlanningError(f"{role_name}: model called tools without a scope")
            if final_only:
                raise PlanningError(
                    f"{role_name}: discovery budget exhausted; no further tool calls executed"
                )
            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": str(raw.get("content") or ""),
                "tool_calls": calls,
            }
            for provider_content in ("responses_output", "anthropic_content", "reasoning_content"):
                if provider_content in raw:
                    assistant[provider_content] = raw[provider_content]
            conversation.append(assistant)
            for call in calls:
                if not isinstance(call, dict):
                    raise PlanningError(f"{role_name}: malformed tool call")
                function = call.get("function")
                if not isinstance(function, dict):
                    raise PlanningError(f"{role_name}: tool call lacks function")
                name = str(function.get("name") or "")
                raw_arguments = function.get("arguments", {})
                if isinstance(raw_arguments, str):
                    try:
                        arguments = json.loads(raw_arguments or "{}")
                    except json.JSONDecodeError as error:
                        raise PlanningError(
                            f"{role_name}: invalid arguments for {name}"
                        ) from error
                else:
                    arguments = raw_arguments
                if not isinstance(arguments, dict):
                    raise PlanningError(
                        f"{role_name}: arguments for {name} must be an object"
                    )
                try:
                    if presentation is not None:
                        arguments = presentation.restore_handles(arguments)
                    result = tool_session.handle(name, arguments)
                except Exception as error:  # noqa: BLE001 - surface to model
                    result = (tool_session.query_error_feedback(name, arguments, error)
                              if isinstance(tool_session, ModelToolSession) else {
                                  "success": False, "error": f"{type(error).__name__}: {error}"})
                conversation.append(
                    {
                        "role": "tool",
                        "tool_call_id": str(call.get("id") or ""),
                        "name": name,
                        "content": json.dumps(
                            result,
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                    }
                )
            if correcting:
                # A handle correction may obtain evidence once, then must finalize.
                recovery_query = False
                correction_pending = True
        raise PlanningError(f"{role_name}: tool round limit exceeded")


class HimaPlanningService:
    """Department planning with optional single-use leader-authorized advice."""

    def __init__(
        self,
        config: HarnessConfig,
        *,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
        context_assembler: ContextAssembler | None = None,
        tool_registry: LazyToolRegistry | None = None,
        plan_preparer: Callable[..., StructuredPlan] | None = None,
        evidence_store=None,
        scientific_executor=None,
    ) -> None:
        self.config = config
        self.invoker = RoleModelInvoker(completion_fn)
        self.contexts = context_assembler or ContextAssembler()
        self.tool_registry = tool_registry
        self.plan_preparer = plan_preparer
        self.evidence_store = evidence_store
        self.scientific_executor = scientific_executor

    def _tool_session(
        self,
        observation: EmpireObservation,
        role: AgentRole,
        military_binding=None,
        diplomacy_binding=None,
    ) -> ModelToolSession | None:
        if self.tool_registry is None and not self.config.compact_semantic_evidence and military_binding is None and diplomacy_binding is None:
            return None
        registry = self.tool_registry or LazyToolRegistry(None)
        if self.config.economic_observation_mode == 'summary_detail':
            from iag.harness.economic_detail import EconomicDetailProvider

            registry = LazyToolRegistry(EconomicDetailProvider(registry, observation))
        elif self.config.economic_observation_mode in {'summary_query', 'evidence_summary'}:
            from iag.harness.economic_query import EconomicStateQueryProvider

            registry = LazyToolRegistry(EconomicStateQueryProvider(registry, observation))
        if military_binding is not None:
            from iag.harness.military_state import MilitaryRuntimeProvider

            registry = LazyToolRegistry(MilitaryRuntimeProvider(registry, military_binding, self.scientific_executor))
        if diplomacy_binding is not None:
            from iag.harness.diplomacy_state import DiplomacyRuntimeProvider

            registry = LazyToolRegistry(DiplomacyRuntimeProvider(registry, diplomacy_binding))
        session = ModelToolSession(
            registry,
            session_id=observation.session_id,
            country_id=observation.country_id,
            role=role,
            query_timeout_seconds=self.config.query_timeout_seconds,
            query_memory_bytes=self.config.query_memory_bytes,
            query_max_suspensions=self.config.query_max_suspensions,
            query_max_output_chars=self.config.query_max_output_chars,
        )
        session.runtime_binding = military_binding or diplomacy_binding
        if self.config.compact_semantic_evidence or diplomacy_binding is not None:
            from iag.harness.semantic_presentation import SemanticPresentation

            session.presentation = SemanticPresentation(
                scope={"session_id": observation.session_id, "country_id": observation.country_id,
                       "role": role.value, "snapshot_id": observation.snapshot_id,
                       "timeline": observation.timeline, "world_id": observation.world_id},
                actions={a["action_type"] for a in session.capability_directory()["actions"]},
                store=self.evidence_store,
            )
        return session

    @staticmethod
    def _messages(
        context: Any,
        output_schema: dict[str, Any],
    ) -> list[dict[str, Any]]:
        messages = list(context.messages)
        stable_contract = (
            {
                "role": "user",
                "content": (
                    "You may call the scoped read-only functions before answering. "
                    "When current facts are missing, discover and load tools, then "
                    "actually call them; never claim a query occurred without a tool result. "
                    "Missing evidence is unknown, not proof that an action is illegal. "
                    "After gathering evidence, your FINAL answer must be exactly one "
                    "JSON object matching this schema, without Markdown or hidden reasoning.\n"
                    + json.dumps(output_schema, ensure_ascii=False, sort_keys=True)
                ),
            }
        )
        if any('military_strategic_view.v1' in str(m.get('content', '')) for m in messages):
            first_dynamic = next((i for i, m in enumerate(messages) if m['role'] != 'system'), len(messages))
            messages.insert(first_dynamic, stable_contract)
        else:
            messages.append(stable_contract)
        return messages

    def plan_leader(
        self,
        observation: EmpireObservation,
        baseline: BaselineResult,
        directive: str,
        compressed_history: str,
        tools: list[ToolDefinition],
        *,
        event_payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PlanningOutcome:
        config = self.config.supreme
        if config is None:
            return PlanningOutcome(errors=["model_not_configured:supreme"])
        empire_name = (metadata or {}).get("english_name") or (metadata or {}).get("name")
        if not isinstance(empire_name, str) or not empire_name.strip():
            empire_name = f"empire identified by Country {observation.country_id}"
        # Bind only this role's identity label; never interpret other prompt braces.
        leader_prompt = config.system_prompt.replace(
            "{empire_name}", json.dumps(empire_name.strip(), ensure_ascii=True)
        )
        context = self.contexts.build(
            role=AgentRole.SUPREME,
            economic_observation_mode=self.config.economic_observation_mode,
            military_observation_mode=self.config.military_observation_mode,
            system_prompt=leader_prompt,
            observation=observation,
            baseline=baseline,
            directive=directive,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            extra_instruction=(
                "Perform a 3-5 year strategic review. Set durable priorities and "
                "department requests. A single EventChain may wake you only once.\n"
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
            ),
        )
        schema = {
            "strategy_summary": "string",
            "objectives": ["string"],
            "department_requests": {
                "economy": "string",
                "diplomacy": "string",
                "military": "string",
            },
            "event_chain_direction": "string",
            "expert_consultation": "null, or {event_id, event_chain_id, department: economy|military|diplomacy, count: integer 0..2, reason}. Only explicitly authorize for the supplied specific event when extra strategic discussion is warranted. Emergency alone does not authorize experts. Never authorize ongoing consultation or operational micromanagement.",
        }
        before = self.invoker.calls
        try:
            value = self.invoker.invoke(
                config,
                self._messages(context, schema),
                role_name="supreme",
                tool_session=self._tool_session(observation, AgentRole.SUPREME),
                max_rounds=8,
            )
            if not str(value.get("strategy_summary") or "").strip():
                raise PlanningError("supreme: strategy_summary is required")
            if value.get("expert_consultation") is not None:
                request = ExpertConsultationRequest.model_validate(value["expert_consultation"])
                if not event_payload or any(getattr(request, k) != event_payload.get(k) for k in ("event_id", "event_chain_id")):
                    raise PlanningError("supreme: consultation requires the current event identity")
                value["expert_consultation"] = request.model_dump()
            return PlanningOutcome(
                leader_directive=value,
                model_calls=self.invoker.calls - before,
            )
        except Exception as error:  # noqa: BLE001 - role failure is reported
            return PlanningOutcome(
                errors=[str(error)],
                model_calls=self.invoker.calls - before,
            )

    def plan_department(
        self,
        *,
        role: AgentRole,
        observation: EmpireObservation,
        baseline: BaselineResult,
        directive: str,
        compressed_history: str,
        tools: list[ToolDefinition],
        corrections: list[dict[str, Any]] | None = None,
        movement_feedback: dict[str, Any] | None = None,
        user_message: str = "",
        event_payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        model_guidance: dict[str, Any] | None = None,
        consultation_cycle: str | None = None,
    ) -> PlanningOutcome:
        if role not in {AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.MILITARY}:
            return PlanningOutcome(errors=[f"unsupported_department_role:{role.value}"])
        role_config = self.config.role(role)
        if role_config is None:
            return PlanningOutcome(errors=[f"model_not_configured:{role.value}"])
        count = 0
        if consultation_cycle and event_payload and self.evidence_store is not None:
            count = self.evidence_store.consume_expert_consultation(
                observation.session_id, observation.country_id,
                {"cycle": consultation_cycle, "scope": consultation_scope(observation),
                 "event_id": event_payload.get("event_id"), "event_chain_id": event_payload.get("event_chain_id"),
                 "department": role.value},
            )
        if count > len(self.config.experts):
            return PlanningOutcome(errors=["authorized_expert_configuration_missing"])
        selected_experts = self.config.experts[:count]
        before = self.invoker.calls
        outcome = PlanningOutcome()
        military_binding = None
        diplomacy_binding = None
        if role == AgentRole.DIPLOMACY:
            from iag.harness.diplomacy_state import DiplomacyBinding

            diplomacy_binding = DiplomacyBinding(observation, (metadata or {}).get("political_context"), self.evidence_store)
        if role == AgentRole.MILITARY and self.config.military_observation_mode == 'strategic':
            from iag.harness.military_state import MilitaryBinding

            military_binding = MilitaryBinding(observation, movement_feedback, self.evidence_store)
            observation = military_binding.observation
        construction_instruction = economic_construction_instruction(
            self.config.max_construction_tasks_per_plan
        ) if role == AgentRole.ECONOMY else military_navigation_instruction() if role == AgentRole.MILITARY else ""
        user_directive = directive
        if user_message.strip():
            user_directive += f"\nPlayer message for this department:\n{user_message.strip()}"
        context = self.contexts.build(
            role=role,
            economic_observation_mode=self.config.economic_observation_mode,
            military_observation_mode=self.config.military_observation_mode,
            military_binding=military_binding,
            diplomacy_binding=diplomacy_binding,
            system_prompt=role_config.system_prompt,
            observation=observation,
            baseline=baseline,
            directive=user_directive,
            movement_feedback=movement_feedback,
            model_guidance=model_guidance,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            extra_instruction=(
                "Form a concise department brief. Respect the visible observation "
                "and the main directive.\n"
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
                + construction_instruction
            ),
        )
        department_session = self._tool_session(observation, role, military_binding, diplomacy_binding)
        brief = {}
        try:
            brief = self.invoker.invoke(
                role_config,
                self._messages(
                    context,
                    {
                        "domain": role.value,
                        "brief": "string",
                        "priorities": ["string"],
                        "constraints": ["string"],
                    },
                ),
                role_name=f"{role.value}_department",
                tool_session=department_session,
                max_rounds=8,
            ) if selected_experts else {}
            outcome.department_brief = brief or None
        except Exception as error:  # noqa: BLE001 - role failure is reported
            outcome.errors.append(str(error))
            outcome.model_calls = self.invoker.calls - before
            return outcome

        proposals: list[dict[str, Any]] = []
        observed = department_session.evidence() if department_session is not None else []
        department_evidence_json = json.dumps(observed, ensure_ascii=False, sort_keys=True)
        proposal_schema = {
            "expert_id": "string",
            "assessment": "string",
            "objectives": ["string"],
            "actions": [
                {
                    "action_type": "string",
                    "target_id": "string",
                    "arguments": {},
                    "priority": "integer 0..100",
                    "due": "YYYY.MM.DD or YYYY.MM.month_end or immediate",
                    "title": "string",
                }
            ],
            "reasoning_summary": "string",
        }
        def propose(expert):
            before_expert = self.invoker.calls
            expert_prompt = expert.system_prompt or role_config.system_prompt
            expert_context = self.contexts.build(
                role=role,
                economic_observation_mode=self.config.economic_observation_mode,
                military_observation_mode=self.config.military_observation_mode,
                military_binding=military_binding,
                diplomacy_binding=diplomacy_binding,
                system_prompt=expert_prompt,
                observation=observation,
                baseline=baseline,
                directive=user_directive,
                movement_feedback=movement_feedback,
                model_guidance=model_guidance,
                compressed_history=compressed_history,
                tools=tools,
                metadata=metadata,
                extra_instruction=(
                    f"You are independent HIMA proposer {expert.expert_id}. Give "
                    f"your own {'operational implementation' if role == AgentRole.ECONOMY else 'strategic'} proposal for this Stellaris department."
                    " Executable actions must use exact plan-only action contracts from "
                    "search_tools or native capability queries, with current parameter "
                    "evidence. A strategic objective is not an action_type. Keep goals "
                    "without a discovered execution contract in objectives, not actions."
                    "\nModel provenance:\n"
                    + json.dumps(self.config.expert_provenance(), sort_keys=True)
                    + "\nDepartment brief (model opinion, not verified rules or Human constraints):\n"
                    + json.dumps(brief, ensure_ascii=False, sort_keys=True)
                    + "\nActual department query evidence (partial domains remain partial):\n"
                    + department_evidence_json
                    + "\nExecution corrections:\n"
                    + json.dumps(corrections or [], ensure_ascii=False, sort_keys=True)
                    + "\nPlayer message:\n"
                    + (user_message or "(none)")
                    + construction_instruction
                ),
            )
            expert_session = self._tool_session(observation, role, military_binding, diplomacy_binding)
            try:
                proposal = self.invoker.invoke(
                    ModelRoleConfig(
                        endpoint=expert.endpoint,
                        system_prompt=expert.system_prompt,
                        request_options=expert.request_options,
                        reasoning_effort=expert.reasoning_effort,
                    ),
                    self._messages(expert_context, proposal_schema),
                    role_name=f"hima_expert_{expert.expert_id}",
                    tool_session=expert_session,
                    max_rounds=8,
                )
                proposal["expert_id"] = expert.expert_id
                return proposal, None, self.invoker.calls - before_expert, expert_session.evidence() if expert_session else []
            except Exception as error:  # noqa: BLE001 - incomplete ensemble
                return None, str(error), self.invoker.calls - before_expert, expert_session.evidence() if expert_session else []
        expert_calls = 0
        # Only inference overlaps; NativePorts serializes game query/submit windows.
        with ThreadPoolExecutor(max_workers=max(1, len(selected_experts)), thread_name_prefix="hima-proposer") as pool:
            for proposal, error, calls, evidence in pool.map(propose, selected_experts):
                expert_calls += calls
                observed.extend(evidence)
                if error:
                    outcome.errors.append(error)
                else:
                    proposals.append(proposal)
        outcome.expert_proposals = proposals
        if len(proposals) != len(selected_experts) or outcome.errors:
            outcome.errors.append(
                "authorized_consultation_incomplete: department planning held; grant remains consumed"
            )
            outcome.model_calls = self.invoker.calls - before + expert_calls
            return outcome

        if military_binding is not None:
            # Repeated reads share facts; retain distinct evidence and all opinions.
            observed = list({json.dumps(item, sort_keys=True): item for item in observed}.values())

        plan_context = self.contexts.build(
            role=role,
            economic_observation_mode=self.config.economic_observation_mode,
            military_observation_mode=self.config.military_observation_mode,
            military_binding=military_binding,
            diplomacy_binding=diplomacy_binding,
            system_prompt=role_config.system_prompt,
            observation=observation,
            baseline=baseline,
            directive=user_directive,
            movement_feedback=movement_feedback,
            model_guidance=model_guidance,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            extra_instruction=(
                "You are the responsible department. Independently investigate current facts and form your final "
                "structured plan. Expert opinions, if supplied, are one-time advice, not authority. "
                "Do not request or authorize additional experts. Do not claim experts are StarCraft-trained "
                "checkpoints. Preserve scheduled dates, dependencies, and explicit "
                "action arguments. Omit application_id: the executor resolves the compiled "
                "owner from the selected action, which need not be the department default. "
                "For a native offer, action.arguments must be {\"instance_id\":\"the returned handle\"}; "
                "putting the handle only in target_id is not the action's parameter schema. "
                "Copy the entire opaque handle verbatim from an actual tool result. "
                "Do not abbreviate it or trust a shortened handle in an expert's prose; "
                "query current instances yourself if the exact value is missing. "
                "If no current action is justified, return tasks=[] "
                "and explain the wait in objective; never fabricate an offer.\nObserved triggering event:\n"
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
                + "\nDepartment brief (model opinion, not verified rules):\n"
                + json.dumps(brief, ensure_ascii=False, sort_keys=True)
                + "\nActual read-only query evidence (not model claims or completed actions):\n"
                + json.dumps(observed, ensure_ascii=False, sort_keys=True)
                + "\nExpert proposals:\n"
                + json.dumps(proposals, ensure_ascii=False, sort_keys=True)
                + "\nCorrections:\n"
                + json.dumps(corrections or [], ensure_ascii=False, sort_keys=True)
                + "\nPlayer message:\n"
                + (user_message or "(none)")
                + construction_instruction
            ),
        )
        plan_schema = {
            "title": "string",
            "objective": "string",
            "strategy_summary": "string",
            "tasks": [
                {
                    "node_id": "unique string",
                    "title": "string",
                    "objective": "string",
                    "action": {
                        "action_type": "exact discovered writable action_type, never a domain or goal",
                        "target_id": "string",
                        "arguments": {},
                        "priority": "integer 0..100",
                    },
                    "due": "YYYY.MM.DD or YYYY.MM.month_end or immediate",
                    "depends_on": ["existing node_id"],
                }
            ],
        }
        def validate_plan(document):
            editable = plan_output_schema()
            extra = set(document) - set(editable["properties"])
            if extra:
                raise ValueError("Plan output has non-editable fields: " + ", ".join(sorted(extra)))
            if document.get("tasks") == [] and str(document.get("objective") or "").strip():
                return
            raw_tasks = document.get("tasks", [])
            if role == AgentRole.ECONOMY:
                validate_construction_limit(document, self.config.max_construction_tasks_per_plan)
            if not isinstance(raw_tasks, list) or not raw_tasks:
                raise ValueError("A plan needs tasks or an explicit no-action objective")
            available = None
            if self.tool_registry is not None and self.tool_registry.provider is not None:
                available = {tool.name: tool for tool in self.tool_registry.catalog(
                    observation.session_id, observation.country_id
                ) if not tool.read_only and self.tool_registry._allowed(role, tool)}
            problems = []
            unknown_actions = False
            tasks = []
            for index, item in enumerate(raw_tasks):
                # Report contract and shape defects together, so correcting JSON
                # nesting does not exhaust the budget before action discovery.
                raw_action = item.get("action") if isinstance(item, dict) else None
                task_schema = editable["properties"]["tasks"]["items"]
                if isinstance(item, dict):
                    extra = set(item) - set(task_schema["properties"])
                    if extra:
                        problems.append(f"tasks[{index}]: Non-editable fields {sorted(extra)}; execution state belongs to the executor.")
                if isinstance(raw_action, dict):
                    extra = set(raw_action) - set(task_schema["properties"]["action"]["properties"])
                    if extra:
                        problems.append(f"tasks[{index}].action: Non-editable fields {sorted(extra)}.")
                name = raw_action.get("action_type") if isinstance(raw_action, dict) else None
                if raw_action is None:
                    problems.append(f"tasks[{index}]: Missing nested action object. Put action_type, target_id, "
                                    "arguments and priority inside action; node_id/title/due/depends_on stay on the task.")
                elif available is not None and (not isinstance(name, str) or name not in available):
                    unknown_actions = True
                    problems.append(f"tasks[{index}]: Action {name!r} is not a discovered write tool "
                                    f"in the {role.value} department scope")
                try:
                    tasks.append(PlanTask.model_validate(item))
                    if available is not None and name in available:
                        pattern = available[name].parameters.get("properties", {}).get("instance_id", {}).get("pattern")
                        if pattern:
                            args = tasks[-1].action.arguments
                            if set(args) != {"instance_id"} or not isinstance(args["instance_id"], str) or not re.fullmatch(pattern, args["instance_id"]):
                                problems.append(f"tasks[{index}]: Copy the exact server-issued instance_id from a current query; a technology/object name is not a handle.")
                except ValidationError as error:
                    problems.extend(f"tasks[{index}].{'.'.join(map(str, e['loc']))}: {e['msg']}"
                                    for e in error.errors(include_input=False, include_url=False)[:4])
                except ValueError as error:
                    problems.append(f"tasks[{index}]: {error}")
            if not problems:
                try:
                    proposed = StructuredPlan(plan_id="validation-only", title=str(document.get("title") or "Plan"),
                                              objective=str(document.get("objective") or "Plan"), role=role, tasks=tasks,
                                              strategy_summary=str(document.get("strategy_summary") or ""))
                    if self.plan_preparer is not None:
                        self.plan_preparer(observation.session_id, observation.country_id, proposed)
                except (ValueError, KeyError, OSError) as error:
                    problems.append(str(error))
            if problems:
                if unknown_actions:
                    if len(available) <= 8:
                        problems.append("Exact writable action_type values in this scope: " + json.dumps(sorted(available)))
                    problems.append("Use search_tools for plan-only argument schemas and read-only "
                                    "queries for current parameters. Do not rename a goal into a command.")
                raise ValueError("\n".join(problems[:12]) + (f"\n{len(problems)-12} further errors of the same plan; correct all tasks." if len(problems)>12 else ""))
        try:
            department_plan = self.invoker.invoke(
                role_config,
                self._messages(plan_context, plan_schema),
                role_name=f"{role.value}_planner",
                tool_session=self._tool_session(observation, role, military_binding, diplomacy_binding),
                max_rounds=8,
                validate_result=validate_plan,
                final_schema=plan_output_schema(),
            )
            if department_plan.get("tasks") == [] and str(department_plan.get("objective") or "").strip():
                outcome.no_action_reason = str(department_plan.get("strategy_summary") or department_plan["objective"])
                outcome.model_calls = self.invoker.calls - before + expert_calls
                return outcome
            plan = StructuredPlan(
                plan_id=f"harness-{role.value}-{uuid.uuid4().hex}",
                title=str(department_plan.get("title") or f"{role.value} plan"),
                objective=str(
                    department_plan.get("objective")
                    or brief.get("brief")
                    or f"Advance {role.value} priorities"
                ),
                role=role,
                strategy_summary=str(department_plan.get("strategy_summary") or ""),
                tasks=[PlanTask.model_validate(item) for item in department_plan.get("tasks", [])],
            )
            outcome.plan = plan
        except Exception as error:  # noqa: BLE001 - validation failure is visible
            outcome.errors.append(f"department_planner: {type(error).__name__}: {error}")
        outcome.model_calls = self.invoker.calls - before + expert_calls
        return outcome
