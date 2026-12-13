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
from functools import lru_cache
from typing import Any

from pydantic import ValidationError

from iag.core.context_window import estimate_messages_tokens, estimate_text_tokens
from iag.harness.governance import expert_planning_prompt, role_planning_prompt
from iag.harness.context import BaselineResult, ContextAssembler
from iag.harness.context_policy import leader_observation
from iag.harness.planning_budget import (
    candidate_plan_schema, fit_planning_request, planning_directory, planning_discovery_message, planning_schemas,
)
from iag.harness.player_language import PlayerLanguage
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
    ExpertConsultationRequest,
    HarnessConfig,
    ModelRoleConfig,
    ObservationClaim,
    PlanTask,
    ReadyPlanTask,
    StructuredPlan,
    ToolDefinition,
)
from iag.harness.tools import CORE_TOOLS, LazyToolRegistry, ModelToolSession
from iag.harness.calendar import DueSpec, GameDate
from iag.harness.grounding import ADVICE, ADVICE_GUIDANCE, CLAIM_GUIDANCE, ECONOMY_ADVICE_GUIDANCE, TurnGrounding, mark_ungrounded_tasks
from iag.harness.player_explanation import INTENT_SCHEMA, PlayerExplanation, model_task
from iag.harness.leader_reply import LeaderReply, PLAYER_REPLY_SCHEMA, SENTENCE_LIMIT
from iag.harness.leader_chat import LeaderChatEvidence, ROLES, decode_draft, decode_repairs, decode_review, render_reviewed_chat
from iag.harness.department_chat import ANSWER_SCHEMA, DepartmentChatEvidence
from iag.infrastructure.llm.model_client import chat_completion_message, role_request_session
from iag.infrastructure.llm.model_pool import ModelPool
from iag.infrastructure.llm.model_pool_runtime import ModelPoolRuntime


class PlanningError(RuntimeError):
    pass


class DepartmentBudgetExhausted(PlanningError):
    pass


class DepartmentModelBudget:
    """One department review, including authorized consultation and corrections."""

    def __init__(self, requests: int, tokens: int):
        self.requests_left = requests
        self.tokens_left = tokens
        self._lock = threading.Lock()

    def final_request(self, cost: int, reserved_requests: int) -> bool:
        with self._lock:
            return self.requests_left <= reserved_requests + 1 or self.tokens_left < 2 * cost

    def admit(self, cost: int, reserved_requests: int) -> None:
        with self._lock:
            if self.requests_left <= reserved_requests:
                raise DepartmentBudgetExhausted("department_model_request_budget_exhausted")
            if self.tokens_left < cost:
                raise DepartmentBudgetExhausted("department_model_token_budget_exhausted")
            self.requests_left -= 1
            self.tokens_left -= cost

    def settle(self, cost: int, usage) -> None:
        total = usage.get("total_tokens")
        if type(total) is int and total > 0:
            with self._lock:
                self.tokens_left += cost - total


def consultation_scope(observation):
    return observation.model_dump(mode="json", exclude={"state", "domains", "errors"})


def correction_context(corrections):
    """Give the next review the exact scope of a terminal receipt and its effect evidence."""
    rows = []
    for row in corrections or []:
        evidence = row.get("evidence") or {}
        if feedback := evidence.get("revalidation_feedback"):
            rows.append({"action_type":row["expected"], "outcome":feedback["kind"],
                         "error":feedback["reason"], "parameters":feedback["target"],
                         "revalidation_feedback":feedback})
            continue
        native = (evidence.get("native_result") or {}).get("evidence") or {}
        backend = native.get("backend_evidence") or {}
        saved = backend.get("save_evidence")
        if row.get("observed") == "broker_explicitly_rejected" and evidence.get("outcome_tier") == "rejected_before_post":
            outcome = "rejected_before_post"
        elif backend.get("execution_outcome") == "effect_refuted_by_save":
            outcome = "effect_refuted_by_save"
        else:
            rows.append(row)
            continue
        rows.append({"action_type": row["expected"], "outcome": outcome, "error": evidence.get("error"),
                     "parameters": evidence.get("offered_parameters") or (saved or {}).get("expected"),
                     "save_evidence": saved,
                     "next_decision": "The previous intent is terminal. Use fresh evidence. "
                     "Do not repeat the same parameters unless a decision-relevant condition changed."})
    return rows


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
        "resource or per expert. This is a ceiling, not a quota. The construction tool's cost_assessment "
        "provides the saved-stock comparison and exact shortfalls for one applicable definition cost. "
        "Report those statuses as given. Unknown affordability is neither a shortfall nor coverage. "
        "If no assessment was returned, leave affordability open. Final charges are unknown until priced. "
        "For a wait, name the concrete missing offer or unknown cost; do not estimate when stock will recover. "
        "Keep the response anchored to the selected research offer and slot; omit estimates of "
        "research costs, effects or completion unless the supplying observation or rule proves them. "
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
        "In a player conversation distinguish an operational decision from a query, a status question "
        "or a clarification. Use reply_kind=decision for an order; query/status/clarification require tasks=[]. "
        "For a candidate query inspect current offers and report facts without creating a plan. For status "
        "use durable movement feedback, not an invented hold strategy or a new movement. The platform "
        "renders checked query and receipt facts. "
        '\nMilitary movement implementation: inherit strategic goals and choose destinations yourself. '
        'An explicit player or superior movement order supplies the task constraints: retain its named fleet '
        'and destination rather than replacing it with a general readiness assessment or an unrelated move. '
        'Resolve those names against the authorized observation, then inspect_native_instances with '
        'action_type=move_fleet and target={fleet_id,destination_system_id}. A concrete movement order '
        'needs an operational decision using the returned current offer, not only a strategic brief. '
        'Before deciding to wait, investigate the requested movement; distinguish a missing execution '
        'capability, an unqueried target, a refused query and a deliberate strategic deferral. '
        'If the target is ambiguous, ask for the missing identity instead of choosing another fleet or system. '
        'A query limited to adjacent hyperlanes cannot prove that a more distant system is unreachable. '
        'Do not invent intermediate executable offers or claim that the requested destination was reached. '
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


def plan_output_schema(*, saved_advice=False, role=None, player_explanation=False) -> dict[str, Any]:
    """Derive model-editable fields from the same contracts PlanBook validates."""
    task = PlanTask.model_json_schema()
    definitions = task["$defs"]
    action = definitions["HarnessAction"]
    action["properties"].pop("application_id", None)
    if saved_advice:
        action["properties"]["action_type"]["enum"] = [
            name for name, (owner, _) in ADVICE.items() if owner in (None, role)
        ]
    task_fields = ("node_id", "title", "objective", "action", "due", "depends_on", "references", "claims")
    properties = {key: task["properties"][key] for key in task_fields}
    properties["action"] = action
    task = {"type": "object", "properties": properties,
            "required": ["node_id", "title", "action"], "additionalProperties": False}
    plan = StructuredPlan.model_json_schema()["properties"]
    schema = {"type": "object", "properties": {
        **{key: plan[key] for key in ("title", "objective", "strategy_summary")},
        "tasks": {"type": "array", "items": task, "maxItems": 256},
    }, "required": ["title", "objective", "tasks"], "additionalProperties": False}
    schema["$defs"] = {key: definitions[key] for key in ("PlanReference", "ObservationClaim")}
    if player_explanation:
        for key in ("title", "objective", "strategy_summary"):
            schema["properties"].pop(key)
        for key in ("title", "objective"):
            task["properties"].pop(key)
        task["required"].remove("title")
        schema["required"] = ["tasks"]
        schema["properties"]["player_intent"] = task["properties"]["player_intent"] = deepcopy(INTENT_SCHEMA)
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
    operator_direction: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    model_calls: int = 0
    expert_proposals: list[dict[str, Any]] = field(default_factory=list)
    department_brief: dict[str, Any] | None = None
    no_action_reason: str | None = None
    department_observations: list[dict[str, Any]] = field(default_factory=list)
    query_evidence: list[dict[str, Any]] = field(default_factory=list)
    context_pruning: list[dict[str, Any]] = field(default_factory=list)
    tool_timings: list[dict[str, Any]] = field(default_factory=list)
    player_message: str | None = None
    reply_kind: str | None = None
    intent_audit: list[dict[str, Any]] = field(default_factory=list)
    player_text_audit: dict[str, Any] = field(default_factory=dict)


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


