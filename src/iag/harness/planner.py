"""HIMA proposer ensemble and provider-neutral role model calls."""

from __future__ import annotations

import json
import threading
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from iag.harness.context import BaselineResult, ContextAssembler
from iag.harness.contracts import (
    AgentRole,
    EmpireObservation,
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


@dataclass(slots=True)
class PlanningOutcome:
    plan: StructuredPlan | None = None
    leader_directive: dict[str, Any] | None = None
    errors: list[str] = field(default_factory=list)
    model_calls: int = 0
    expert_proposals: list[dict[str, Any]] = field(default_factory=list)
    department_brief: dict[str, Any] | None = None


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
        for _round in range(max(1, min(int(max_rounds), 16))):
            schemas = tool_session.schemas() if tool_session is not None else None
            try:
                raw = runtime.execute(
                    lambda endpoint, _schemas=schemas: self.completion_fn(
                        endpoint,
                        conversation,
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
            calls = raw.get("tool_calls")
            if not isinstance(calls, list) or not calls:
                return _json_object(raw.get("content"))
            if tool_session is None:
                raise PlanningError(f"{role_name}: model called tools without a scope")
            assistant: dict[str, Any] = {
                "role": "assistant",
                "content": str(raw.get("content") or ""),
                "tool_calls": calls,
            }
            for provider_content in ("responses_output", "anthropic_content"):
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
                    result = tool_session.handle(name, arguments)
                except Exception as error:  # noqa: BLE001 - surface to model
                    result = {
                        "success": False,
                        "error": f"{type(error).__name__}: {error}",
                    }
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
        raise PlanningError(f"{role_name}: tool round limit exceeded")


class HimaPlanningService:
    """Run independent experts followed by one coordinating planner."""

    def __init__(
        self,
        config: HarnessConfig,
        *,
        completion_fn: Callable[..., dict[str, Any]] = chat_completion_message,
        context_assembler: ContextAssembler | None = None,
        tool_registry: LazyToolRegistry | None = None,
    ) -> None:
        self.config = config
        self.invoker = RoleModelInvoker(completion_fn)
        self.contexts = context_assembler or ContextAssembler()
        self.tool_registry = tool_registry

    def _tool_session(
        self,
        observation: EmpireObservation,
        role: AgentRole,
    ) -> ModelToolSession | None:
        if self.tool_registry is None:
            return None
        return ModelToolSession(
            self.tool_registry,
            session_id=observation.session_id,
            country_id=observation.country_id,
            role=role,
            query_timeout_seconds=self.config.query_timeout_seconds,
            query_memory_bytes=self.config.query_memory_bytes,
            query_max_suspensions=self.config.query_max_suspensions,
            query_max_output_chars=self.config.query_max_output_chars,
        )

    @staticmethod
    def _messages(
        context: Any,
        output_schema: dict[str, Any],
    ) -> list[dict[str, Any]]:
        messages = list(context.messages)
        messages.append(
            {
                "role": "user",
                "content": (
                    "Return exactly one JSON object matching this schema. Do not "
                    "include Markdown or hidden reasoning.\n"
                    + json.dumps(output_schema, ensure_ascii=False, sort_keys=True)
                ),
            }
        )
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
        context = self.contexts.build(
            role=AgentRole.SUPREME,
            system_prompt=config.system_prompt,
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
        user_message: str = "",
        event_payload: dict[str, Any] | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> PlanningOutcome:
        if role not in {AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.MILITARY}:
            return PlanningOutcome(errors=[f"unsupported_department_role:{role.value}"])
        role_config = self.config.role(role)
        coordinator = self.config.coordinator
        errors = self.config.setup_errors()
        if role_config is None or coordinator is None or len(self.config.experts) != 3:
            return PlanningOutcome(errors=errors)
        before = self.invoker.calls
        outcome = PlanningOutcome()
        user_directive = directive
        if user_message.strip():
            user_directive += f"\nPlayer message for this department:\n{user_message.strip()}"
        context = self.contexts.build(
            role=role,
            system_prompt=role_config.system_prompt,
            observation=observation,
            baseline=baseline,
            directive=user_directive,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            extra_instruction=(
                "Form a concise department brief. Respect the visible observation "
                "and the main directive.\n"
                + json.dumps(event_payload or {}, ensure_ascii=False, sort_keys=True)
            ),
        )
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
                tool_session=self._tool_session(observation, role),
                max_rounds=8,
            )
            outcome.department_brief = brief
        except Exception as error:  # noqa: BLE001 - role failure is reported
            outcome.errors.append(str(error))
            outcome.model_calls = self.invoker.calls - before
            return outcome

        proposals: list[dict[str, Any]] = []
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
                    "application_id": "compiled owning Application when known",
                    "due": "YYYY.MM.DD or YYYY.MM.month_end or immediate",
                    "title": "string",
                }
            ],
            "reasoning_summary": "string",
        }
        for expert in self.config.experts:
            expert_prompt = expert.system_prompt or role_config.system_prompt
            expert_context = self.contexts.build(
                role=role,
                system_prompt=expert_prompt,
                observation=observation,
                baseline=baseline,
                directive=user_directive,
                compressed_history=compressed_history,
                tools=tools,
                metadata=metadata,
                extra_instruction=(
                    f"You are independent HIMA proposer {expert.expert_id}. Give "
                    "your own strategic proposal for this Stellaris department."
                    "\nDepartment brief:\n"
                    + json.dumps(brief, ensure_ascii=False, sort_keys=True)
                    + "\nExecution corrections:\n"
                    + json.dumps(corrections or [], ensure_ascii=False, sort_keys=True)
                    + "\nPlayer message:\n"
                    + (user_message or "(none)")
                ),
            )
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
                    tool_session=self._tool_session(observation, role),
                    max_rounds=8,
                )
                proposal["expert_id"] = expert.expert_id
                proposals.append(proposal)
            except Exception as error:  # noqa: BLE001 - incomplete ensemble
                outcome.errors.append(str(error))
        outcome.expert_proposals = proposals
        if len(proposals) != 3 or outcome.errors:
            outcome.errors.append(
                "hima_ensemble_incomplete: all three independent experts must respond"
            )
            outcome.model_calls = self.invoker.calls - before
            return outcome

        coordinator_context = self.contexts.build(
            role=role,
            system_prompt=coordinator.system_prompt,
            observation=observation,
            baseline=baseline,
            directive=user_directive,
            compressed_history=compressed_history,
            tools=tools,
            metadata=metadata,
            extra_instruction=(
                "Coordinate the independent expert proposals into one executable "
                "structured plan. Do not claim the experts are StarCraft-trained "
                "checkpoints. Preserve scheduled dates, dependencies, and explicit "
                "action arguments.\nDepartment brief:\n"
                + json.dumps(brief, ensure_ascii=False, sort_keys=True)
                + "\nExpert proposals:\n"
                + json.dumps(proposals, ensure_ascii=False, sort_keys=True)
                + "\nCorrections:\n"
                + json.dumps(corrections or [], ensure_ascii=False, sort_keys=True)
                + "\nPlayer message:\n"
                + (user_message or "(none)")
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
                        "action_type": "string",
                        "target_id": "string",
                        "arguments": {},
                        "priority": "integer 0..100",
                        "application_id": "compiled owning Application when known",
                    },
                    "due": "YYYY.MM.DD or YYYY.MM.month_end or immediate",
                    "depends_on": ["existing node_id"],
                }
            ],
        }
        try:
            coordinated = self.invoker.invoke(
                coordinator,
                self._messages(coordinator_context, plan_schema),
                role_name="hima_coordinator",
                tool_session=self._tool_session(observation, role),
                max_rounds=8,
            )
            plan = StructuredPlan(
                plan_id=f"harness-{role.value}-{uuid.uuid4().hex}",
                title=str(coordinated.get("title") or f"{role.value} plan"),
                objective=str(
                    coordinated.get("objective")
                    or brief.get("brief")
                    or f"Advance {role.value} priorities"
                ),
                role=role,
                strategy_summary=str(coordinated.get("strategy_summary") or ""),
                tasks=[PlanTask.model_validate(item) for item in coordinated.get("tasks", [])],
            )
            outcome.plan = plan
        except Exception as error:  # noqa: BLE001 - validation failure is visible
            outcome.errors.append(f"coordinator: {type(error).__name__}: {error}")
        outcome.model_calls = self.invoker.calls - before
        return outcome
