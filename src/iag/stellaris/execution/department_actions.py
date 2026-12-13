"""Department contracts for the 4.6 action tranche awaiting Windows witnesses.

The table describes ownership and semantic request fields. Edition support,
runtime validation and per-action authorization remain separate.
"""
from dataclasses import dataclass
from .leader_actions import LEADER_ACTIONS

from .action_registry import (
    BuildColonyShipTarget, BuildShipTarget, UpgradeBuildingTarget, UpgradeStarbaseTarget,
    VerificationState, builtin_action_registry,
)
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .expansion_contracts import EXPANSION_ACTIONS
from iag.stellaris.state.department_action_facts import owned_colony_planet


@dataclass(frozen=True)
class DepartmentAction:
    role: str
    label: str

    @property
    def application(self) -> str:
        return {"economy": "economy_governance", "military": "fleet_operations", "diplomacy": "etc"}[self.role]


WILLPOWER_ACTIONS = {
    "adopt_ideology": DepartmentAction("diplomacy", "Adopt one locally detected ideology"),
    "abandon_ideology": DepartmentAction("diplomacy", "Abandon the adopted ideology"),
    "select_ideology_tenet": DepartmentAction("diplomacy", "Select one saved pending tenet"),
    "reroll_ideology_tenets": DepartmentAction("diplomacy", "Reroll saved pending tenets in one tier"),
    "build_galactic_hall": DepartmentAction("economy", "Build a Galactic Hall at an owned site"),
    "build_galactic_hall_module": DepartmentAction("economy", "Install one module in an owned Galactic Hall"),
    "build_arkship_galactic_hall": DepartmentAction("economy", "Install a Galactic Hall module on an owned Arkship"),
    "order_cultural_envoy_conversion": DepartmentAction("diplomacy", "Direct an owned cultural envoy to convert a colony"),
}

# The semantic action and its Linux evidence predate this Windows adapter.
WINDOWS_EVENT_ACTIONS = {"select_event_option": VerificationState.BUILD_VALIDATION_PENDING}
WINDOWS_UPGRADE_ACTIONS = dict.fromkeys(
    ("upgrade_building", "upgrade_starbase"), VerificationState.BUILD_VALIDATION_PENDING
)
WINDOWS_SHIP_ACTIONS = dict.fromkeys(
    ("build_ship", "build_colony_ship"), VerificationState.BUILD_VALIDATION_PENDING
)

WINDOWS_BREADTH_ACTIONS = dict.fromkeys(
    ("colonize_with_existing_ship", "activate_tradition", "market_buy_resource",
     "market_sell_resource", "enact_planet_decision", "merge_fleets"),
    VerificationState.BUILD_VALIDATION_PENDING,
)


from .product_actions import department_actions

DEPARTMENT_ACTIONS = {
    **{action: DepartmentAction(entry.role, entry.description_en) for action, entry in department_actions().items()},
    **WILLPOWER_ACTIONS,
    "select_event_option": DepartmentAction("diplomacy", "Choose an available current player-event option using an exact native offer."),
    "enable_edict": DepartmentAction("economy", "Enable one empire edict"),
    "set_empire_policy": DepartmentAction("economy", "Select one empire policy option"),
    "disband_fleet": DepartmentAction("military", "Disband one controlled military fleet"),
}


def windows_expansion_bindings(action, target, station_classes):
    """Translate the staged system intent using the selected SDK's station enum."""
    description = EXPANSION_ACTIONS[action]
    order = builtin_action_registry().get(action).validate_target(target)
    result = [
        NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=order.fleet_id),
        NativeProbeBinding(field="galactic_object", storage_kind="ref", reference_type="CGalacticObject",
                           value=order.system_id),
        NativeProbeBinding(field="queue", storage_kind="bool", reference_type="", value=0),
        NativeProbeBinding(field="queue_to_front", storage_kind="bool", reference_type="", value=0),
    ]
    if description.station_class is not None:
        value = station_classes.get(description.station_class)
        if type(value) is not int or not 0 <= value < 256:
            raise ValueError("The selected SDK does not resolve the requested station class.")
        result.append(NativeProbeBinding(field="class", storage_kind="u8", reference_type="", value=value))
    return tuple(result)


