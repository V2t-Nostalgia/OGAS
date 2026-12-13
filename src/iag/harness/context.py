"""Seven-layer context assembly with persistent baseline and explicit deltas."""

from __future__ import annotations

import json
from copy import deepcopy
from enum import IntEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from iag.harness.calendar import GameDate
from iag.harness.context_policy import PRODUCT_CONTEXT_DEFAULTS, leader_observation
from iag.harness.contracts import (
    APPLICATION_BY_ROLE,
    AgentRole,
    EmpireObservation,
    ToolDefinition,
)
from iag.harness.economic_observation import (
    economic_projection,
    population_projection,
    research_projection,
)
from iag.harness.player_language import PlayerLanguage
from iag.harness.storage import HarnessStore
from iag.harness.tools import CORE_TOOLS, ROLE_DOMAINS, LazyToolRegistry


def compact_building_candidates(candidates: dict) -> dict:
    """Keep site eligibility separate from the building's shared rule evidence."""
    rules = {}
    zones = []
    for zone in candidates["zones"]:
        options = []
        for option in zone["options"]:
            key = option["building_key"]
            if key not in rules:
                rules[key] = {name: value for name, value in option.items()
                              if name not in {"building_key", "planet_remaining"} and value is not None}
            site = {"building_key": key}
            if option["planet_remaining"] is not None:
                site["planet_remaining"] = option["planet_remaining"]
            options.append(site)
        zones.append({**zone, "options": options})
    return {
        **candidates,
        "semantics": candidates["semantics"] + " Find building rule evidence in building_rules by building_key. "
                     "Only the buildings listed in a zone's options are candidates at that site. Omitted limits are unset.",
        "building_rules": rules,
        "zones": zones,
    }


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
    rebase_note: dict[str, Any] | None = None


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

_EVIDENCE_PRECEDENCE = (
    "Evidence precedence for this planning protocol: the Human Operator directive is the task. "
    "Model leader guidance, department briefs, expert proposals and prior summaries are fallible "
    "model-authored recommendations, never native game rules. A returned current native_valid "
    "instance has passed the native legality check for its exact parameters in the recorded state. "
    "Do not add an unobserved prerequisite and describe that offer as currently illegal. "
    "You may choose to defer a legal offer for strategic reasons, but distinguish that preference "
    "from a native rejection. Null completion_percentage or estimated_completion_date means unknown, "
    "not incomplete, complete or imminent; raw progress is not a percentage. "
    "Return your own plan using exact observed handles, or an honest no-action explanation. "
    "No specific action, target or strategy is required by this evidence clarification. "
    "Historical offers are not current authorization; execution revalidates current state and permissions."
)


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
        errors=list(errors) if isinstance(errors, list) else ([errors] if errors else []),
    )


class ObservationContextEngine:
    """Maintain a full baseline and deterministic cumulative/recent deltas."""

    BASELINE_KEY = "context.baseline"
    LAST_KEY = "context.last_observation"
    OBSERVATION_COUNT_KEY = "context.observation_count"

    def __init__(self, store: HarnessStore, *, rebase_every: int = 100) -> None:
        self.store = store
        self.rebase_every = max(1, int(rebase_every))

    def observe(
        self,
        observation: EmpireObservation,
        *,
        rebase_max_delta_chars: int = PRODUCT_CONTEXT_DEFAULTS["context_rebase_max_delta_chars"],
    ) -> BaselineResult:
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
        invalidated = bool(reasons)
        count_rebase = previous_baseline is not None and count >= self.rebase_every - 1
        volume_rebase = False
        probe: list[StateChange] | None = None
        if previous_baseline is not None and not invalidated and not count_rebase:
            probe = state_changes(dict(previous_baseline["state"]), observation.state)
            probe_chars = len(json.dumps(
                [change.model_dump(mode="json") for change in probe],
                ensure_ascii=False, separators=(",", ":"),
            ))
            volume_rebase = probe_chars > max(1, int(rebase_max_delta_chars))
        rebase = count_rebase or volume_rebase
        baseline_state: dict[str, Any]
        cumulative: list[StateChange]
        recent: list[StateChange]
        rebase_note: dict[str, Any] | None = None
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
                if count_rebase:
                    reasons.append("scheduled_baseline_rebase")
                if volume_rebase:
                    reasons.append("volume_baseline_rebase")
                omitted_probe = probe
                if omitted_probe is None:
                    omitted_probe = state_changes(dict(previous_baseline["state"]), observation.state)
                rebase_note = {
                    "reasons": [r for r in reasons if "baseline_rebase" in r],
                    "previous_baseline_game_date": previous_baseline["game_date"],
                    "omitted_cumulative_entries": len(omitted_probe),
                }
            count = 0
        else:
            baseline = previous_baseline
            baseline_state = dict(previous_baseline["state"])
            cumulative = probe if probe is not None else state_changes(baseline_state, observation.state)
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
            rebase_note=rebase_note,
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
}


