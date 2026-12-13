from __future__ import annotations

from typing import Any

from iag.military.broker import (
    CurrentMoveOffer,
    MovementPort,
    MoveQualification,
    NativeBrokerAdapter,
)
from iag.stellaris.execution.action_registry import MoveFleetTarget
from iag.stellaris.execution.broker import CandidateIdentity, PreparedAction

SNAPSHOT = "a" * 64


def synthetic_movement_port(executor) -> MovementPort:
    """Explicit test-only IsValid provider; never inferred from save callability."""

    def quote(world, *, fleet_id, destination_system_id, authority):
        target = MoveFleetTarget(
            fleet_id=fleet_id, destination_system_id=destination_system_id
        )
        source = NativeBrokerAdapter.source_snapshot(world)
        action = PreparedAction(
            request_id="synthetic-offer",
            action_intent_id="synthetic-offer",
            application_id="fleet_operations",
            action_type="move_fleet",
            target=target,
            candidate=CandidateIdentity.for_target(
                "explicit-test-current-offer", target
            ),
            source_snapshot=source,
            authority=authority,
        )
        offer = CurrentMoveOffer(
            "explicit-test-offer",
            source,
            action,
            authority,
            {"native_is_valid": True, "submitted": False, "test_double": True},
        )
        return MoveQualification("qualified", "explicit_test_native_verdict", offer)

    def submit(offer, *, request_id, intent_id):
        return executor(offer.action.model_copy(update={"request_id": request_id}))

    return MovementPort(quote, submit)


def system(
    system_id: int,
    neighbors: list[int],
    *,
    owned: bool = False,
) -> dict[str, Any]:
    return {
        "system_id": system_id,
        "display_name_hint": f"System {system_id}",
        "hyperlane_neighbors": neighbors,
        "owned_by_owner": owned,
    }


def fleet(
    fleet_id: int,
    system_id: int,
    power: float = 100.0,
    *,
    available: bool = True,
    in_transit: bool = False,
    target_system_id: int | None = None,
    ship_count: int = 10,
) -> dict[str, Any]:
    movement = {
        "current_system_id": system_id,
        "target_system_id": target_system_id,
        "state": "move_system" if in_transit else "move_idle",
    }
    return {
        "fleet_id": fleet_id,
        "display_name_hint": f"Fleet {fleet_id}",
        "ship_count": ship_count,
        "ship_class": "shipclass_military",
        "mobile": True,
        "valid_for_combat": True,
        "military_power": power,
        "availability": "AVAILABLE" if available else "BUSY",
        "callable_capabilities": {
            "move": available,
            "attack": available,
        },
        "movement": movement,
        "needs_repair": False,
    }


def observation(
    *,
    systems: list[dict[str, Any]] | None = None,
    fleets: list[dict[str, Any]] | None = None,
    controlled: list[int] | None = None,
    visibility: Any = "owned_country_and_observed_contacts",
    game_date: str = "2204.01.01",
    revision: int = 1,
) -> dict[str, Any]:
    systems = systems or [
        system(1, [2], owned=True),
        system(2, [1, 3]),
        system(3, [2], owned=True),
    ]
    fleets = fleets or [
        fleet(10, 1, 100),
        fleet(11, 1, 80),
        fleet(12, 1, 40),
    ]
    profile = {
        "schema": "iag.stellaris_fleet_state.v1",
        "owner_country_id": 0,
        "game_date": game_date,
        "fleets": fleets,
        "systems": systems,
        "hostile_targets": [],
        "blocked_hostile_targets": [],
    }
    value = {
        "session_id": "session-1",
        "country_id": 0,
        "game_date": game_date,
        "revision": revision,
        "timeline": 0,
        "snapshot_id": SNAPSHOT,
        "source": "save",
        "domains": {"military": profile},
        "visibility": visibility,
        "errors": {},
    }
    if controlled is not None:
        value["visibility_evidence"] = {"controlled_system_ids": controlled}
    return value


def plan_tree() -> dict[str, Any]:
    return observation(
        systems=[
            system(1, [2], owned=True),
            system(2, [1, 4]),
            system(3, [4], owned=True),
            system(4, [2, 3, 5]),
            system(5, [4], owned=True),
        ],
        fleets=[
            fleet(10, 1, 100),
            fleet(11, 1, 80),
            fleet(12, 1, 40),
        ],
    )


def intent(**overrides: Any) -> dict[str, Any]:
    value = {
        "operation_id": "op-1",
        "name": "Northern push",
        "start_system_id": 1,
        "endpoint_system_id": 4,
        "attack_line": [1, 2, 4],
        "flank_system_ids": [5],
        "required_power": 100,
        "flank_required_power": 40,
    }
    value.update(overrides)
    return value