def department_parameters(action: str) -> tuple[NativeRuntimeParameter, ...]:
    spec = builtin_action_registry().get(action)
    properties = spec.target_model.model_json_schema()["properties"]
    result = []
    for name, schema in properties.items():
        if "anyOf" in schema:
            schema = next(variant for variant in schema["anyOf"] if variant["type"] != "null")
        if schema["type"] == "string":
            maximum_length = schema.get("maxLength")
            if maximum_length is None:
                values = schema["enum"] if "enum" in schema else [schema["const"]]
                maximum_length = max(len(value) for value in values)
            parameter = {"type": "string", "maximum_length": maximum_length}
        elif schema["type"] == "boolean":
            parameter = {"type": "boolean"}
        else:
            maximum = schema.get("maximum", schema.get("exclusiveMaximum", 0xFFFFFFFF) - 1)
            if action == "build_ship" and name == "quantity":
                maximum = 1
            parameter = {"type": "int32" if name == "lots" else "uint64" if maximum > 0xFFFFFFFF else "uint32",
                         "minimum": schema["minimum"], "maximum": maximum}
        from .product_actions import PRODUCT_ACTIONS
        entry = PRODUCT_ACTIONS.get(action)
        required = entry is None or name not in entry.optional_parameters
        result.append(NativeRuntimeParameter(name=name, description=name, required=required, **parameter))
    return tuple(sorted(result, key=lambda parameter: not parameter.required))


def windows_upgrade_bindings(action, target):
    """Map the validated department target to T-114's producer and expected queue."""
    if action == "upgrade_starbase":
        upgrade = UpgradeStarbaseTarget.model_validate(target)
        buildable = f"starbase_upgrade.{upgrade.starbase_id}.{upgrade.target_level}"
    elif action == "upgrade_building":
        upgrade = UpgradeBuildingTarget.model_validate(target)
        buildable = (f"building_upgrade.{upgrade.colony_id}.{upgrade.zone_id}."
                     f"{upgrade.building_object_id}.{upgrade.target_building_id}")
    else:
        raise ValueError("Unknown Windows upgrade action.")
    if upgrade.queue is None:
        raise ValueError("Windows upgrades require an expected construction queue.")
    return {"queue": upgrade.queue, "buildable": buildable}


def windows_ship_bindings(action, target):
    """Produce the Windows selector while retaining the semantic starbase ID."""
    if action == "build_ship":
        order = BuildShipTarget.model_validate(target)
        prefix = f"ship.{order.shipyard_starbase_id}.{order.queue}.{order.design_id}"
    elif action == "build_colony_ship":
        order = BuildColonyShipTarget.model_validate(target)
        prefix = f"colony_ship.{order.queue}.{order.design_id}.{order.species_id}"
    else:
        raise ValueError("Unknown Windows ship action.")
    if order.queue is None:
        raise ValueError("Windows ship orders require a queue.")
    suffix = "shipyard" if action == "build_ship" else "none"
    source = f".{order.source_ship}" if order.source_ship is not None else ""
    return {"queue": order.queue, "buildable": f"{prefix}{source}.{suffix}"}


def windows_breadth_bindings(action, target, owner, index):
    """Produce the T-132 bindings for an already scoped candidate. Does not dispatch."""
    if action not in WINDOWS_BREADTH_ACTIONS:
        raise ValueError("Unknown Windows breadth action.")
    target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    if action == "colonize_with_existing_ship":
        return {"fleet": target["colony_ship_fleet_id"], "planet": target["target_planet_id"],
                "queue": False, "queue_to_front": False}
    if action == "activate_tradition":
        return {"country": owner, "object": target["definition_key"]}
    if action in ("market_buy_resource", "market_sell_resource"):
        return {"country": owner, "resource": target["resource_key"], "multiplier": target["lots"],
                "direction": int(action == "market_sell_resource")}
    if action == "enact_planet_decision":
        colony = owned_colony_planet(index, owner, target["colony_id"])
        if colony is None:
            raise ValueError("A planet decision requires a scoped colony-to-planet link.")
        return {"country": owner, "planet": colony[0], "decision": target["definition_key"], "carrier_type": 0}
    return {"country": owner, "fleets": sorted((target["fleet_id"], target["other_fleet_id"])),
            "mia_reinforce": False, "cancel_orders": False}