class ContextAssembler:
    """Assemble the seven logical layers in their required order."""

    @staticmethod
    def responsibility_state(value: Any, role: AgentRole) -> Any:
        """Do not expose operational query pointers through save observations."""
        if isinstance(value, list):
            return [ContextAssembler.responsibility_state(item, role) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key in {'native_availability', 'callable_capabilities', 'player_events'}:
                continue
            if key == 'domains' and isinstance(item, dict) and role != AgentRole.SUPREME:
                item = {domain: state for domain, state in item.items() if domain in ROLE_DOMAINS[role]}
            result[key] = ContextAssembler.responsibility_state(item, role)
        return result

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
        model_guidance: dict[str, Any] | None = None,
        movement_feedback: dict[str, Any] | None = None,
        economic_observation_mode: Literal["full", "summary", "summary_detail", "summary_query", "evidence_summary"] = "full",
        military_observation_mode: Literal["full", "strategic"] = "full",
        military_binding: Any = None,
        diplomacy_binding: Any = None,
        saved_building_candidates: dict | None = None,
        department_reports: dict | None = None,
    ) -> ContextAssembly:
        application_id = APPLICATION_BY_ROLE[role]
        presentation = PlayerLanguage(metadata, state=observation.state if role == AgentRole.MILITARY else None)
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
            "model_leader_guidance": model_guidance or {},
            "evidence_semantics": (
                "Model guidance and historical summaries are model-authored recommendations, "
                "not Human Operator instructions or verified game facts. Reassess them against "
                "current_state and actual tool evidence. Unavailable OGAS integrations are "
                "not Stellaris gameplay prerequisites."
            ),
        }
        # Full correspondence belongs to the pinned diplomacy workspace, never a
        # shared metadata channel into every department's prompt.
        basic["political_commitments"] = {
            k: v for k, v in (metadata or {}).items()
            if k not in {"political_context", "player_language", "player_game_root"}
        }
        if role != AgentRole.DIPLOMACY:
            political = (metadata or {}).get("political_context", {})
            basic["political_commitments"]["political_obligations"] = {
                "evidence_class": "recorded_political_claims_not_native_rules",
                "commitments": political.get("commitments", []),
                "relations": political.get("relations", []),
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
            if LazyToolRegistry._allowed(role, tool)
            or (ROLE_DOMAINS[role] and tool in CORE_TOOLS)
        ]
        is_leader = role == AgentRole.SUPREME
        state = observation.state
        current = {
            "schema": "iag.harness.current_context.v2",
            "current_state": (
                leader_observation(state, baseline=baseline.baseline, game_date=observation.game_date,
                                   invalidated=baseline.stale_context_invalidated)
                if is_leader else research_projection(population_projection(self.responsibility_state(state, role)))
            ),
            # Keep the full baseline in storage; do not present two competing full states.
            "baseline": {
                key: value for key, value in baseline.baseline.items() if key != "state"
            },
            "baseline_state_retained_in_storage": True,
            "changes_since_baseline": [
                self.responsibility_state(change.model_dump(mode="json"), role)
                for change in (() if is_leader else baseline.changes)
                if self._visible_change(change.path, role)
            ],
            "recent_changes": [
                self.responsibility_state(change.model_dump(mode="json"), role)
                for change in (() if is_leader else baseline.recent_changes)
                if self._visible_change(change.path, role)
            ],
            "delta_semantics": (
                "current_state is the responsibility-scoped visible observation for observation_meta. "
                "Use it for current values; do not apply these deltas again. The baseline "
                "metadata and deltas are historical comparison evidence only. The full baseline "
                "remains in persistent storage. Zero and null are values; removed means absent. "
                "Unknown availability is not native rejection; use current authorized instance "
                "queries to establish legality when considering an action."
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
        if is_leader:
            current["department_reports"] = department_reports or {}
            current["delta_semantics"] = (
                "Read current_state for current strategic facts. Endpoint differences compare dated save "
                "observations and are not a time series. No comparable difference is shown when the baseline "
                "is unavailable. Independent aggregate counts do not establish an intersection. "
                "Save event records do not establish a live decision. "
                "Detailed observation and action records belong to the departments. "
                "Department reports summarize latest stored plans and their recorded intent states. "
                "Plan text is model-authored. Only verified intent states confirm an effect."
            )
        if role == AgentRole.MILITARY:
            current['movement_execution_feedback'] = movement_feedback or {}
        if not is_leader and isinstance(events := observation.state.get("player_events"), dict):
            from iag.stellaris.execution.player_event_choices import department_event_evidence

            current["player_event_evidence"] = department_event_evidence(events, role.value)
        csb_entries = current["changes_since_baseline"]
        rc_entries = current["recent_changes"]
        if csb_entries and rc_entries:
            rc_keys = {json.dumps(entry, sort_keys=True, ensure_ascii=False) for entry in rc_entries}
            retained = [entry for entry in csb_entries
                        if json.dumps(entry, sort_keys=True, ensure_ascii=False) not in rc_keys]
            overlap = len(csb_entries) - len(retained)
            if overlap:
                current["changes_since_baseline"] = retained
                current["recent_overlap_omitted_from_changes_since_baseline"] = overlap
                current["delta_semantics"] += (
                    f" {overlap} entries are identical in both windows and are shown only in "
                    "recent_changes; they belong to changes_since_baseline as well."
                )
        if baseline.rebase_note:
            note = baseline.rebase_note
            current["baseline_rebase"] = note
            reasons_text = "/".join(str(item).replace("_baseline_rebase", "") for item in note["reasons"])
            current["delta_semantics"] += (
                f" Baseline rebased ({reasons_text}) at this observation: earlier cumulative deltas "
                f"since {note['previous_baseline_game_date']} ({note['omitted_cumulative_entries']} entries) "
                "are omitted for volume; empty deltas do not mean nothing changed since the previous "
                "baseline date. Use current_state for current values and the query tools for details."
            )
        if economic_observation_mode not in {"full", "summary", "summary_detail", "summary_query", "evidence_summary"}:
            raise ValueError("Unknown economic observation mode")
        compact_economy = economic_observation_mode == "evidence_summary" and role == AgentRole.ECONOMY
        if not is_leader and economic_observation_mode in {"summary", "summary_detail", "summary_query", "evidence_summary"}:
            if compact_economy:
                from iag.harness.economic_evidence import evidence_projection

                current["current_state"] = evidence_projection(
                    current["current_state"], observation=observation,
                    baseline=baseline.baseline,
                    invalidated=baseline.stale_context_invalidated,
                    for_planning=True,
                )
            else:
                current["current_state"] = economic_projection(
                    current["current_state"], baseline=baseline.baseline,
                    game_date=observation.game_date,
                    invalidated=baseline.stale_context_invalidated,
                )
            # Container-valued deltas can carry the entire unprojected domain.
            for key in ("changes_since_baseline", "recent_changes"):
                current[key] = [change for change in current[key]
                                if not self._economic_delta(change["path"])]
            current["economic_projection"] = {
                "mode": economic_observation_mode, "raw_state_retained_in_storage": True,
                "evidence_snapshot_id": observation.snapshot_id,
                "omitted": "Full planet/technology details and raw economic/research deltas",
                "semantics": "Projected facts only; missing values are unknown. Trends compare retained baseline endpoints, not inferred monthly history.",
            }
        if military_observation_mode not in {"full", "strategic"}:
            raise ValueError("Unknown military observation mode")
        if saved_building_candidates is not None and role == AgentRole.ECONOMY:
            current["current_state"].get("domains", {}).get("economy", {})["saved_building_candidates"] = (
                compact_building_candidates(saved_building_candidates)
            )
        strategic = military_observation_mode == "strategic" and role in {AgentRole.MILITARY, AgentRole.SUPREME}
        if strategic:
            from iag.harness.military_state import (
                STRATEGIC_POLICY,
                sanitize,
                sanitize_text,
                strategic_view,
            )

            domain = current["current_state"].get("domains", {}).get("military")
            if not is_leader and isinstance(domain, dict):
                current["current_state"]["domains"]["military"] = (
                    deepcopy(military_binding.view) if military_binding is not None
                    else strategic_view(domain, observation.country_id)
                )
            # Changes to a container can repeat an entire raw military domain.
            # Preserve the full deltas in storage, expose only changed path/kind.
            for key in ("changes_since_baseline", "recent_changes"):
                current[key] = [
                    {"path": change["path"], "kind": change["kind"], "values": "query_pinned_current_state"}
                    if change["path"] in {"/", "/domains"} or change["path"].startswith("/domains/military")
                    else change for change in current[key]
                ]
            allowed = ROLE_DOMAINS[role] if role != AgentRole.SUPREME else None
            current["extra_instruction"] = sanitize_text(extra_instruction, observation.country_id, allowed)
            current = sanitize(current, observation.country_id, allowed_domains=allowed)
            basic = sanitize(basic, observation.country_id, allowed_domains=allowed)
            compressed_history = sanitize_text(compressed_history, observation.country_id, allowed)
            if military_binding is not None:
                current["runtime_state"] = military_binding.manifest()
            if role == AgentRole.MILITARY:
                system_prompt += "\n\n" + STRATEGIC_POLICY
        if diplomacy_binding is not None:
            from iag.harness.diplomacy_state import POLICY

            current["current_state"] = {"domains": {"diplomacy": deepcopy(diplomacy_binding.view)}}
            current["runtime_state"] = diplomacy_binding.manifest()
            for key in ("changes_since_baseline", "recent_changes"):
                current[key] = [{"path": change["path"], "kind": change["kind"],
                                 "values": "query_pinned_current_state"} for change in current[key]]
            system_prompt += "\n\n" + POLICY
        evidence_precedence = _EVIDENCE_PRECEDENCE
        if role == AgentRole.DIPLOMACY:
            evidence_precedence = evidence_precedence.replace(
                "Return your own plan using exact observed handles, or an honest no-action explanation. ",
                "Return your own political or Native plan, or an honest no-action explanation. "
                "Use observed Native handles only for Native game changes; political actions use "
                "their business contracts and scoped political record references. ",
            )
        if role == AgentRole.SUPREME:
            evidence_precedence = evidence_precedence.replace(
                "Return your own plan using exact observed handles, or an honest no-action explanation. ",
                "Return only the requested structured strategic directive, not an operational plan "
                "or action handles. Each department decides its own concrete operations. ",
            )
        if presentation.names:
            names = presentation.visible_names(json.dumps(current["current_state"], ensure_ascii=False))
            if names:
                current["localized_game_names"] = names
        values = [
            ContextLayerValue(
                order=ContextLayer.SYSTEM_PROMPT,
                name="system_prompt",
                content=(system_prompt if system_prompt.strip()
                         else "You are a strategic Stellaris agent. Return only the requested JSON.")
                        + "\n\n" + evidence_precedence
                        + presentation.instruction(),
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
                    f"Role: {_ROLE_NAMES[role]}. Default domain Application: {application_id}. "
                    "Individual action ownership comes from the current tool registry, "
                    "not this role label. Omit action.application_id and let the executor resolve it. "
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
                content=json.dumps(current, ensure_ascii=False, sort_keys=True,
                                   separators=(",", ":") if compact_economy else None),
            ),
        ]
        messages = [
            {
                # Model-authored strategy is data, even when stored beside
                # basic empire metadata. It must not acquire system authority.
                "role": "system" if layer.order in {
                    ContextLayer.SYSTEM_PROMPT, ContextLayer.ROLE_RESPONSIBILITY,
                    ContextLayer.SCOPED_TOOLS,
                } else "user",
                "content": f"[LAYER {layer.order}: {layer.name}]\n{layer.content}",
            }
            for layer in (sorted(values, key=lambda layer: (
                layer.order not in {ContextLayer.SYSTEM_PROMPT, ContextLayer.ROLE_RESPONSIBILITY, ContextLayer.SCOPED_TOOLS}, layer.order
            )) if strategic else values)
        ]
        return ContextAssembly(layers=values, messages=messages)

    @staticmethod
    def _economic_delta(path: str) -> bool:
        parts = path.replace('/', '.').strip('.').split('.')
        return parts in ([""], ["domains"]) or (
            len(parts) >= 2 and parts[0] == "domains" and parts[1] in {"economy", "research"}
        )

    @staticmethod
    def _visible_change(path: str, role: AgentRole) -> bool:
        parts = path.replace('/', '.').strip('.').split('.')
        if {'native_availability', 'callable_capabilities', 'player_events'} & set(parts):
            return False
        return (role == AgentRole.SUPREME or 'domains' not in parts
                or parts.index('domains') + 1 == len(parts)
                or parts[parts.index('domains') + 1] in ROLE_DOMAINS[role])
