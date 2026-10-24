"""Deterministic research selection without an LLM call."""

from __future__ import annotations

import uuid
from typing import Any

from iag.harness.contracts import (
    AgentRole,
    HarnessAction,
    PlanTask,
    StructuredPlan,
)


def _candidate_id(candidate: dict[str, Any]) -> str:
    return str(
        candidate.get("technology_id")
        or candidate.get("key")
        or candidate.get("id")
        or ""
    ).strip()


def research_state(view: dict[str, Any]) -> dict[str, Any]:
    domains = view.get("domains")
    if isinstance(domains, dict) and isinstance(domains.get("research"), dict):
        return dict(domains["research"])
    value = view.get("research")
    return dict(value) if isinstance(value, dict) else {}


def select_research(
    state: dict[str, Any],
    priorities: list[str],
) -> tuple[str, str] | None:
    """Return (technology_id, area) with a stable total ordering."""
    current = str(
        state.get("current_technology_id")
        or state.get("current")
        or ""
    ).strip()
    if current:
        return None
    candidates: list[dict[str, Any]] = []
    fields = state.get("fields")
    if isinstance(fields, dict):
        for area in ("physics", "society", "engineering"):
            field = fields.get(area)
            if not isinstance(field, dict):
                continue
            field_current = field.get("current")
            if isinstance(field_current, dict) and str(
                field_current.get("technology_id") or ""
            ).strip():
                continue
            legal = field.get("legal_candidate_ids")
            if not isinstance(legal, list):
                continue
            for technology_id in legal:
                identity = str(technology_id or "").strip()
                if identity:
                    candidates.append(
                        {
                            "technology_id": identity,
                            "area": area,
                            "stored_research_points": field.get(
                                "stored_research_points", 0
                            ),
                        }
                    )
    if not candidates:
        raw_candidates = (
            state.get("available")
            or state.get("candidates")
            or state.get("options")
        )
        if isinstance(raw_candidates, list):
            candidates = [item for item in raw_candidates if isinstance(item, dict)]
    candidates = [item for item in candidates if _candidate_id(item)]
    if not candidates:
        return None
    priority_rank = {str(value).lower(): index for index, value in enumerate(priorities)}

    def key(item: dict[str, Any]) -> tuple[Any, ...]:
        identity = _candidate_id(item)
        lower = identity.lower()
        rank = priority_rank.get(lower)
        if rank is None:
            rank = min(
                (position for token, position in priority_rank.items() if token in lower),
                default=len(priority_rank) + 1,
            )
        try:
            tier = int(item.get("tier", 0) or 0)
        except (TypeError, ValueError):
            tier = 0
        try:
            weight = -float(item.get("weight", item.get("score", 0)) or 0)
        except (TypeError, ValueError):
            weight = 0.0
        area = str(item.get("area") or "").lower()
        area_order = {"physics": 0, "society": 1, "engineering": 2}.get(area, 3)
        return (rank, weight, tier, area_order, identity)

    chosen = min(candidates, key=key)
    area = str(chosen.get("area") or "physics").lower()
    if area not in {"physics", "society", "engineering"}:
        area = "physics"
    return _candidate_id(chosen), area


def deterministic_research_plan(
    view: dict[str, Any],
    *,
    priorities: list[str],
) -> StructuredPlan | None:
    state = research_state(view)
    chosen = select_research(state, priorities)
    if chosen is None:
        return None
    technology_id, area = chosen
    current = str(
        state.get("current_technology_id")
        or state.get("current")
        or ""
    ).strip()
    return StructuredPlan(
        plan_id=f"harness-research-{uuid.uuid4().hex}",
        title=f"Start {technology_id}",
        objective=(
            "Select the highest deterministic priority research candidate "
            "without a language-model call."
        ),
        role=AgentRole.RESEARCH,
        strategy_summary=f"deterministic_research:{technology_id}:{area}",
        tasks=[
            PlanTask(
                node_id=f"research-{technology_id}",
                title=f"Research {technology_id}",
                objective="Submit the deterministic research choice",
                due="immediate",
                action=HarnessAction(
                    action_type="start_research",
                    target_id=technology_id,
                    arguments={
                        "area": area,
                        "technology_id": technology_id,
                        "expected_current_technology_id": current or None,
                    },
                    priority=70,
                ),
            )
        ],
    )