def _directory_text(directory):
    # The full authorized projection is the key, including grant and schema changes.
    return _compact_directory(json.dumps(directory, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


@lru_cache(maxsize=16)
def _compact_directory(encoded: str) -> str:
    """Factor identical argument schemas in the prompt only, never in callable tools."""
    directory = json.loads(encoded)
    actions = directory.get("actions", directory.get("other_actions", []))
    actions.sort(key=lambda action: action["action_type"])
    if "preloaded_queries" in directory:
        directory["preloaded_queries"].sort()
    groups = {}
    for action in actions:
        action["instance_queries"].sort()
        schema = json.dumps(action["arguments_schema"], ensure_ascii=False, separators=(",", ":"))
        groups.setdefault(schema, []).append(action)
    definitions = {}
    for group in groups.values():
        if len(group) > 1 and group[0]["arguments_schema"]:
            key = f"args{len(definitions) + 1}"
            definitions[key] = group[0]["arguments_schema"]
            for action in group:
                action["arguments_schema"] = {"$ref": f"#/$defs/{key}"}
    if definitions:
        directory["$defs"] = definitions
    return json.dumps(directory, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


_DISCOVERY_ORDER = {tool.name: i for i, tool in enumerate(CORE_TOOLS)}


def _ordered_schemas(schemas):
    """Order the already selected tools. Never affect the session's LRU selection."""
    def order(schema):
        function = schema["function"]
        name = function["name"]
        properties = function.get("parameters", {}).get("properties", {})
        # A snapshot enum must stay exact, but need not split the static tools.
        pinned = bool(properties.get("snapshot_id", {}).get("enum"))
        return pinned, _DISCOVERY_ORDER.get(name, len(_DISCOVERY_ORDER)), name

    return sorted(schemas, key=order)


@dataclass
class _PlanningPrompt:
    """Keep scoped instructions separate from the observation until the turn is assembled."""

    scoped_tools: dict[str, Any]
    instructions: list[dict[str, Any]]
    context: list[dict[str, Any]]


class RoleModelInvoker:
    """Use the platform's ModelPoolRuntime and ModelEndpoint contracts."""

    def __init__(
        self,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
        *,
        read_only_planning: bool = False,
    ) -> None:
        self.completion_fn = completion_fn
        self.read_only_planning = read_only_planning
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

    @role_request_session()
    def invoke(
        self,
        config: ModelRoleConfig,
        messages: list[dict[str, Any]] | _PlanningPrompt,
        *,
        role_name: str,
        tool_session: ModelToolSession | None = None,
        max_rounds: int = 8,
        max_corrections: int = 2,
        parse_result: Callable[[Any], dict[str, Any]] = _json_object,
        validate_result: Callable[[dict[str, Any]], None] | None = None,
        grounding_errors: Callable | None = None,
        mark_ungrounded: Callable | None = None,
        validate_prepared: Callable | None = None,
        final_schema: dict[str, Any] | None = None,
        presentation=None,
        prepare_task: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
        budget: DepartmentModelBudget | None = None,
        reserved_requests: int = 0,
        explanation: PlayerExplanation | None = None,
        conversation_evidence: DepartmentChatEvidence | None = None,
        context_pruning: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        if not config.endpoint.enabled:
            raise PlanningError(f"{role_name}: endpoint is disabled")
        endpoint = config.endpoint
        if budget is not None and endpoint.sdk_max_retries:
            # One budget admission pays for one provider attempt. A failed or
            # disconnected POST may have consumed tokens without returning usage.
            endpoint = endpoint.model_copy(update={"sdk_max_retries": 0})
        pool = ModelPool(
            pool_id=f"harness-{role_name}-{config.endpoint.endpoint_id}",
            display_name=f"Harness {role_name}",
            endpoints=[endpoint],
        )
        runtime = ModelPoolRuntime(pool)
        options = config.options()
        prompt = messages if isinstance(messages, _PlanningPrompt) else None
        conversation = [dict(item) for item in (prompt.instructions if prompt else messages)]
        if presentation is None and isinstance(tool_session, ModelToolSession):
            presentation = getattr(tool_session, "presentation", None)
        compact = False
        if tool_session is not None:
            capabilities = tool_session.capability_directory()
            projected = capabilities
            if (final_schema is not None and not self.read_only_planning
                    and isinstance(tool_session, ModelToolSession) and tool_session.registry.provider is not None):
                projected = planning_directory(capabilities)
                compact = projected is not capabilities
            directory = (
                "Authorized responsibility capability directory (not current legal instances):\n"
                + _directory_text(projected))
            if conversation and conversation[0].get("role") == "system":
                conversation[0]["content"] += "\n\n" + directory
            else:
                conversation.insert(0, {"role": "system", "content": directory})
        if final_schema is not None:
            final_schema = deepcopy(final_schema)
            if presentation is not None:
                final_schema = presentation.final_schema(final_schema)
            if (not self.read_only_planning and isinstance(tool_session, ModelToolSession)
                    and tool_session.registry.provider is not None):
                names = sorted(a['action_type'] for a in capabilities['actions'])
                tasks_schema = final_schema['properties']['tasks']
                if names:
                    tasks_schema['items']['properties']['action']['properties']['action_type']['enum'] = names
                else:
                    tasks_schema['maxItems'] = 0
            conversation.append({"role": "user", "content": (
                "After read-only discovery, return your final plan using finalize_plan. "
                "It only returns a proposed plan to validation; it does not execute game actions. "
                "Use the exact nested action schema. Keep explanations concise. "
                + ("For the player-facing economy summary, give the chosen slots and one evidenced build "
                   "reason or wait condition. For the military summary, give the chosen fleet and destination "
                   "or the wait condition, with the observed offer and path facts that explain it. "
                   "Use at most three short sentences. Avoid repeating inventories or unneeded forecasts. "
                   if explanation is None and budget is not None and role_name in {"economy_planner", "military_planner"} else "")
                + ("Every task is an unexecuted recommendation. Use descriptive action types; do not "
                   "claim live legality, execution, or use Native handles. " if self.read_only_planning else
                   "Every task is an instruction to execute its action when due. Prose such as 'wait', "
                   "'do not transact', 'candidate only', or priority=0 does not disable execution. "
                   "For a decision to wait, return tasks=[]; do not "
                   "encode evidence notes, alternatives or unrepresented conditions as executable tasks. ")
                +
                "Do not call other tools in the same response as finalize_plan."
                + ("\n" + explanation.guidance if explanation is not None else "")
            )})
        if prepare_task is not None:
            conversation.append({"role": "user", "content": (
                "Once you decide an independent immediate action using a current offer, call prepare_plan_task "
                "before collecting further optional evidence. For Economy, emit each decided research slot first. "
                "A ready node has a fixed node_id and cannot be amended in this turn. finalize_plan only needs "
                "additional tasks and the overall decision. Readiness asks Platform to revalidate; it is not a Post."
            )})
        invalid_results = 0
        correction_limit = max(0, min(int(max_corrections), 2))
        correction_pending = False
        recovery_query = False
        revised_grounding = False
        round_limit = max(1, min(int(max_rounds), 16))
        if tool_session is not None:
            conversation.append({"role": "user", "content": (
                f"This response has at most {round_limit - 1} read-only discovery rounds, "
                "followed by one reserved final-answer round within the same request budget. "
                "Batch independent queries in one request and reuse returned evidence. "
                "A repeated query returns a reference to its original result, not a refresh. "
                "Partial pages remain partial; follow their continuation when needed. "
                "Missing evidence is unknown, not proof that an action is illegal."
            )})
        if (not self.read_only_planning and isinstance(tool_session, ModelToolSession)
                and any(tool.name.endswith("__inspect_saved_action_candidates") for tool in tool_session.capabilities)):
            conversation.append({"role": "user", "content": (
                "For the action families that have saved candidates, start with the current Native quote for the "
                "action you prefer. You may batch queries for independent actions. Use saved candidates only "
                "if a particular saved fact would change your choice. If the requested action has no current "
                "offer, wait or ask for the missing evidence. Do not switch to a different action outside the "
                "request. Return a single preferred offer when asked for one."
            )})
        # The answer packet belongs to this observation. Keep it outside semantic
        # projection (S references) and reuse it across the discovery rounds.
        answer_packet = None
        if conversation_evidence is not None:
            answer_packet = {"role": "user", "content": conversation_evidence.instruction()
                + "\nDepartment answer evidence (S-references for answer_sentences only; "
                "evidence_basis still uses E-references):\n"
                + json.dumps(conversation_evidence.packet(), ensure_ascii=False)}
        if prompt:
            # Common discovery tools precede the role-specific policy and grants.
            conversation.insert(0, planning_discovery_message(prompt.scoped_tools) if compact else prompt.scoped_tools)
        prefix_size = len(conversation) + int(presentation is not None)
        if prompt:
            options = {**options, "stable_prefix_messages": prefix_size}
            conversation.extend(prompt.context)
        _round = 0
        query_refs = {}
        if budget is not None:
            limits = {**options, **(options.get("request_body_overrides") or {})}
            output_reserve = max(config.endpoint.max_output_tokens,
                                 int(limits.get("max_tokens") or limits.get("max_completion_tokens") or 0))
        while _round < round_limit or correction_pending:
            correcting = correction_pending
            if correcting:
                correction_pending = False
            else:
                _round += 1
            final_only = (correcting and not recovery_query) or (not correcting and tool_session is not None and _round == round_limit)
            def request(final):
                schemas = tool_session.schemas() if tool_session is not None and not final else None
                plan_schema = (candidate_plan_schema(final_schema, projected, tool_session.native_offers)
                               if compact else final_schema)
                if plan_schema is not None:
                    schemas = [*(schemas or []), {"type": "function", "function": {
                        "name": "finalize_plan", "description": "Return a proposed plan for validation, not execution.",
                        "parameters": plan_schema,
                    }}]
                if prepare_task is not None and not final and not correcting:
                    item_schema = {**plan_schema["properties"]["tasks"]["items"], "$defs": plan_schema["$defs"]}
                    schemas.append({"type": "function", "function": {"name": "prepare_plan_task",
                        "description": "Make one independently decided, currently quoted immediate node ready for revalidation.",
                        "parameters": item_schema}})
                if schemas:
                    schemas = _ordered_schemas(planning_schemas(schemas) if compact else schemas)
                if presentation is not None:
                    wire, schemas = presentation.request(conversation, schemas,
                        stable_prefix=prompt is not None or getattr(tool_session, "runtime_binding", None) is not None)
                else:
                    wire = list(conversation)
                if answer_packet is not None:
                    wire.insert(prefix_size, answer_packet)
                return wire, schemas

            def fit(wire, schemas):
                if not prompt:
                    return wire, None
                return fit_planning_request(endpoint, wire, schemas, options, role_name, _round,
                                            answer_packet=answer_packet)

            wire_messages, wire_schemas = request(final_only)
            wire_messages, pruning = fit(wire_messages, wire_schemas)
            message_cost = None
            use_final_instruction = final_only and not correcting
            if budget is not None and not final_only and tool_session is not None:
                message_cost = estimate_messages_tokens(wire_messages)
                cost = message_cost + estimate_text_tokens(json.dumps(wire_schemas))
                if budget.final_request(cost + output_reserve, reserved_requests):
                    final_only = use_final_instruction = True
            if use_final_instruction:
                conversation.append({"role": "user", "content": (
                    "The read-only discovery budget is now exhausted. No more queries will run. "
                    "Finalize now. Keep grounded decisions and leave unresolved work for the next review. "
                    "Use the evidence already returned and the "
                    "originally requested schema. State uncertainty or an honest wait reason "
                    "where evidence is missing; do not invent observations, actions or handles. "
                    + ("Use finalize_plan only; it proposes a plan, not execution."
                       if final_schema is not None else "Return one complete JSON object.")
                )})
                wire_messages, wire_schemas = request(True)
                wire_messages, pruning = fit(wire_messages, wire_schemas)
                message_cost = None
            if pruning and context_pruning is not None:
                context_pruning.append(pruning)
            if budget is not None:
                if message_cost is None:
                    message_cost = estimate_messages_tokens(wire_messages)
                cost = (message_cost + estimate_text_tokens(
                    json.dumps(wire_schemas, ensure_ascii=False, separators=(",", ":"))) + output_reserve)
                budget.admit(cost, reserved_requests)
            def complete(selected):
                self._record_call()
                return self.completion_fn(selected, wire_messages, request_options=options, tools=wire_schemas)

            try:
                raw = runtime.execute(complete, require_tools=bool(wire_schemas))
            except Exception as error:
                raise PlanningError(
                    f"{role_name}: {type(error).__name__}: {error}"
                ) from error
            if not isinstance(raw, dict):
                raise PlanningError(f"{role_name}: completion returned no object")
            if budget is not None:
                budget.settle(cost, raw.get("usage") or {})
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
                previous = str(raw.get("content") or "")
                try:
                    if final_calls:
                        if final_schema is None or len(calls) != 1:
                            raise PlanningError("finalize_plan must be enabled and the only tool call; no calls executed")
                        arguments = final_calls[0]["function"].get("arguments")
                        value = _json_object(arguments) if isinstance(arguments, str) else arguments
                        if not isinstance(value, dict):
                            raise PlanningError("finalize_plan arguments must be an object")
                    else:
                        value = parse_result(raw.get("content"))
                    previous = json.dumps(value, ensure_ascii=False)
                    if presentation is not None:
                        value = presentation.validate_result(value, require_basis=final_schema is not None)
                    issues = []
                    if (not self.read_only_planning and isinstance(tool_session, ModelToolSession)
                            and tool_session.registry.provider is not None):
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
                    if grounding_errors is not None and (errors := grounding_errors(value)):
                        if not revised_grounding and (budget is None or budget.requests_left > reserved_requests):
                            revised_grounding = True
                            correction_pending = True
                            recovery_query = False
                            conversation.extend([
                                {"role": "assistant", "content": json.dumps(value, ensure_ascii=False)},
                                {"role": "user", "content": (
                                    "Output grounding failed for these zero-based item indices: "
                                    + json.dumps(errors, ensure_ascii=False)
                                    + ". This is your one evidence correction. Return the complete revised output. "
                                    "Use exact current offers for Native tasks and observed IDs or matching rule keys "
                                    "for evidence. If necessary remove the item and explain the wait. Remaining invalid items "
                                    "will be marked ungrounded."
                                )},
                            ])
                            continue
                        mark_ungrounded(value, errors)
                    if validate_prepared is not None:
                        validate_prepared(value)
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
                    repair_schema = (
                        "Call finalize_plan with one complete plan object. Include every required field. "
                        + ("Keep an evidence_basis array with only supported ref/use pairs; "
                           "an empty array is valid if no evidence is cited. " if presentation is not None else "")
                        if final_schema is not None else ""
                    )
                    conversation.extend([
                        {"role": "assistant", "content": previous},
                        {"role": "user", "content": (
                            "Plan validation failed before any submission: " + str(error)
                            + ("\nInvalid instance evidence: never guess or edit an instance_id. One bounded read-only "
                               "query round is available in this correction, then return a complete corrected plan. "
                               "Fetch current instances through your authorized queries; if evidence cannot be "
                               "obtained, return tasks=[] with a wait reason. No operation is retried."
                               if recovery_query else "\nThis correction is final-answer-only; no additional discovery is authorized.")
                            + "\n" + repair_schema + "Use only authorized actions and evidenced parameters. "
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
                if budget is not None:
                    raise DepartmentBudgetExhausted("department_discovery_closed_before_valid_final_plan")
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
                    if name == "prepare_plan_task" and prepare_task is not None and not correcting:
                        result = prepare_task(arguments)
                    elif budget is None:
                        result = tool_session.handle(name, arguments)
                    else:
                        key = (name, json.dumps(arguments, sort_keys=True, ensure_ascii=False))
                        if key in query_refs:
                            result = {"success": True, "previous_result_ref": query_refs[key]}
                        else:
                            result = tool_session.handle(name, arguments)
                            if result.get("success") is not False:
                                ref = query_refs[key] = f"Q{len(query_refs) + 1}"
                                result = {**result, "result_ref": ref}
                                if explanation is not None:
                                    result = deepcopy(result)
                                    explanation.record(ref, name, arguments, result)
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
        read_only_planning: bool = False,
        rules_provider=None,
    ) -> None:
        self.config = config
        self.read_only_planning = read_only_planning
        self.invoker = RoleModelInvoker(completion_fn, read_only_planning=read_only_planning)
        self.contexts = context_assembler or ContextAssembler()
        self.tool_registry = tool_registry
        self.plan_preparer = plan_preparer
        self.evidence_store = evidence_store
        self.scientific_executor = scientific_executor
        self.rules_provider = rules_provider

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
            max_tool_schemas=self.config.max_tool_schemas,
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
    ) -> _PlanningPrompt:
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
        policy, responsibility, scoped_tools = (m for m in context.messages if m["role"] == "system")
        data = [m for m in context.messages if m["role"] != "system"]
        return _PlanningPrompt(scoped_tools, [policy, responsibility, stable_contract], data)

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
        department_reports: dict | None = None,
    ) -> PlanningOutcome:
        config = self.config.supreme
        if config is None:
            return PlanningOutcome(errors=["model_not_configured:supreme"])
        empire_name = (metadata or {}).get("english_name") or (metadata or {}).get("name")
        if not isinstance(empire_name, str) or empire_name.strip() in {"", str(observation.country_id)}:
            empire_name = f"empire identified by Country {observation.country_id}"
        leader_prompt = role_planning_prompt(
            "supreme_leader", self.config.expert_mode, config.system_prompt, empire_name=empire_name.strip()
        )
        grounding = (TurnGrounding(observation, AgentRole.SUPREME, self.rules_provider,
                                   read_only=self.read_only_planning) if self.rules_provider else None)
        saved = observation.snapshot_id and observation.state.get("source") == "save"
        rules = grounding.rules if saved and grounding else None
        if saved and (event_payload or {}).get("kind") == "player_message":
            question = str(event_payload.get("payload", {}).get("message", "")).strip()
            strategic = leader_observation(observation.state, baseline=baseline.baseline,
                                           game_date=observation.game_date, invalidated=baseline.stale_context_invalidated)
            return self._plan_leader_chat(config, leader_prompt, observation, rules, question,
                                          directive, compressed_history, metadata or {},
                                          strategic, department_reports or {})
        reply = LeaderReply(observation, rules) if saved else None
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
        if grounding:
            schema["claims"] = [ObservationClaim.model_json_schema()]
        if reply is not None:
            schema["player_reply"] = PLAYER_REPLY_SCHEMA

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
            department_reports=department_reports,
            extra_instruction=(
                "Perform a 3-5 year strategic review. Set durable priorities and "
                "department requests. A single EventChain may wake you only once.\n"
                + (CLAIM_GUIDANCE + "In the leader observation, an explicit Unknown message is an unknown "
                   "fact. Use JSON null for that value in the typed claims output. " if grounding else "")
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
                + ("\n" + reply.instruction(None) if reply is not None else "")
            ),
        )
        messages = self._messages(context, schema)

        def mark_claims(value, errors):
            claims = value.get("claims", [])
            value["ungrounded_claims"] = [{"index": i, "errors": issues} for i, issues in errors.items()]
            value["claims"] = [claim for i, claim in enumerate(claims) if i not in errors] if isinstance(claims, list) else []

        def validate_directive(value):
            if not str(value.get("strategy_summary") or "").strip():
                raise PlanningError("supreme: strategy_summary is required")
            if value.get("expert_consultation") is not None:
                request = ExpertConsultationRequest.model_validate(value["expert_consultation"])
                if not event_payload or any(getattr(request, k) != event_payload.get(k) for k in ("event_id", "event_chain_id")):
                    raise PlanningError("supreme: consultation requires the current event identity")
                value["expert_consultation"] = request.model_dump()

        before = self.invoker.calls
        pruning = []
        try:
            value = self.invoker.invoke(
                config,
                messages,
                role_name="supreme", context_pruning=pruning,
                tool_session=self._tool_session(observation, AgentRole.SUPREME),
                max_rounds=8,
                validate_result=validate_directive,
                grounding_errors=(lambda doc: grounding.claim_errors(doc.get("claims", []))) if grounding else None,
                mark_ungrounded=mark_claims,
            )
            presentation = PlayerLanguage(metadata, tools, state=observation.state)
            presentation.fields(value, "strategy_summary", "objectives", "event_chain_direction")
            if isinstance(value.get("department_requests"), dict):
                presentation.fields(value["department_requests"], "economy", "diplomacy", "military")
            if isinstance(value.get("expert_consultation"), dict):
                presentation.fields(value["expert_consultation"], "reason")
            player_message, player_text_audit = None, {}
            if reply is not None:
                player_message, player_text_audit = self._leader_player_reply(
                    config, reply, value.pop("player_reply", None),
                )
                value["strategy_summary"] = player_message
            return PlanningOutcome(
                context_pruning=pruning,
                leader_directive=value,
                player_message=player_message,
                player_text_audit=player_text_audit,
                model_calls=self.invoker.calls - before,
            )
        except Exception as error:  # noqa: BLE001 - role failure is reported
            return PlanningOutcome(
                context_pruning=pruning,
                errors=[str(error)],
                model_calls=self.invoker.calls - before,
            )

    def _plan_leader_chat(self, config, leader_prompt, observation, rules, question, directive, history, metadata,
                          strategic, department_reports):
        before = self.invoker.calls
        chat = LeaderChatEvidence(observation, rules, question, metadata.get("operator_directions", []),
                                  registry=self.tool_registry, strategic=strategic,
                                  department_reports=department_reports)
        language = chat.names.locale
        first_packet = chat.packet()
        shape = ('{"text":"one sentence","kind":"fact|judgment|unknown|proposal|acknowledgment|social",'
                 '"evidence_refs":["S3"]}')
        writer = (
            f"Write the answer to the player's actual message in {language}. Write it yourself in natural prose. "
            "Lead with the answer. When asked about priorities, state your priority and why before background. "
            "A five-year strategy needs a concrete direction as well as the situation. "
            "Keep it conversational without headings or bullets. Ask no stock follow-up. Use a short answer for a "
            "greeting or instruction. For substantive questions give the concrete facts and advice the question needs, "
            "especially fleet distribution, home assets and uncertainty when asked about defense. In a cross-department "
            "review give each requested department a distinct strategic priority. Aim for 4 to 7 "
            "sentences on substantive questions and keep unrelated details out. "
            "Return JSON Lines. Write each sentence as its own single-line JSON object: " + shape + ". "
            "No surrounding array, Markdown or trailing comma. End with one control line: "
            '{"direction":null,"queries":[]}. The platform joins the sentences. '
            "Cite the exact rows for every factual detail or subject, even inside a judgment. Cite all rows needed for counts "
            "across several entities as well as any completeness row. Use the names and metrics as shown in the evidence, "
            "and Arabic numbers for quantities. Write game dates and planning horizons in words or avoid exact horizons "
            "unless the player supplied one. Never show evidence IDs, internal keys, database fields, or object IDs. "
            "Use 'judgment' for scoped opinions and action priorities. Phrase them as advice or priorities. Explicitly name "
            "the evidence limits for safety or supply-sufficiency judgments. General invitations and hypothetical recommendations "
            "may be 'proposal'; keep their premises conditional. Use 'unknown' to say what current evidence cannot establish. "
            "For an explicit player order, confirm what you heard and what changes for the affected departments. "
            "Cite both the verbatim player order and the governance rules for its downstream effect. "
            "include direction={\"quote\": exact full player message,\"departments\":[\"economy\"|\"military\"|\"diplomacy\"]}. "
            "An inquiry, hypothetical or social message is not an instruction. Directing research priorities goes to Economy only. "
            "No commands, grants, operational decisions or claims of changes being executed. "
            "If a concrete detail is missing, optionally request up to two named pinned queries in queries=[{\"name\":...,\"arguments\":...}]. "
            "Always provide the answer already supported by the observation. Use the frozen rows for numerical claims. "
            "Use aggregate fleet, colony and contact rows for totals. Named examples only describe their own records. "
            "Zero observed negative balances does not establish that every tracked resource has a positive or known balance. "
            "For fleets, the displayed system groups are samples. Other located fleets exclude the displayed groups. "
            "Give department priorities for missing operational details. A department plan is a model recommendation. "
            "Only a verified intent state confirms an effect. Endpoint changes compare the two stated dates. "
            "Independent counts do not establish overlap. Saved event counts are not a live decision window."
        )
        facts = "Frozen, authorized observation evidence:\n" + json.dumps(
            first_packet, ensure_ascii=False, separators=(",", ":"))
        context = json.dumps({"operator_directive": directive, "previous_conversation": history,
                              "strategic_summary": metadata.get("previous_strategy", "")}, ensure_ascii=False)
        try:
            draft = self.invoker.invoke(config, [
                {"role": "system", "content": leader_prompt + "\n" + writer},
                {"role": "user", "content": facts + "\nAvailable pinned reads: " + json.dumps(chat.tool_catalog())
                 + "\nPrior context (not current facts): " + context
                 + "\nPlayer message: " + question},
            ], role_name="supreme_chat", max_rounds=1, max_corrections=0, parse_result=decode_draft)
        except PlanningError as error:
            return self._leader_chat_unavailable(chat, str(error), self.invoker.calls - before)
        supplied = draft.get("sentences")
        supplied = supplied[:9] if isinstance(supplied, list) else []
        checks = [chat.check_issue(item) for item in supplied]
        receipts = chat.run_queries(draft.get("queries"))
        if not supplied:
            return self._leader_chat_unavailable(chat, "supreme_chat:no_sentences", self.invoker.calls - before)
        reviewer = (
            f"You review a Supreme Leader chat draft against the fixed evidence below. Output in {language}. "
            "First identify the player's main question and what a useful direct answer would contain. Draft the "
            "verdicts with that in mind. If the central answer would disappear, include one scoped recommendation "
            "or directly evidenced answer in an additional sentence. "
            "Assess each complete sentence independently, including its real meaning when read with its surrounding sentences. "
            "Every factual clause must be entailed by its cited rows: exact entity, metric, time, sign, unit and scope. "
            "Use all rows taken together only where the sentence cites them. Check arithmetic, one-snapshot trend claims, "
            "cross-resource rankings, contact vs adjacency, and false causes. Empty research slots say nothing about "
            "research spending. A stockpile size without a demand benchmark cannot establish low reserves. "
            "Do not infer a known or positive balance from zero observed negative balances. "
            "A list of the largest fleet locations is a sample, and other located fleets exclude those in the list. "
            "Scoped personal risk or shortage judgments "
            "are valid when the observation and missing inputs are stated. A proposal or hypothetical is not a finding. "
            "Do not punish useful judgment just because certainty is unavailable. Keep good text verbatim. Rewrite only "
            "unsupported or mechanically rejected sentences, preserving the useful point and citing exact rows. "
            "Do not recast a precise fact as empty advice if the source has the relevant fact. "
            "Drop a sentence if its central factual proposition cannot be repaired. Keep practical recommendations when "
            "factual details are removed. Preserve a separate priority for each requested department in a multi-department "
            "review. Keep the same department when repairing a priority instead of duplicating another department. "
            "Replace unsupported operational details with relevant aggregate evidence where available. "
            "If the surviving answer misses the central question, add one directly responsive "
            "sentence with valid evidence or a clearly phrased recommendation. For an explicit order confirm direction only if the exact quoted player message is genuinely "
            "an instruction and the named departments are the right owners. A conditional or a question is not a standing order. "
            "No list formatting or IDs in prose. Return JSON Lines. One object per draft sentence, no array or trailing comma. "
            'Examples of separate lines: {"index":0,"action":"keep"} or '
            '{"index":1,"action":"replace","reason":"specific issue",'
            '"sentence":{"text":"replacement","kind":"fact","evidence_refs":["S3"]}}. '
            'Use {"index":2,"action":"drop","reason":"specific issue"} for an unrepairable sentence. '
            'End with {"confirm_direction":false} or true. Use a separate {"additional_sentence":{...}} line '
            "to finish the answer after removing unsupported material or integrate a new scoped query result. "
            "Cite any fact in the added sentence. For numerical claims use the initial observation rows, not query receipts. "
            "Keep reasons short."
        )
        review_input = {"question": question, "sentences": supplied, "platform_checks": checks,
                        "direction": draft.get("direction"), "query_receipts": receipts}
        try:
            reviewed = self.invoker.invoke(config, [
                {"role": "system", "content": reviewer},
                {"role": "user", "content": "Frozen observation evidence for this draft:\n"
                 + json.dumps(chat.review_packet(supplied, receipts), ensure_ascii=False, separators=(",", ":")) + "\n"
                 + json.dumps(review_input, ensure_ascii=False, separators=(",", ":"))},
            ], role_name="supreme_chat_review", max_rounds=1, max_corrections=0, parse_result=decode_review)
        except PlanningError as error:
            return self._leader_chat_unavailable(chat, str(error), self.invoker.calls - before)
        approved, audited, pending = {}, [], {}

        def accept_or_queue(item, status, audit, issue):
            index = audit["index"]
            if issue:
                pending[index] = {"index": index, "sentence": item, "check": issue,
                                  "review_reason": audit.get("review_reason")}
            else:
                approved[index] = item
                audit.update(status=status, evidence_refs=item["evidence_refs"])

        verdicts = reviewed.get("verdicts")
        for i, (item, initial) in enumerate(zip(supplied, checks, strict=True)):
            verdict = verdicts.get(str(i), {}) if isinstance(verdicts, dict) else {}
            action = verdict.get("action")
            audit = {"index": i, "status": "suppressed", "initial_check": initial["code"] if initial else None,
                     "review_reason": verdict.get("reason"), "evidence_refs": []}
            audited.append(audit)
            if action == "replace":
                replacement = verdict.get("sentence")
                issue = chat.check_issue(replacement, first_refs=first_packet)
                accept_or_queue(replacement if isinstance(replacement, dict) else item, "revised", audit, issue)
            elif action == "keep" or initial:
                accept_or_queue(item, "shown", audit, initial)
            else:
                audit["suppression_reason"] = "review_rejected" if action == "drop" else "review_verdict_missing"
        extra = reviewed.get("additional_sentences")
        if isinstance(extra, list):
            for item in extra[:2]:
                audit = {"index": len(audited), "status": "suppressed", "evidence_refs": []}
                audited.append(audit)
                issue = chat.check_issue(item, first_refs=first_packet)
                status = ("from_query" if not issue and any(ref in receipts for ref in item["evidence_refs"])
                          else "answer_addendum")
                accept_or_queue(item, status, audit, issue)
        if pending:
            self._repair_leader_chat(config, chat, language, question, facts, first_packet, pending, approved, audited)
        proposed = draft.get("direction")
        intended = proposed if reviewed.get("confirm_direction") is True and isinstance(proposed, dict) else {}
        depts = intended.get("departments")
        direction = None
        if (intended.get("quote") == question and isinstance(depts, list) and depts
                and all(isinstance(role, str) and role in ROLES for role in depts)):
            direction = {"text": question, "departments": list(dict.fromkeys(depts))}
        message = render_reviewed_chat(chat.names, sorted(approved.items()), audited)
        omissions = {"count": sum(row["status"] == "suppressed" for row in audited)}
        if omitted := omissions["count"]:
            notice = chat.names.choose(
                f"有 {omitted} 句未通过证据核查，已省略。详情见本条回复的审计记录。",
                f"{omitted} {'sentence was' if omitted == 1 else 'sentences were'} omitted because "
                f"{'it did' if omitted == 1 else 'they did'} not pass the evidence checks. See the reply audit for details.",
            )
            message += "\n\n" + notice
            omissions["notice"] = notice
        refs = dict.fromkeys(ref for item in approved.values() for ref in item["evidence_refs"])
        all_evidence = chat.packet()
        return PlanningOutcome(
            player_message=message, operator_direction=direction, model_calls=self.invoker.calls - before,
            player_text_audit={"mode": "free_text", "snapshot_id": observation.snapshot_id,
                               "game_date": observation.game_date, "sentences": audited, "queries": receipts,
                               "omissions": omissions,
                               "facts": {ref: all_evidence[ref] for ref in refs}},
        )

    def _repair_leader_chat(self, config, chat, language, question, facts, first_packet, pending, approved, audited):
        instruction = (
            f"Repair the listed Supreme Leader answer sentences in {language}. Work only with the frozen initial "
            "observation below. Each item has a failed check and may have a review reason. Fix both before returning it. "
            "Keep the same strategic priority, department, or answer where possible. If a fact cannot be supported, "
            "remove just that part and keep any useful recommendation as a clearly phrased judgment. For each remaining "
            "number or named entity use the exact observed value or name and cite its row. Include counts and totals only "
            "with the matching aggregate evidence. Use natural priority language, for example 'My priority is'. "
            "Avoid internal keys, evidence IDs in prose, unsupported forecasts and operational orders. Return one JSON "
            'line per repair: {"index":0,"sentence":{"text":"one sentence","kind":"fact|judgment|unknown|proposal|'
            'acknowledgment|social","evidence_refs":["S3"]}}. Do not replace other sentences or add any direction. '
            'If you cannot repair an item, return {"index":0,"sentence":null}.'
        )
        try:
            repaired = self.invoker.invoke(config, [
                {"role": "system", "content": instruction},
                {"role": "user", "content": facts + "\n" + json.dumps(
                    {"question": question, "rejected": list(pending.values())}, ensure_ascii=False, separators=(",", ":"))},
            ], role_name="supreme_chat_repair", max_rounds=1, max_corrections=0, parse_result=decode_repairs)
            failure = "repair_missing"
        except PlanningError:
            repaired, failure = {}, "repair_unavailable"
        for index in pending:
            audit = audited[index]
            item = repaired.get(index)
            issue = (chat.check_issue(item, first_refs=first_packet, first_only=True) if item is not None
                     else {"code": failure})
            audit["repair_attempted"] = True
            if issue:
                audit["suppression_reason"] = issue["code"]
                audit["repair_check"] = issue
            else:
                approved[index] = item
                audit.update(status="revised", evidence_refs=item["evidence_refs"])

    @staticmethod
    def _leader_chat_unavailable(chat, error, calls):
        return PlanningOutcome(
            player_message=chat.names.choose("这次回复未能完成核对。", "I could not finish checking this reply."),
            player_text_audit={"mode": "free_text", "snapshot_id": chat.observation.snapshot_id},
            errors=[error], model_calls=calls,
        )

    def _leader_player_reply(self, config, reply, raw):
        topic, focus_ref = reply.select(raw, review=True)
        supplied = raw.get("sentences") if isinstance(raw, dict) else None
        accepted, rejected, audit = {}, {}, {}
        if isinstance(supplied, list):
            for index, item in enumerate(supplied[:SENTENCE_LIMIT]):
                key = str(index)
                reason = reply.verify(item, topic, focus_ref)
                audit[key] = {"index": index, "status": "suppressed" if reason else "shown",
                              "initial_check": reason, "revision_requested": False}
                if reason:
                    rejected[key] = reason
                else:
                    accepted[key] = item
        if rejected:
            for key in rejected:
                audit[key]["revision_requested"] = True
            try:
                result = self.invoker.invoke(config, [
                    {"role": "system", "content": reply.instruction(None)},
                    {"role": "user", "content": (
                        "This is the one chance to repair rejected display sentences. The answer topic "
                        f"{topic!r} and focus {focus_ref!r} stay fixed. Return "
                        '{"sentences":{"index":{"text":"approved closing","evidence_refs":["reference"]}}}. '
                        "Omit sentences with insufficient evidence. Repair only these indices and reasons: "
                        + json.dumps(rejected, ensure_ascii=False)
                    )},
                ], role_name="supreme_reply_revision", max_rounds=1, max_corrections=0)
            except PlanningError:
                result = {}
            revisions = result.get("sentences")
            if isinstance(revisions, dict):
                for key in rejected:
                    if key in revisions and not reply.verify(revisions[key], topic, focus_ref):
                        accepted[key] = revisions[key]
                        audit[key]["status"] = "revised"
        ordered = [accepted[key] for key in audit if key in accepted]
        for key, item in accepted.items():
            audit[key]["evidence_refs"] = item["evidence_refs"]
        message, refs = reply.render(topic, focus_ref, ordered)
        return message, {"topic": topic, "focus_ref": focus_ref, "snapshot_id": reply.observation.snapshot_id,
                         "game_date": reply.observation.game_date, "facts": reply.proof(refs),
                         "sentences": list(audit.values()), "name_fallbacks": list(reply.names.name_audit.values())}

    def _player_intents(self, role_config, budget, explanation, items, outcome):
        accepted, failed, audit = {}, {}, {}
        for key, intent, ref, task in items:
            text, status = explanation.check(intent, ref, task)
            if text:
                accepted[key] = text
            elif intent is not None and explanation.intent_choices(task):
                failed[key] = (ref, task)
            audit[key] = {"item": key, "status": "suppressed" if intent is not None and not text else status,
                          "revision_requested": False,
                          "offer_ref": ref, "initial_check": status,
                          "evidence_refs": explanation.references(intent),
                          **({"facts": task["proof"]} if task else {})}
        if failed and budget.requests_left > 0:
            allowed = {key: {"reason": audit[key]["initial_check"], "reference": ref or "S0",
                             "allowed_phrases": explanation.intent_choices(task)}
                       for key, (ref, task) in failed.items()}
            try:
                corrected = self.invoker.invoke(role_config, [
                    {"role": "system", "content": explanation.guidance},
                    {"role": "user", "content": (
                        "Rewrite the rejected intent sentences once. The action plan is already locked. "
                        "Return one JSON object {\"intents\":{\"item\":{\"text\":\"...\","
                        "\"evidence_refs\":[\"...\"]}}}. Use the given item and reference. No facts or action edits. "
                        + json.dumps(allowed, ensure_ascii=False))},
                ], role_name=f"{explanation.role.value}_intent_revision", max_rounds=1, max_corrections=0, budget=budget)
            except DepartmentBudgetExhausted:
                corrected = None
            except (PlanningError, ValueError):
                corrected = {}
            if corrected is not None:
                revisions = corrected.get("intents")
                if not isinstance(revisions, dict):
                    revisions = {}
                for key, (ref, task) in failed.items():
                    text, status = explanation.check(revisions.get(key), ref, task)
                    audit[key]["revision_requested"] = True
                    audit[key]["revision_check"] = status
                    if text:
                        accepted[key] = text
                        audit[key]["status"] = "revised"
                        audit[key]["evidence_refs"] = explanation.references(revisions[key])
        for key in failed.keys() - accepted.keys():
            audit[key]["status"] = "suppressed"
        outcome.intent_audit = list(audit.values())
        return accepted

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
        system_instruction: str | None = None,
        user_message: str | None = None,
        event_payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
        model_guidance: dict[str, Any] | None = None,
        consultation_cycle: str | None = None,
        on_task_ready: Callable[[ReadyPlanTask], None] | None = None,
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
        presentation = PlayerLanguage(metadata, tools, state=observation.state if role == AgentRole.MILITARY else None)
        budget = DepartmentModelBudget(self.config.department_max_model_requests,
                                       self.config.department_max_model_tokens)
        before = self.invoker.calls
        outcome = PlanningOutcome()
        grounding = (TurnGrounding(observation, role, self.rules_provider, read_only=self.read_only_planning)
                     if self.rules_provider else None)
        military_binding = None
        diplomacy_binding = None
        if role == AgentRole.DIPLOMACY:
            from iag.harness.diplomacy_state import DiplomacyBinding

            diplomacy_binding = DiplomacyBinding(observation, (metadata or {}).get("political_context"), self.evidence_store)
        if role == AgentRole.MILITARY and self.config.military_observation_mode == 'strategic':
            from iag.harness.military_state import MilitaryBinding

            military_binding = MilitaryBinding(observation, movement_feedback, self.evidence_store)
            observation = military_binding.observation
        explanation = (PlayerExplanation(role, observation, grounding.rules if grounding else None)
                       if role in (AgentRole.ECONOMY, AgentRole.MILITARY) and observation.snapshot_id
                       and observation.state.get("source") in {
                           "save", "runtime_military_observation", "runtime_decision_observation"} else None)
        conversation = (DepartmentChatEvidence(observation, grounding.rules if grounding else None,
                                              user_message, metadata or {}) if user_message is not None else None)
        construction_instruction = economic_construction_instruction(
            self.config.max_construction_tasks_per_plan
        ) if role == AgentRole.ECONOMY else military_navigation_instruction() if role == AgentRole.MILITARY else ""
        if self.read_only_planning:
            construction_instruction = (
                "\nRead-only planning from a save: recommend steps the player could take, with dates "
                "and evidence. No live actions are available or checked, and no suggestions will be dispatched."
            )
        if grounding:
            construction_instruction += "\n" + CLAIM_GUIDANCE
            if self.read_only_planning:
                construction_instruction += ADVICE_GUIDANCE
                if role == AgentRole.ECONOMY:
                    construction_instruction += ECONOMY_ADVICE_GUIDANCE
        if system_instruction is not None:
            construction_instruction += "\nSystem planning instruction:\n" + system_instruction
        department_prompt = role_planning_prompt(role.value, self.config.expert_mode, role_config.system_prompt)
        user_directive = directive
        if user_message is not None:
            user_directive += f"\nPlayer message for this department:\n{user_message.strip()}"
        context = self.contexts.build(
            role=role,
            economic_observation_mode=self.config.economic_observation_mode,
            military_observation_mode=self.config.military_observation_mode,
            military_binding=military_binding,
            diplomacy_binding=diplomacy_binding,
            system_prompt=department_prompt,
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
                context_pruning=outcome.context_pruning,
                tool_session=department_session,
                max_rounds=self.config.department_max_model_requests - len(selected_experts) - 1,
                budget=budget,
                reserved_requests=len(selected_experts) + 1,
            ) if selected_experts else {}
            if department_session:
                presentation.use_diagnostics(department_session.evidence())
            presentation.fields(brief, "brief", "priorities", "constraints")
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
            expert_prompt = expert_planning_prompt(
                self.config.experts.index(expert), self.config.expert_mode, expert.system_prompt
            )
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
                    + json.dumps(correction_context(corrections), ensure_ascii=False, sort_keys=True)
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
                    context_pruning=outcome.context_pruning,
                    tool_session=expert_session,
                    max_rounds=1,
                    budget=budget,
                    reserved_requests=1,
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
            system_prompt=department_prompt,
            observation=observation,
            baseline=baseline,
            directive=user_directive,
            movement_feedback=movement_feedback,
            model_guidance=model_guidance,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            saved_building_candidates=(grounding.construction if grounding and self.read_only_planning
                                       and role == AgentRole.ECONOMY else None),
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
                "If no current action is justified, return tasks=[]; never fabricate an offer.\nObserved triggering event:\n"
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
                + "\nDepartment brief (model opinion, not verified rules):\n"
                + json.dumps(brief, ensure_ascii=False, sort_keys=True)
                + "\nActual read-only query evidence (not model claims or completed actions):\n"
                + json.dumps(observed, ensure_ascii=False, sort_keys=True)
                + "\nExpert proposals:\n"
                + json.dumps(proposals, ensure_ascii=False, sort_keys=True)
                + "\nCorrections:\n"
                + json.dumps(correction_context(corrections), ensure_ascii=False, sort_keys=True)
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
                        "action_type": ("descriptive recommendation type" if self.read_only_planning else
                                        "exact discovered writable action_type, never a domain or goal"),
                        "target_id": "string",
                        "arguments": {},
                        "priority": "integer 0..100",
                    },
                    "due": "YYYY.MM.DD or YYYY.MM.month_end or immediate",
                    "depends_on": ["existing node_id"],
                    "references": [{"kind": "type from schema", "value": "observed ID or rule key"}],
                    "claims": [{"kind": "claim kind", "subject_id": "integer or null", "value": "boolean or null",
                                "source": "exact observation source"}],
                }
            ],
        }
        plan_id = f"harness-{role.value}-{uuid.uuid4().hex}"
        published: dict[str, dict] = {}
        editable = plan_output_schema(saved_advice=bool(grounding and self.read_only_planning), role=role,
                                      player_explanation=explanation is not None)
        if conversation is not None:
            editable["properties"]["reply_kind"] = {
                "type": "string", "enum": ["decision", "query", "status", "clarification"],
                "description": "Decision for an order; other values are read-only replies with no tasks.",
            }
            plan_schema["reply_kind"] = "decision | query | status | clarification"
            editable["properties"]["answer_sentences"] = deepcopy(ANSWER_SCHEMA)
            plan_schema["answer_sentences"] = [{"text": "answer to the player", "kind": "fact", "evidence_refs": ["S2"]}]
        parse_task = model_task if explanation is not None else PlanTask.model_validate
        if explanation is not None:
            plan_schema = {key: value for key, value in plan_schema.items()
                           if key not in {"title", "objective", "strategy_summary"}}
            item_example = plan_schema["tasks"][0]
            item_example.pop("title")
            item_example.pop("objective")
            intent_example = {"text": "one supported sentence", "evidence_refs": ["Q1.1"]}
            item_example["player_intent"] = intent_example
            plan_schema["player_intent"] = intent_example

        def validate_plan(document, *, merge_ready=True):
            extra = set(document) - set(editable["properties"]) - {"title", "objective", "strategy_summary"}
            if extra:
                raise ValueError("Plan output has non-editable fields: " + ", ".join(sorted(extra)))
            reply_kind = document.get("reply_kind", "decision")
            if reply_kind not in {"decision", "query", "status", "clarification"}:
                raise ValueError("Choose decision, query, status or clarification.")
            if reply_kind != "decision" and (document.get("tasks") or published):
                raise ValueError("A query, status answer or clarification cannot contain executable tasks.")
            if conversation is not None and reply_kind != "decision":
                conversation.validate_shape(document.get("answer_sentences", []))
                return
            if merge_ready and published and isinstance(document.get("tasks"), list):
                new_tasks = []
                for item in document["tasks"]:
                    key = item.get("node_id") if isinstance(item, dict) else None
                    if key not in published:
                        new_tasks.append(item)
                    elif parse_task(item) != parse_task(published[key]):
                        raise ValueError(f"Ready node {key} is immutable; leave it out of finalize_plan.")
                document["tasks"] = [*deepcopy(list(published.values())), *new_tasks]
            if document.get("tasks") == [] and (explanation is not None or str(document.get("objective") or "").strip()):
                return
            raw_tasks = document.get("tasks", [])
            if role == AgentRole.ECONOMY:
                validate_construction_limit(document, self.config.max_construction_tasks_per_plan)
            if not isinstance(raw_tasks, list) or not raw_tasks:
                raise ValueError("A plan needs tasks or an explicit no-action objective")
            available = None
            if (not self.read_only_planning and self.tool_registry is not None
                    and self.tool_registry.provider is not None):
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
                    extra = set(item) - set(task_schema["properties"]) - {"title", "objective"}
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
                    tasks.append(parse_task(item))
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
                    StructuredPlan(plan_id="validation-only", title=str(document.get("title") or "Plan"),
                                              objective=str(document.get("objective") or "Plan"), role=role, tasks=tasks,
                                              strategy_summary=str(document.get("strategy_summary") or ""))
                except (ValueError, KeyError, OSError) as error:
                    problems.append(str(error))
            if problems:
                if unknown_actions:
                    if len(available) <= 8:
                        problems.append("Exact writable action_type values in this scope: " + json.dumps(sorted(available)))
                    problems.append("Use search_tools for plan-only argument schemas and read-only "
                                    "queries for current parameters. Do not rename a goal into a command.")
                raise ValueError("\n".join(problems[:12]) + (f"\n{len(problems)-12} further errors of the same plan; correct all tasks." if len(problems)>12 else ""))
        def validate_prepared(document):
            if self.plan_preparer is not None and document.get("tasks"):
                proposed = StructuredPlan(
                    plan_id="validation-only", title=str(document.get("title") or "Plan"),
                    objective=str(document.get("objective") or "Plan"), role=role,
                    tasks=[parse_task(item) for item in document["tasks"]],
                    strategy_summary=str(document.get("strategy_summary") or ""),
                )
                try:
                    self.plan_preparer(observation.session_id, observation.country_id, proposed)
                except (KeyError, OSError) as error:
                    raise ValueError(str(error)) from error

        final_tools = self._tool_session(observation, role, military_binding, diplomacy_binding)

        def grounding_errors(document):
            errors = grounding.task_errors(document) if grounding else {}
            if final_tools is not None and not self.read_only_planning:
                for index, reasons in final_tools.current_offer_errors(document).items():
                    errors.setdefault(index, []).extend(reasons)
            return errors

        def publish_task(arguments):
            document = {"title": "Ready decision", "objective": "Publish one independent decision",
                        "tasks": [*published.values(), arguments]}
            task = parse_task(arguments)
            if task.node_id in published:
                if task != parse_task(published[task.node_id]):
                    raise ValueError("A ready node may not be amended.")
                return {"success": True, "ready_node_id": task.node_id}
            today = GameDate.parse(observation.game_date)
            if task.depends_on or DueSpec.parse(task.due).resolve(today) != today:
                raise ValueError("Ready decisions must be independent and due today.")
            validate_plan(document, merge_ready=False)
            if errors := grounding_errors(document):
                raise ValueError(json.dumps(errors, ensure_ascii=False))
            action = task.action
            offer = final_tools.native_offers.get((action.action_type, action.arguments.get("instance_id")))
            if offer is None or offer.parameters is None:
                raise ValueError("A ready decision requires exact parameters from this turn's Native offer.")
            prepared_task = task.model_copy(update={
                "action": action.model_copy(update={"application_id": offer.application_id}),
            })
            if explanation is not None:
                prepared_task = explanation.render_task(prepared_task, explanation.facts(task, final_tools), None)
            on_task_ready(ReadyPlanTask(
                session_id=observation.session_id, country_id=observation.country_id, snapshot_id=observation.snapshot_id,
                game_date=observation.game_date, role=role, plan_id=plan_id, task=prepared_task,
                offer_parameters=deepcopy(offer.parameters),
            ))
            published[task.node_id] = deepcopy(arguments)
            return {"success": True, "ready_node_id": task.node_id, "state": "ready_for_revalidation"}

        try:
            department_plan = self.invoker.invoke(
                role_config,
                self._messages(plan_context, plan_schema),
                role_name=f"{role.value}_planner",
                context_pruning=outcome.context_pruning,
                tool_session=final_tools,
                max_rounds=max(1, budget.requests_left),
                budget=budget,
                validate_result=validate_plan,
                grounding_errors=grounding_errors,
                mark_ungrounded=mark_ungrounded_tasks,
                validate_prepared=validate_prepared,
                final_schema=editable,
                explanation=explanation,
                conversation_evidence=conversation,
                prepare_task=(publish_task if on_task_ready is not None and final_tools is not None
                              and not self.read_only_planning
                              and conversation is None else None),
            )
            # PlayerExplanation renders checked final text. Keep the legacy
            # name conversion for the other department paths before finalization.
            if explanation is None:
                if final_tools:
                    presentation.use_diagnostics(final_tools.evidence())
                presentation.fields(department_plan, "title", "objective", "strategy_summary")
                for task in department_plan.get("tasks", []):
                    presentation.fields(task, "title", "objective")
            outcome.reply_kind = department_plan.get("reply_kind", "decision") if conversation is not None else None
            if outcome.reply_kind in {"query", "status", "clarification"}:
                sentences = department_plan.get("answer_sentences", [])
                answer, sentence_audit = conversation.checked_answer(sentences)
                if answer:
                    answer += conversation.names.choose(" 本条回复未创建计划或提交游戏命令。",
                                                         " This reply created no plan or game command.")
                if not answer:
                    answer = conversation.identity_answer()
                    if explanation is not None:
                        answer += " " + explanation.conversation_facts(
                            outcome.reply_kind, tool_session=final_tools,
                            read_only=self.read_only_planning, movement_feedback=movement_feedback)
                    else:
                        answer += conversation.names.choose("本条没有创建计划或提交游戏命令。",
                                                            "This reply created no plan or game command.")
                outcome.no_action_reason = outcome.player_message = answer
                outcome.player_text_audit = {"mode": "department_conversation", "reply_kind": outcome.reply_kind,
                    "snapshot_id": observation.snapshot_id, "game_date": observation.game_date,
                    "sentences": sentence_audit, "facts": conversation.packet()}
            elif explanation is not None:
                tasks = [parse_task(item) for item in department_plan["tasks"]]
                task_facts = [explanation.facts(task, final_tools) for task in tasks]
                items = [(str(index), raw.get("player_intent"), *facts[2:]) for index, (raw, facts) in
                         enumerate(zip(department_plan["tasks"], task_facts, strict=True))]
                if not tasks:
                    items = [("wait", department_plan.get("player_intent"), None, None)]
                validated = self._player_intents(role_config, budget, explanation, items, outcome)
                if not tasks:
                    outcome.no_action_reason = explanation.with_intent(
                        explanation.wait_facts(tool_session=final_tools, read_only=self.read_only_planning),
                        validated.get("wait"))
                    outcome.player_message = outcome.no_action_reason
                else:
                    tasks = [explanation.render_task(task, facts, validated.get(str(index)))
                             for index, (task, facts) in enumerate(zip(tasks, task_facts, strict=True))]
                    context_facts = explanation.query_facts(include_empty=False) if role == AgentRole.ECONOMY and not any(
                        task.action.action_type == "build_building" for task in tasks) else []
                    message = "\n".join([*(task.objective for task in tasks), *context_facts])
                    outcome.player_message = message
                    title = explanation.choose("经济部计划", "Economy plan") if role == AgentRole.ECONOMY else (
                        explanation.choose("军事部计划", "Military plan"))
                    outcome.plan = StructuredPlan(plan_id=plan_id, title=title, role=role, tasks=tasks,
                        objective=message if len(message) <= 4_000 else title,
                        strategy_summary=message[:8_000] if len(message) > 4_000 else "")
            elif department_plan.get("tasks") == [] and str(department_plan.get("objective") or "").strip():
                outcome.no_action_reason = str(department_plan.get("strategy_summary") or department_plan["objective"])
            else:
                outcome.plan = StructuredPlan(
                    plan_id=plan_id,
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
        except Exception as error:  # A failed finalization does not undo independently validated decisions.
            if isinstance(error, DepartmentBudgetExhausted):
                outcome.no_action_reason = str(error)
            else:
                outcome.errors.append(f"department_planner: {type(error).__name__}: {error}")
            if published:
                tasks = [parse_task(item) for item in published.values()]
                if explanation is not None:
                    task_facts = [explanation.facts(task, final_tools) for task in tasks]
                    self._player_intents(role_config, budget, explanation, [
                        (str(index), None, *facts[2:]) for index, facts in enumerate(task_facts)
                    ], outcome)
                    tasks = [explanation.render_task(task, facts, None)
                             for task, facts in zip(tasks, task_facts, strict=True)]
                    outcome.player_message = "\n".join(task.objective for task in tasks)
                    title = (explanation.choose("经济部计划", "Economy plan") if role == AgentRole.ECONOMY else
                             explanation.choose("军事部计划", "Military plan"))
                    objective = (outcome.player_message if len(outcome.player_message) <= 4_000 else title)
                else:
                    title = f"{role.value} plan"
                    objective = outcome.no_action_reason or "Keep completed decisions and defer remaining work"
                outcome.plan = StructuredPlan(
                    plan_id=plan_id, title=title,
                    objective=objective,
                    role=role,
                    tasks=tasks,
                )
            elif explanation is not None and isinstance(error, DepartmentBudgetExhausted):
                if outcome.no_action_reason == "department_model_token_budget_exhausted":
                    outcome.player_message = explanation.choose(
                        "本轮剩余的模型词元预算不足，部门未能完成审议。请缩小任务范围后重试。",
                        "The department ran out of tokens for this review. Try again with a narrower request.")
                else:
                    outcome.player_message = explanation.choose(
                        "本轮模型请求次数已用完，部门未能完成审议。请在下一轮重试。",
                        "The department reached its request limit for this review. Try again next round.")
        finally:
            if explanation is not None:
                outcome.player_text_audit = {**explanation.audit(), **outcome.player_text_audit}
            evidence = observed + (final_tools.evidence() if final_tools is not None else [])
            outcome.tool_timings = [entry for session in (department_session, final_tools) if session is not None
                                    for entry in session.timings]
            from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS

            quote_actions = {"move_fleet", *(action for action, entry in PRODUCT_ACTIONS.items()
                                            if entry.desktop_quote_totals_pending)}
            outcome.query_evidence = _desktop_queries(evidence, quote_actions)
            outcome.department_observations = _desktop_observations(evidence, observation, role)
        outcome.model_calls = self.invoker.calls - before + expert_calls
        return outcome


def _desktop_queries(evidence, quote_actions):
    """Expose current quotes from both manual and automatic planning to the same desktop rows."""
    queries = []
    for item in evidence:
        result = item["result"]
        schema = result.get("schema")
        action = item["arguments"].get("action_type")
        if schema in {"construction_search.v1", "construction_search.v2"}:
            action = "build_building"
        elif action not in quote_actions:
            continue
        elif schema == "automatic_saved_targets.v1":
            quoted = [
                {"parameters": offer["parameters"], "parameter_sources": offer["current_quote"]["parameter_sources"]}
                for offer in result.get("instances", [])
                if "parameter_sources" in (offer.get("current_quote") or {})
            ]
            if not quoted:
                continue
            result = {**result, "instances": quoted}
        elif schema != "native_action_query.v1":
            continue
        queries.append(dict(result, action_type=action))
    return queries[-4:]

def _desktop_observations(evidence, observation, role):
    """Forward only the returned projection, never fetch extra facts for the UI."""
    records = []
    for entry in evidence:
        result = entry["result"]
        schema = result.get("schema")
        tool = entry.get("tool")
        if str(result.get("country_id", observation.country_id)) != str(observation.country_id):
            continue
        row = {"country_id": observation.country_id, "role": role.value,
               "snapshot_id": result.get("snapshot_id", observation.snapshot_id),
               "game_date": result.get("game_date", observation.game_date)}
        if role == AgentRole.DIPLOMACY and tool in {"etc__inspect_diplomatic_menu", "etc__inspect_player_topbar"}:
            menu = tool == "etc__inspect_diplomatic_menu"
            expected = "ogas.diplomatic_menu.v1" if menu else "ogas.player_topbar.v1"
            fields = ("target_country_id", "can_open", "reason_text", "items", "ignores_cost") if menu else (
                "notifications", "alerts")
            if schema == expected:
                records.append({**row, "schema": expected, **{key: result[key] for key in fields}})
            elif schema == "player_interface_unavailable":
                records.append({**row, "schema": expected, "status": "unavailable"})
        elif (role, schema) in {(AgentRole.ECONOMY, "economic_query.v1"),
                                 (AgentRole.MILITARY, "military_runtime_query.v1")}:
            for table in result.get("results", []):
                dataset = table.get("dataset")
                allowed = {"governance", "species_megastructures"} if role == AgentRole.ECONOMY else {"military.logistics"}
                if dataset in allowed:
                    records.append({**row, "schema": schema, **{key: table[key] for key in (
                        "dataset", "columns", "rows", "row_sources", "coverage", "groups", "group_by") if key in table}})
    return records
