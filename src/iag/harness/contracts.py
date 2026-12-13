"""Stable contracts for the persistent HIMA Agent Harness."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from enum import StrEnum
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from iag.infrastructure.llm.model_pool import ModelEndpoint

from .context_policy import PRODUCT_CONTEXT_DEFAULTS
from .governance import PRODUCT_GOVERNANCE_DEFAULTS, expert_qualification


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AgentRole(StrEnum):
    SUPREME = "supreme"
    ECONOMY = "economy"
    DIPLOMACY = "diplomacy"
    MILITARY = "military"


class PlanNodeState(StrEnum):
    SUGGESTED = "suggested"
    UNGROUNDED = "ungrounded"
    PLANNED = "planned"
    CLAIMED = "claimed"
    ACCEPTED = "accepted"
    VERIFIED = "verified"
    CONSUMED = "consumed"
    REJECTED = "rejected"
    FAILED = "failed"
    UNCERTAIN = "uncertain"
    CORRECTION_REQUIRED = "correction_required"
    CANCELLED = "cancelled"


class IntentState(StrEnum):
    PREPARED = "prepared"
    SUBMITTING = "submitting"
    ACCEPTED = "accepted"
    VERIFIED = "verified"
    CONSUMED = "consumed"
    REJECTED = "rejected"
    FAILED = "failed"
    UNCERTAIN = "uncertain"
    DEFERRED = "deferred"


class ModelRoleConfig(StrictModel):
    """One provider-neutral model assignment for a logical role."""

    endpoint: ModelEndpoint
    system_prompt: str = Field(default="", max_length=40_000)
    request_options: dict[str, Any] = Field(default_factory=dict)
    reasoning_effort: Literal["minimal", "low", "medium", "high"] = "low"

    def options(self) -> dict[str, Any]:
        options = dict(self.request_options)
        options["reasoning_effort"] = self.reasoning_effort
        return options


class ExpertModelConfig(StrictModel):
    """An independently addressed proposer. It makes no checkpoint claim."""

    expert_id: str = Field(min_length=1, max_length=80)
    endpoint: ModelEndpoint
    checkpoint_id: str | None = Field(default=None, max_length=240)
    system_prompt: str = Field(default="", max_length=40_000)
    request_options: dict[str, Any] = Field(default_factory=dict)
    reasoning_effort: Literal["minimal", "low", "medium", "high"] = "low"

    def options(self) -> dict[str, Any]:
        options = dict(self.request_options)
        options["reasoning_effort"] = self.reasoning_effort
        return options


class ExpertConsultationRequest(StrictModel):
    event_id: str = Field(min_length=1)
    event_chain_id: str = Field(min_length=1)
    department: Literal["economy", "military", "diplomacy"]
    count: StrictInt = Field(ge=0, le=2)
    reason: str = Field(min_length=1, max_length=2000)


class HarnessConfig(StrictModel):
    """Immutable-in-process role and cadence configuration."""

    supreme: ModelRoleConfig | None = None
    economy: ModelRoleConfig | None = None
    diplomacy: ModelRoleConfig | None = None
    military: ModelRoleConfig | None = None
    experts: list[ExpertModelConfig] = Field(default_factory=list, max_length=3)
    expert_mode: Literal["independently_addressed", "shared_checkpoint", "shared_model", "distinct_checkpoints"] = PRODUCT_GOVERNANCE_DEFAULTS["expert_mode"]
    leader_review_interval_years: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["leader_review_interval_years"], ge=3, le=5)
    diplomacy_interval_years: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["diplomacy_interval_years"], ge=1, le=5)
    department_review_interval_years: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["department_review_interval_years"], ge=1, le=5)
    leader_review_interval_months: int | None = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["leader_review_interval_months"], ge=1, le=60)
    diplomacy_interval_months: int | None = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["diplomacy_interval_months"], ge=1, le=60)
    department_review_interval_months: int | None = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["department_review_interval_months"], ge=1, le=60)
    max_department_reviews_per_tick: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["max_department_reviews_per_tick"], ge=1, le=3)
    max_construction_tasks_per_plan: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["max_construction_tasks_per_plan"], ge=0, le=16)
    department_max_model_requests: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["department_max_model_requests"], ge=4, le=16)
    department_max_model_tokens: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["department_max_model_tokens"], gt=0)
    context_rebase_max_delta_chars: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["context_rebase_max_delta_chars"], ge=1_000)
    economic_observation_mode: Literal["full", "summary", "summary_detail", "summary_query", "evidence_summary"] = PRODUCT_CONTEXT_DEFAULTS["economic_observation_mode"]
    military_observation_mode: Literal["full", "strategic"] = PRODUCT_CONTEXT_DEFAULTS["military_observation_mode"]
    compact_semantic_evidence: bool = PRODUCT_CONTEXT_DEFAULTS["compact_semantic_evidence"]
    max_experts_in_prompt: int = Field(default=PRODUCT_GOVERNANCE_DEFAULTS["max_experts_in_prompt"], ge=1, le=32)
    max_tool_schemas: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["max_tool_schemas"], ge=1, le=32)
    query_timeout_seconds: float = Field(default=PRODUCT_CONTEXT_DEFAULTS["query_timeout_seconds"], gt=0, le=10)
    query_memory_bytes: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["query_memory_bytes"], ge=1_000_000)
    query_max_suspensions: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["query_max_suspensions"], ge=1, le=256)
    query_max_output_chars: int = Field(default=PRODUCT_CONTEXT_DEFAULTS["query_max_output_chars"], ge=256, le=100_000)

    @model_validator(mode="after")
    def validate_independent_experts(self) -> HarnessConfig:
        expert_ids = [item.expert_id for item in self.experts]
        endpoint_ids = [item.endpoint.endpoint_id for item in self.experts]
        model_ids = [item.endpoint.model_id for item in self.experts]
        if len(set(expert_ids)) != len(expert_ids):
            raise ValueError("HIMA expert_id values must be unique.")
        if len(set(endpoint_ids)) != len(endpoint_ids):
            raise ValueError("Each HIMA expert needs a separate endpoint_id.")
        if self.expert_mode == "independently_addressed" and len(set(model_ids)) != len(model_ids):
            raise ValueError(
                "Each HIMA expert needs a separately configured model_id; "
                "one prompt repeated over three roles is not an expert ensemble."
            )
        if self.experts and self.expert_mode != "independently_addressed":
            checkpoints = [item.checkpoint_id for item in self.experts]
            if not all(checkpoints):
                raise ValueError("Explicit expert mode requires checkpoint provenance.")
            addresses = [(str(item.endpoint.base_url), item.endpoint.model) for item in self.experts]
            if self.expert_mode != "shared_model" and len(set(addresses)) != len(addresses):
                raise ValueError("Experts must address separate API instances.")
            if self.expert_mode == "shared_model" and (len(set(addresses)) != 1 or len(set(checkpoints)) != 1):
                raise ValueError("Shared-model lenses must identify one API model and checkpoint.")
            if self.expert_mode == "shared_checkpoint" and len(set(checkpoints)) != 1:
                raise ValueError("Shared-checkpoint adaptation must identify the same weights.")
            if self.expert_mode == "distinct_checkpoints" and len(set(checkpoints)) != len(checkpoints):
                raise ValueError("Distinct-checkpoint mode cannot use aliases of the same weights.")
        return self

    def expert_provenance(self) -> dict[str, Any]:
        return {
            "mode": self.expert_mode,
            "checkpoints": [item.checkpoint_id for item in self.experts],
            "api_models": [item.endpoint.model for item in self.experts],
            "original_hima_training_reproduced": False,
            "qualification": expert_qualification(self.expert_mode),
        }

    def role(self, role: AgentRole) -> ModelRoleConfig | None:
        if role == AgentRole.SUPREME:
            return self.supreme
        if role == AgentRole.ECONOMY:
            return self.economy
        if role == AgentRole.DIPLOMACY:
            return self.diplomacy
        if role == AgentRole.MILITARY:
            return self.military
        return None

    def review_months(self, role: AgentRole) -> int:
        if role == AgentRole.SUPREME:
            return self.leader_review_interval_months or self.leader_review_interval_years * 12
        if role == AgentRole.DIPLOMACY:
            return self.diplomacy_interval_months or self.diplomacy_interval_years * 12
        return self.department_review_interval_months or self.department_review_interval_years * 12

    def setup_errors(self) -> list[str]:
        """Return visible configuration diagnostics without blocking startup."""
        errors: list[str] = []
        for role in (
            AgentRole.SUPREME,
            AgentRole.ECONOMY,
            AgentRole.DIPLOMACY,
            AgentRole.MILITARY,
        ):
            role_config = self.role(role)
            if role_config is None:
                errors.append(f"model_not_configured:{role.value}")
            elif not role_config.endpoint.enabled:
                errors.append(f"model_endpoint_disabled:{role.value}")
            elif not role_config.endpoint.supports_tools:
                errors.append(f"model_endpoint_lacks_tool_loop:{role.value}")
            elif role_config.endpoint.provider not in {
                "chat_completions_compatible",
                "anthropic_messages_compatible",
            }:
                errors.append(f"model_endpoint_lacks_tool_protocol:{role.value}")
        for expert in self.experts:
            if not expert.endpoint.enabled:
                errors.append(
                    f"expert_endpoint_disabled:{expert.expert_id}"
                )
            elif not expert.endpoint.supports_tools:
                errors.append(
                    f"expert_endpoint_lacks_tool_loop:{expert.expert_id}"
                )
        return errors


class EmpireObservation(StrictModel):
    """A caller-supplied view that is already filtered for one empire."""

    schema_version: Literal["iag.harness.observation.v1"] = (
        "iag.harness.observation.v1"
    )
    session_id: str = Field(min_length=1, max_length=128)
    country_id: str = Field(min_length=1, max_length=128)
    world_id: str = Field(default="default", min_length=1, max_length=160)
    session_epoch: str = Field(default="stable", max_length=160)
    rules_revision: str = Field(default="vanilla", max_length=160)
    source_revision: int = Field(default=0, ge=0)
    timeline: str = Field(default="default", max_length=160)
    snapshot_id: str = Field(default="", max_length=240)
    game_date: str = Field(min_length=8, max_length=32)
    state: dict[str, Any] = Field(default_factory=dict)
    domains: dict[str, Any] = Field(default_factory=dict)
    visibility: Any = Field(default_factory=dict)
    errors: list[Any] = Field(default_factory=list)


class ToolDefinition(StrictModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=4_000)
    parameters: dict[str, Any] = Field(default_factory=dict)
    domain: str = Field(default="general", max_length=80)
    application_id: str | None = Field(default=None, max_length=96)
    tags: list[str] = Field(default_factory=list)
    read_only: bool = True
    # Target fields for discovery, never arguments for a callable write.
    native_target_fields: dict[str, str] | None = Field(default=None, exclude=True)

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters or {"type": "object", "properties": {}},
            },
        }


class ToolProvider(Protocol):
    def catalog(
        self,
        *,
        session_id: str,
        country_id: str,
    ) -> Sequence[ToolDefinition | Mapping[str, Any]]: ...

    def invoke(
        self,
        *,
        session_id: str,
        country_id: str,
        name: str,
        arguments: dict[str, Any],
    ) -> Mapping[str, Any]: ...


class SubmissionRequest(StrictModel):
    """The callback boundary shared with the native Execution Broker."""

    intent_id: str
    idempotency_key: str
    session_id: str
    country_id: str
    application_id: str
    role: AgentRole
    plan_id: str
    node_id: str
    action_type: str
    target_id: str = ""
    arguments: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=50, ge=0, le=100)


class SubmissionReceipt(StrictModel):
    accepted: bool
    verified: bool = False
    run_id: str | None = None
    error: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class VerificationResult(StrictModel):
    verified: bool = False
    # "consumed" is terminal without effect verification: the game consumed the
    # command, but the intended effect is unproven. It is neither verified nor
    # failed, and never grounds a corrective retry.
    state: Literal["pending", "verified", "failed", "consumed"] | None = None
    error: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)


class HarnessEvent(StrictModel):
    event_id: str = Field(min_length=1, max_length=160)
    event_chain_id: str = Field(min_length=1, max_length=160)
    kind: str = Field(min_length=1, max_length=120)
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    requires_leader: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)


class HarnessAction(StrictModel):
    action_type: str = Field(min_length=1, max_length=160)
    target_id: str = Field(default="", max_length=160)
    arguments: dict[str, Any] = Field(default_factory=dict)
    priority: int = Field(default=50, ge=0, le=100)
    application_id: str | None = Field(default=None, max_length=96)

    @model_validator(mode="after")
    def validate_owner(self):
        from iag.core.research_ownership import require_current_application

        require_current_application(self.application_id)
        return self


class PlanReference(StrictModel):
    kind: Literal["technology", "building", "district", "zone", "district_id", "zone_id",
                  "colony", "planet", "fleet", "system", "hyperlane"]
    value: StrictInt | str | tuple[StrictInt, StrictInt]


class ObservationClaim(StrictModel):
    kind: Literal["full_employment", "neighboring_country", "agreement_presence"]
    subject_id: StrictInt | None = None
    value: StrictBool | None
    source: str | None = Field(default=None, min_length=1, max_length=240)


class PlanTask(StrictModel):
    node_id: str = Field(min_length=1, max_length=120)
    title: str = Field(min_length=1, max_length=240)
    objective: str = Field(default="", max_length=2_000)
    action: HarnessAction
    due: str | None = None
    depends_on: list[str] = Field(default_factory=list, max_length=32)
    references: list[PlanReference] = Field(default_factory=list, max_length=32)
    claims: list[ObservationClaim] = Field(default_factory=list, max_length=16)
    state: PlanNodeState = PlanNodeState.PLANNED
    grounding_errors: list[str] = Field(default_factory=list)
    accepted_at: str | None = None
    verified_at: str | None = None
    failure: str | None = None


class ReadyPlanTask(StrictModel):
    """A department decision ready for Platform's current-state revalidation."""

    state: Literal["ready_for_revalidation"] = "ready_for_revalidation"
    session_id: str
    country_id: str
    snapshot_id: str
    game_date: str
    role: AgentRole
    plan_id: str
    task: PlanTask
    offer_parameters: dict[str, Any]


