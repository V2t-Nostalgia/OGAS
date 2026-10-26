"""Production adapters from OGAS save state and platform observations."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from iag.stellaris.state.world_snapshot import WorldSnapshot

from .model import MilitaryWorldView


class SaveWorldAdapter:
    """Build a military world from the existing save-backed fleet profile.

    Hyperlane edges come only from FleetProfile systems. CampaignRoutePlanner
    context is attached when it can be built, but no coordinate-derived edge is
    ever synthesized.
    """

    @staticmethod
    def from_platform_observation(
        observation: Mapping[str, Any],
        *,
        country_id: int | None = None,
    ) -> MilitaryWorldView:
        return MilitaryWorldView.from_observation(observation, country_id=country_id)

    @staticmethod
    def from_fleet_profile(
        profile: Mapping[str, Any],
        *,
        session_id: str,
        country_id: int,
        snapshot_id: str,
        revision: int = 0,
        game_date: str | None = None,
        visibility: str = "save_fleet_profile",
        source: str = "fleet_profile",
    ) -> MilitaryWorldView:
        observation = {
            "session_id": session_id,
            "country_id": country_id,
            "game_date": game_date,
            "revision": revision,
            "snapshot_id": snapshot_id,
            "visibility": visibility,
            "source": source,
            "domains": {"military": profile},
            "errors": {},
        }
        return MilitaryWorldView.from_observation(observation)

    @classmethod
    def from_snapshot(
        cls,
        snapshot: WorldSnapshot,
        *,
        country_id: int,
        game_root: Path | None = None,
        controlled_system_ids: Iterable[int] | None = None,
        manual_fleet_ids: Iterable[int] = (),
        enemy_power_by_system: Mapping[int, float] | None = None,
        route_context: Mapping[str, Any] | None = None,
    ) -> MilitaryWorldView:
        profile = snapshot.fleet_profile(owner=country_id)
        identity = snapshot.identity
        session_id = str(identity.campaign_id or f"save-{identity.sha256[:16]}")
        context = dict(route_context or {})
        if not context:
            try:
                planner = snapshot.campaign_planner(
                    owner=country_id,
                    game_root=game_root,
                )
                context = {
                    "available": True,
                    "route_source": "CampaignRoutePlanner",
                    "allowed_system_ids": sorted(planner.allowed_systems),
                    "inhibitor_system_ids": sorted(planner.inhibitor_systems),
                }
            except Exception as error:  # noqa: BLE001 - optional enrichment retains its error evidence
                context = {
                    "available": False,
                    "route_source": "CampaignRoutePlanner",
                    "error": f"{type(error).__name__}: {error}",
                }
        observation: dict[str, Any] = {
            "session_id": session_id,
            "country_id": country_id,
            "game_date": profile.get("game_date"),
            "revision": int(identity.revision or 0),
            "timeline": 0,
            "snapshot_id": identity.sha256,
            "source": "world_snapshot",
            "visibility": "owned_country_and_observed_contacts",
            "domains": {"military": profile},
            "visibility_evidence": {
                "manual_fleet_ids": list(manual_fleet_ids),
            },
            "errors": {},
        }
        if controlled_system_ids is not None:
            observation["visibility_evidence"]["controlled_system_ids"] = list(
                controlled_system_ids
            )
        if enemy_power_by_system is not None:
            observation["visibility_evidence"]["enemy_power_by_system"] = dict(
                enemy_power_by_system
            )
        world = MilitaryWorldView.from_observation(observation)
        if context:
            world = MilitaryWorldView(
                session_id=world.session_id,
                country_id=world.country_id,
                game_date=world.game_date,
                revision=world.revision,
                snapshot_id=world.snapshot_id,
                graph=world.graph,
                fleets=world.fleets,
                controlled_systems=world.controlled_systems,
                enemy_power=world.enemy_power,
                unknown_enemy_systems=world.unknown_enemy_systems,
                manual_fleet_ids=world.manual_fleet_ids,
                visibility=world.visibility,
                source=world.source,
                timeline=world.timeline,
                campaign_route_context=context,
                warnings=world.warnings,
            )
        return world
