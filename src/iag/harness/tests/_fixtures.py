from __future__ import annotations

from typing import Any

from iag.harness.contracts import (
    EmpireObservation,
    ExpertModelConfig,
    HarnessConfig,
    ModelRoleConfig,
    ToolDefinition,
)
from iag.infrastructure.llm.model_pool import ModelEndpoint


class PoliticalPlanTools:
    """An explicit writable catalog for orchestration fixtures, not a live backend."""
    def catalog(self, **kwargs):
        return [ToolDefinition(name="diplomacy_action", domain="diplomacy", application_id="etc",
                               description="Fixture political operation", read_only=False)]

    def invoke(self, **kwargs):
        raise AssertionError("Write operations cannot be called as read tools")


def endpoint(name: str, *, supports_tools: bool = True) -> ModelEndpoint:
    return ModelEndpoint(
        endpoint_id=f"endpoint-{name}",
        display_name=name,
        model_id=f"model-{name}",
        model=f"provider-model-{name}",
        model_transport="openai_sdk",
        provider="chat_completions_compatible",
        base_url="https://example.test/v1",
        supports_reasoning=True,
        model_context_window_tokens=64_000,
        auth_mode="none",
        max_output_tokens=4_000,
        priority=0,
        enabled=True,
        supports_tools=supports_tools,
    )


def role(name: str, *, supports_tools: bool = True) -> ModelRoleConfig:
    return ModelRoleConfig(
        endpoint=endpoint(name, supports_tools=supports_tools),
        system_prompt=f"EDITABLE SYSTEM PROMPT FOR {name}",
    )


def full_config(**updates: Any) -> HarnessConfig:
    values: dict[str, Any] = {
        "economic_observation_mode": "full",
        "supreme": role("supreme"),
        "economy": role("economy"),
        "diplomacy": role("diplomacy"),
        "military": role("military"),
        "experts": [
            ExpertModelConfig(
                expert_id="alpha",
                endpoint=endpoint("expert-alpha"),
                system_prompt="EXPERT ALPHA",
            ),
            ExpertModelConfig(
                expert_id="beta",
                endpoint=endpoint("expert-beta"),
                system_prompt="EXPERT BETA",
            ),
            ExpertModelConfig(
                expert_id="gamma",
                endpoint=endpoint("expert-gamma"),
                system_prompt="EXPERT GAMMA",
            ),
        ],
    }
    values.update(updates)
    return HarnessConfig(**values)


def observation(
    *,
    session_id: str = "s",
    country_id: str = "c",
    game_date: str = "2200.01.01",
    revision: int = 1,
    timeline: str = "timeline-1",
    snapshot_id: str = "snapshot-1",
    domains: dict[str, Any] | None = None,
) -> EmpireObservation:
    return EmpireObservation(
        session_id=session_id,
        country_id=country_id,
        game_date=game_date,
        source_revision=revision,
        timeline=timeline,
        world_id=timeline,
        snapshot_id=snapshot_id,
        domains=domains or {},
        state={
            "session_id": session_id,
            "country_id": country_id,
            "game_date": game_date,
            "revision": revision,
            "timeline": timeline,
            "snapshot_id": snapshot_id,
            "domains": domains or {},
        },
    )
