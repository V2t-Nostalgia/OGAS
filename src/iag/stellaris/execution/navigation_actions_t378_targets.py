"""Navigation semantics; engine layouts and queue numbers remain private."""
from functools import lru_cache
from typing import Annotated, Literal
from pydantic import ConfigDict, Field, field_validator
from iag.core.contracts import FrozenContract

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
OrderId = Annotated[int, Field(ge=0, le=0x7FFFFFFF)]
Coordinate = Annotated[float, Field(allow_inf_nan=False)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]
AutomationKey = Annotated[str, Field(
    min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?$")]
Queue = Literal["replace", "first", "last"]
COMMANDS = {
    "move_fleet_to_coordinate": "fleet_fly_to_coordinates",
    "orbit_planet": "fleet_orbit_planet",
    "cancel_fleet_orders": "fleet_cancel_orders",
    "fleet_mia": "mia_command",
    "set_fleet_stance": "switch_fleet_stance_command",
    "set_space_fauna_growth_stance": "switch_space_fauna_growth_stance_command",
    "switch_fleet_mission": "switch_mission_command",
    "assist_detection": "assist_detection_command",
    "follow_fleet": "follow_command",
    "explore_bypass": "explore_bypass_command",
    "use_bypass": "use_bypass_command",
    "lock_bypass": "lock_bypass_command",
    "active_reconnaissance": "active_reconnaissance_command",
    "set_fleet_automation": "set_fleet_automation_default_command",
    "activate_cloaking": "activate_cloaking",
    "deactivate_cloaking": "deactivate_cloaking",
    "set_force_evasive_pathfinding": "set_force_evasive_pathfinding_command",
    "land_armies": "fleet_land_armies_command",
}
VARIANTS = {
    "cancel_fleet_orders": ("fleet_cancel_orders", "fleet_cancel_order"),
    "fleet_mia": ("mia_command", "fleet_combat_emergency_ftl_command"),
}


class NavigationTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


@lru_cache
def target_models(base=NavigationTarget):
    class NavigationFleetTargetT378(base):
        fleet_id: Ref

    class NavigationQueuedFleetTargetT378(NavigationFleetTargetT378):
        queue: Queue

    class MoveFleetToCoordinateTargetT378(NavigationQueuedFleetTargetT378):
        system_id: Ref
        x: Coordinate
        y: Coordinate

    class OrbitPlanetTargetT378(NavigationQueuedFleetTargetT378):
        planet_id: Ref

    class CancelFleetOrdersTargetT378(NavigationFleetTargetT378):
        # Explicitly all or the selected saved serial, never an ordinal.
        order_id: OrderId | None = None

    class FleetMiaTargetT378(NavigationFleetTargetT378):
        mode: Literal["ordinary", "combat_emergency"]

    class SetFleetStanceTargetT378(NavigationFleetTargetT378):
        stance: Literal["default", "aggressive", "evasive"]

    class SetSpaceFaunaGrowthStanceTargetT378(NavigationFleetTargetT378):
        stance: Literal["controlled", "excessive"]

    class SwitchFleetMissionTargetT378(NavigationFleetTargetT378):
        mission: Key

    class AssistDetectionTargetT378(NavigationQueuedFleetTargetT378):
        target_fleet_id: Ref

    class FollowFleetTargetT378(AssistDetectionTargetT378):
        attack: bool

    class ExploreBypassTargetT378(NavigationQueuedFleetTargetT378):
        bypass_id: Ref

    class UseBypassTargetT378(ExploreBypassTargetT378):
        destination_bypass_id: Ref

    class LockBypassTargetT378(ExploreBypassTargetT378):
        pass

    class ActiveReconnaissanceTargetT378(OrbitPlanetTargetT378):
        pass

    class SetFleetAutomationTargetT378(base):
        # This is the country's default for one native automation group,
        # not a per-fleet toggle. Keys replace the complete selected set.
        automation_group: Annotated[int, Field(ge=0, le=0x7FFFFFFF)]
        keys: Annotated[list[AutomationKey], Field(max_length=16)]

        @field_validator("keys")
        @classmethod
        def within_existing_text_envelope(cls, keys):
            if len(",".join(keys).encode("utf8")) > 512:
                raise ValueError("automation keys exceed existing Native text envelope")
            return keys

    class ActivateCloakingTargetT378(NavigationFleetTargetT378):
        pass

    class DeactivateCloakingTargetT378(NavigationFleetTargetT378):
        pass

    class SetForceEvasivePathfindingTargetT378(NavigationFleetTargetT378):
        enabled: bool

    class LandArmiesTargetT378(NavigationQueuedFleetTargetT378):
        colony_id: Ref

    return dict(zip(COMMANDS, (
        MoveFleetToCoordinateTargetT378, OrbitPlanetTargetT378, CancelFleetOrdersTargetT378,
        FleetMiaTargetT378, SetFleetStanceTargetT378, SetSpaceFaunaGrowthStanceTargetT378,
        SwitchFleetMissionTargetT378, AssistDetectionTargetT378, FollowFleetTargetT378,
        ExploreBypassTargetT378, UseBypassTargetT378, LockBypassTargetT378,
        ActiveReconnaissanceTargetT378, SetFleetAutomationTargetT378,
        ActivateCloakingTargetT378, DeactivateCloakingTargetT378,
        SetForceEvasivePathfindingTargetT378, LandArmiesTargetT378)))


def target_data(action, target):
    return target_models()[action].model_validate(target).model_dump(mode="json")


def command_for(action, target):
    if action == "cancel_fleet_orders" and target.get("order_id") is not None:
        return "fleet_cancel_order"
    if action == "fleet_mia" and target["mode"] == "combat_emergency":
        return "fleet_combat_emergency_ftl_command"
    return COMMANDS[action]


def descriptor_rows():
    labels = (
        "Move fleet to coordinate", "Orbit planet", "Cancel fleet orders", "Send fleet MIA",
        "Set fleet stance", "Set fauna growth stance", "Switch fleet mission", "Assist detection",
        "Follow fleet", "Explore bypass", "Use bypass", "Lock bypass", "Active reconnaissance",
        "Set default fleet automation", "Activate cloaking", "Deactivate cloaking",
        "Set force evasive pathfinding", "Land armies",
    )
    for (action, command), label in zip(COMMANDS.items(), labels):
        yield dict(
            action_type=action, role="military", command=command,
            native_commands=VARIANTS.get(action, ()), name_zh=label, name_en=label,
            description_zh=label+"；当前引用、队列模式及引擎资格；价格未知时保持未知。",
            description_en=label+" with current references, explicit queue semantics and Native eligibility.",
            semantic_model=target_models()[action].__name__,
            actor_field="country" if action in ("cancel_fleet_orders", "set_fleet_automation")
            else "navigation_t378.fleet",
            declared_risk="destructive_state_change" if action in ("cancel_fleet_orders", "land_armies") else "state_change",
            **{key: "iag.stellaris.execution.navigation_actions_t378:"+method for key, method in (
                ("parameters", "parameters"), ("candidate_source", "candidates"),
                ("binding_builder", "bindings"), ("effect_basis", "basis"),
                ("effect_reader", "read_effect"))})
