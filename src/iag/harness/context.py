"""Seven-layer context assembly with persistent baseline and explicit deltas."""

from __future__ import annotations

import json
from enum import IntEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.calendar import GameDate
from iag.harness.contracts import (
    APPLICATION_BY_ROLE,
    AgentRole,
    EmpireObservation,
    ToolDefinition,
)
from iag.harness.storage import HarnessStore


class ContextLayer(IntEnum):
    SYSTEM_PROMPT = 1
    BASIC_INFO_STRATEGY = 2
    ROLE_RESPONSIBILITY = 3
    SCOPED_TOOLS = 4
    MAIN_DIRECTIVE = 5
    COMPRESSED_HISTORY = 6
    CURRENT_CONTEXT = 7


class StateChange(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    kind: Literal["added", "removed", "changed"]
    before_present: bool
    before: Any = None
    after_present: bool
    after: Any = None


class BaselineResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    baseline: dict[str, Any]
    changes: list[StateChange] = Field(default_factory=list)
    recent_changes: list[StateChange] = Field(default_factory=list)
    stale_context_invalidated: bool = False
    invalidation_reason: str | None = None
    baseline_invalidation: str | None = None
    full_snapshot_required: bool = False
    baseline_cutoff: str | None = None


class ObservationMetadata(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    country_id: str
    world_id: str
    session_epoch: str
    rules_revision: str
    source_revision: int
    timeline: str
    snapshot_id: str
    game_date: str


def _escape(value: Any) -> str:
    return str(value).replace("~", "~0").replace("/", "~1")


_MISSING = object()


def state_changes(before: Any, after: Any) -> list[StateChange]:
    """Return value-preserving changes, including zero, null, and deletion."""
    changes: list[StateChange] = []

    def visit(left: Any, right: Any, path: str) -> None:
        if left is _MISSING and right is _MISSING:
            return
        if left is _MISSING:
            changes.append(
                StateChange(
                    path=path or "/",
                    kind="added",
                    before_present=False,
                    before=None,
                    after_present=True,
                    after=right,
                )
            )
            return
        if right is _MISSING:
            changes.append(
                StateChange(
                    path=path or "/",
                    kind="removed",
                    before_present=True,
                    before=left,
                    after_present=False,
                    after=None,
                )
            )
            return
        if isinstance(left, dict) and isinstance(right, dict):
            for key in sorted(set(left) | set(right), key=str):
                visit(
                    left.get(key, _MISSING),
                    right.get(key, _MISSING),
                    f"{path}/{_escape(key)}",
                )
            return
        if isinstance(left, list) and isinstance(right, list):
            maximum = max(len(left), len(right))
            for index in range(maximum):
                visit(
                    left[index] if index < len(left) else _MISSING,
                    right[index] if index < len(right) else _MISSING,
                    f"{path}/{index}",
                )
            return
        if type(left) is not type(right) or left != right:
            changes.append(
                StateChange(
                    path=path or "/",
                    kind="changed",
                    before_present=True,
                    before=left,
                    after_present=True,
                    after=right,
                )
            )

    visit(before, after, "")
    return changes


def normalize_observation(
    observation: EmpireObservation | dict[str, Any],
    *,
    session_id: str | None = None,
    country_id: str | None = None,
    game_date: str | None = None,
) -> EmpireObservation:
    """Accept the platform's visible mapping without coupling to its class."""
    if isinstance(observation, EmpireObservation):
        if session_id is not None and str(observation.session_id) != str(session_id):
            raise ValueError("Observation belongs to another session")
        if country_id is not None and str(observation.country_id) != str(country_id):
            raise ValueError("Observation belongs to another country")
        state = dict(observation.state)
        state.setdefault("session_id", observation.session_id)
        state.setdefault("country_id", observation.country_id)
        state.setdefault("game_date", observation.game_date)
        state.setdefault("revision", observation.source_revision)
        state.setdefault("timeline", observation.timeline)
        state.setdefault("snapshot_id", observation.snapshot_id)
        state.setdefault("domains", observation.domains)
        state.setdefault("visibility", observation.visibility)
        state.setdefault("errors", observation.errors)
        resolved_date = str(game_date or observation.game_date)
        GameDate.parse(resolved_date)
        return observation.model_copy(
            update={"state": state, "game_date": resolved_date},
            deep=True,
        )
    if not isinstance(observation, dict):
        raise TypeError("observation must be EmpireObservation or a visible mapping")
    expected_session = session_id or observation.get("session_id")
    expected_country = country_id or observation.get("country_id")
    if not expected_session or not expected_country:
        raise ValueError("session_id and country_id are required")
    if str(observation.get("session_id", expected_session)) != str(expected_session):
        raise ValueError("Observation belongs to another session")
    if str(observation.get("country_id", expected_country)) != str(expected_country):
        raise ValueError("Observation belongs to another country")
    timeline = str(
        observation.get("timeline")
        or observation.get("world_id")
        or "default"
    )
    reload_generation = (
        observation.get("reload_generation")
        or observation.get("session_epoch")
        or timeline
    )
    revision = observation.get("revision", observation.get("source_revision", 0))
    resolved_date = str(game_date or observation.get("game_date") or "")
    if not resolved_date:
        raise ValueError("Observation requires game_date")
    GameDate.parse(resolved_date)
    domains = observation.get("domains", {})
    visibility = observation.get("visibility", {})
    errors = observation.get("errors", [])
    return EmpireObservation(
        session_id=str(expected_session),
        country_id=str(expected_country),
        world_id=timeline,
        session_epoch=str(reload_generation),
        rules_revision=str(observation.get("rules_revision") or "vanilla"),
        source_revision=max(0, int(revision or 0)),
        timeline=timeline,
        snapshot_id=str(observation.get("snapshot_id") or ""),
        game_date=resolved_date,
        state=dict(observation),
        domains=dict(domains) if isinstance(domains, dict) else {},
        visibility=visibility,
        errors=list(errors) if isinstance(errors, list) else [errors],
    )


class ObservationContextEngine:
    """Maintain a full baseline and deterministic cumulative/recent deltas."""

    BASELINE_KEY = "context.baseline"
    LAST_KEY = "context.last_observation"
    OBSERVATION_COUNT_KEY = "context.observation_count"

    def __init__(self, store: HarnessStore, *, rebase_every: int = 100) -> None:
        self.store = store
        self.rebase_every = max(1, int(rebase_every))

    def observe(self, observation: EmpireObservation) -> BaselineResult:
        previous_baseline = self.store.baseline(
            observation.session_id,
            observation.country_id,
        )
        previous_last = self.store.get_state(
            observation.session_id,
            observation.country_id,
            self.LAST_KEY,
            None,
        )
        reasons: list[str] = []
        if previous_baseline is not None:
            if observation.world_id != previous_baseline["world_id"]:
                reasons.append("timeline_changed")
            if observation.session_epoch != previous_baseline["session_epoch"]:
                reasons.append("reload_generation_changed")
            if observation.rules_revision != previous_baseline["rules_revision"]:
                reasons.append("rules_revision_changed")
            try:
                if GameDate.parse(observation.game_date) < GameDate.parse(
                    previous_baseline["game_date"]
                ):
                    reasons.append("game_date_rewound")
            except ValueError:
                reasons.append("invalid_game_date")
            if observation.source_revision < int(previous_baseline["source_revision"]):
                reasons.append("source_revision_rewound")
        count = int(
            self.store.get_state(
                observation.session_id,
                observation.country_id,
                self.OBSERVATION_COUNT_KEY,
                0,
            )
            or 0
        )
        rebase = previous_baseline is not None and count >= self.rebase_every - 1
        invalidated = bool(reasons)
        baseline_state: dict[str, Any]
        cumulative: list[StateChange]
        recent: list[StateChange]
        if previous_baseline is None or invalidated or rebase:
            baseline_state = observation.state
            baseline = {
                "session_id": observation.session_id,
                "country_id": observation.country_id,
                "world_id": observation.world_id,
                "session_epoch": observation.session_epoch,
                "rules_revision": observation.rules_revision,
                "source_revision": observation.source_revision,
                "game_date": observation.game_date,
                "snapshot_id": observation.snapshot_id,
                "state": baseline_state,
            }
            self.store.save_baseline(baseline)
            cumulative = []
            recent = []
            if rebase and not reasons:
                reasons.append("scheduled_baseline_rebase")
            count = 0
        else:
            baseline = previous_baseline
            baseline_state = dict(previous_baseline["state"])
            cumulative = state_changes(baseline_state, observation.state)
            before_last = (
                previous_last.get("state", baseline_state)
                if isinstance(previous_last, dict)
                else baseline_state
            )
            recent = state_changes(before_last, observation.state)
            count += 1
        self.store.set_state(
            observation.session_id,
            observation.country_id,
            self.LAST_KEY,
            {
                "state": observation.state,
                "game_date": observation.game_date,
                "source_revision": observation.source_revision,
                "snapshot_id": observation.snapshot_id,
            },
        )
        self.store.set_state(
            observation.session_id,
            observation.country_id,
            self.OBSERVATION_COUNT_KEY,
            count + 1,
        )
        return BaselineResult(
            baseline=baseline,
            changes=cumulative,
            recent_changes=recent,
            stale_context_invalidated=invalidated,
            invalidation_reason=",".join(reasons) if reasons else None,
            baseline_invalidation=",".join(reasons) if reasons else None,
            full_snapshot_required=previous_baseline is None or invalidated or rebase,
            baseline_cutoff=baseline.get("game_date"),
        )


class ContextLayerValue(BaseModel):
    model_config = ConfigDict(extra="forbid")

    order: int
    name: str
    content: str


class ContextAssembly(BaseModel):
    model_config = ConfigDict(extra="forbid")

    layers: list[ContextLayerValue]
    messages: list[dict[str, Any]]


_ROLE_NAMES = {
    AgentRole.SUPREME: "Supreme Leader",
    AgentRole.ECONOMY: "Economy and Domestic Affairs Department",
    AgentRole.DIPLOMACY: "Diplomacy Department",
    AgentRole.MILITARY: "Military Department",
    AgentRole.RESEARCH: "Deterministic Research Department",
    AgentRole.COORDINATOR: "HIMA Strategic Coordinator",
}


class ContextAssembler:
    """Assemble the seven logical layers in their required order."""

    def build(
        self,
        *,
        role: AgentRole,
        system_prompt: str,
        observation: EmpireObservation,
        baseline: BaselineResult,
        directive: str,
        compressed_history: str,
        tools: list[ToolDefinition],
        extra_instruction: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> ContextAssembly:
        application_id = APPLICATION_BY_ROLE[role]
        basic = {
            "country_id": observation.country_id,
            "session_id": observation.session_id,
            "game_date": observation.game_date,
            "timeline": observation.timeline,
            "rules_revision": observation.rules_revision,
            "application_id": application_id,
            "visibility": observation.visibility,
            "observation_errors": observation.errors,
            "political_commitments": metadata or {},
        }
        scoped_tools = [
            {
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.parameters,
                "domain": tool.domain,
                "read_only": tool.read_only,
            }
            for tool in tools
        ]
        current = {
            "schema": "iag.harness.current_context.v1",
            "baseline": baseline.baseline,
            "changes_since_baseline": [
                change.model_dump(mode="json") for change in baseline.changes
            ],
            "recent_changes": [
                change.model_dump(mode="json") for change in baseline.recent_changes
            ],
            "delta_semantics": (
                "Baseline is the complete retained state. Apply changes_since_baseline "
                "to reconstruct current state. Zero and null are values; removed means "
                "the path is absent."
            ),
            "observation_meta": {
                "session_id": observation.session_id,
                "country_id": observation.country_id,
                "world_id": observation.world_id,
                "timeline": observation.timeline,
                "session_epoch": observation.session_epoch,
                "rules_revision": observation.rules_revision,
                "source_revision": observation.source_revision,
                "snapshot_id": observation.snapshot_id,
                "game_date": observation.game_date,
                "visibility": observation.visibility,
                "errors": observation.errors,
            },
            "extra_instruction": extra_instruction,
        }
        values = [
            ContextLayerValue(
                order=ContextLayer.SYSTEM_PROMPT,
                name="system_prompt",
                content=system_prompt.strip()
                or "You are a strategic Stellaris agent. Return only the requested JSON.",
            ),
            ContextLayerValue(
                order=ContextLayer.BASIC_INFO_STRATEGY,
                name="basic_info_and_strategy",
                content=json.dumps(basic, ensure_ascii=False, sort_keys=True),
            ),
            ContextLayerValue(
                order=ContextLayer.ROLE_RESPONSIBILITY,
                name="role_responsibility",
                content=(
                    f"Role: {_ROLE_NAMES[role]}. Application: {application_id}. "
                    "You see only this empire's visible observation. Do not infer "
                    "another empire's private state. Domain authority and action "
                    "legality are rechecked by the execution layer."
                ),
            ),
            ContextLayerValue(
                order=ContextLayer.SCOPED_TOOLS,
                name="scoped_tools",
                content=json.dumps(scoped_tools, ensure_ascii=False, sort_keys=True),
            ),
            ContextLayerValue(
                order=ContextLayer.MAIN_DIRECTIVE,
                name="main_model_directive",
                content=directive.strip() or "No additional directive.",
            ),
            ContextLayerValue(
                order=ContextLayer.COMPRESSED_HISTORY,
                name="compressed_previous_context",
                content=compressed_history.strip() or "No previous planning context.",
            ),
            ContextLayerValue(
                order=ContextLayer.CURRENT_CONTEXT,
                name="current_context",
                content=json.dumps(current, ensure_ascii=False, sort_keys=True),
            ),
        ]
        messages = [
            {
                "role": "system" if index < 4 else "user",
                "content": f"[LAYER {layer.order}: {layer.name}]\n{layer.content}",
            }
            for index, layer in enumerate(values)
        ]
        return ContextAssembly(layers=values, messages=messages)