class StructuredPlan(StrictModel):
    plan_id: str = Field(min_length=1, max_length=160)
    title: str = Field(min_length=1, max_length=240)
    objective: str = Field(min_length=1, max_length=4_000)
    revision: int = Field(default=1, ge=1)
    role: AgentRole
    tasks: list[PlanTask] = Field(min_length=1, max_length=256)
    strategy_summary: str = Field(default="", max_length=8_000)

    @model_validator(mode="after")
    def validate_task_graph(self) -> StructuredPlan:
        ids = [task.node_id for task in self.tasks]
        if len(ids) != len(set(ids)):
            raise ValueError("Plan task node_id values must be unique.")
        known = set(ids)
        for task in self.tasks:
            if task.node_id in task.depends_on:
                raise ValueError("A plan task cannot depend on itself.")
            missing = set(task.depends_on) - known
            if missing:
                raise ValueError(f"Unknown task dependencies: {sorted(missing)}")
        return self


class Correction(StrictModel):
    correction_id: str
    session_id: str
    country_id: str
    role: AgentRole
    plan_id: str
    node_id: str
    observed: str
    expected: str
    evidence: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    status: Literal["pending", "consumed"] = "pending"


class TickResult(StrictModel):
    session_id: str
    country_id: str
    game_date: str
    submitted: list[dict[str, Any]] = Field(default_factory=list)
    verified: list[dict[str, Any]] = Field(default_factory=list)
    consumed: list[dict[str, Any]] = Field(default_factory=list)
    corrections: list[dict[str, Any]] = Field(default_factory=list)
    deferred: list[dict[str, Any]] = Field(default_factory=list)
    planned_roles: list[AgentRole] = Field(default_factory=list)
    role_responses: list[dict[str, Any]] = Field(default_factory=list)
    department_review_limits: dict[AgentRole, str] = Field(default_factory=dict)
    department_observations: list[dict[str, Any]] = Field(default_factory=list)
    query_results: list[dict[str, Any]] = Field(default_factory=list)
    context_pruning: list[dict[str, Any]] = Field(default_factory=list)
    tool_timings: list[dict[str, Any]] = Field(default_factory=list)
    model_calls: int = 0
    errors: list[str] = Field(default_factory=list)


APPLICATION_BY_ROLE: dict[AgentRole, str] = {
    AgentRole.ECONOMY: "economy_governance",
    AgentRole.MILITARY: "fleet_operations",
    AgentRole.SUPREME: "etc",
    AgentRole.DIPLOMACY: "etc",
}
