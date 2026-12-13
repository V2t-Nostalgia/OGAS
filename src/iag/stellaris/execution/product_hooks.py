"""Shared adapters for declarative product rows. Domain readers stay independent."""
from .native_runtime import NativeProbeBinding


def exact_quote_arguments(action, target):
    return {"action_type": action, "target": target, "limit": 1}


def market_quote_arguments(action, target):
    return {"direction": "sell" if action == "market_sell_resource" else "buy",
            "resource": target["resource_key"], "lots": target["lots"]}


def saved_candidates(action, saved, **kwargs):
    return saved.query(action, **kwargs)


def department_basis(action, target, owner, saved, **proof):
    from .department_save_effects import capture_department_effect_basis
    proof.update(saved.effect_proof(action, target))
    return capture_department_effect_basis(action, target, owner, saved.snapshot.index, **proof)


def native_bindings(action, values):
    bindings = []
    for field, value in values.items():
        if field in {"country", "planet", "fleet", "leader", "galactic_object"} or field == "queue" and type(value) is not bool:
            binding = dict(storage_kind="ref", reference_type={"country": "CCountry", "planet": "CPlanet",
                "fleet": "CFleet", "queue": "CConstructionQueue", "leader": "CLeader", "galactic_object": "CGalacticObject"}[field], value=value)
        elif field == "buildable":
            binding = dict(storage_kind="buildable_producer", reference_type="CBuildable", value=0, text_value=value)
        elif field == "fleets":
            binding = dict(storage_kind="reference_array", reference_type="CFleet", value=0, reference_ids=tuple(value))
        elif type(value) is bool:
            binding = dict(storage_kind="bool", reference_type="", value=int(value))
        elif field in {"object", "resource", "decision"}:
            binding = dict(storage_kind="definition_pointer", reference_type="", value=0, text_value=value)
        else:
            binding = dict(storage_kind="u8" if field in {"carrier_type", "location_type"} else "u32" if field == "location_target" else "i32", reference_type="", value=value)
        bindings.append(NativeProbeBinding(field=field, **binding))
    return tuple(bindings)


def upgrade_bindings(action, target, owner, index, catalog=None):
    from .department_actions import windows_upgrade_bindings
    return native_bindings(action, {"country": owner, **windows_upgrade_bindings(action, target)})


def ship_bindings(action, target, owner, index, catalog=None):
    from .department_actions import windows_ship_bindings
    return native_bindings(action, {"country": owner, **windows_ship_bindings(action, target)})


def breadth_bindings(action, target, owner, index, catalog=None):
    from .department_actions import windows_breadth_bindings
    values = windows_breadth_bindings(action, target, owner, index)
    if "direction" in values:
        values["trade_type"] = values.pop("direction")
    return native_bindings(action, values)

def expansion_bindings(action, target, owner, index, catalog=None):
    from .department_actions import windows_expansion_bindings
    return windows_expansion_bindings(action, target, catalog.station_classes if catalog else {})


def leader_bindings(action, target, owner, index, catalog=None):
    from .product_actions import PRODUCT_ACTIONS
    from iag.stellaris.state.leader_actions import destination
    description = PRODUCT_ACTIONS[action]
    values = {"leader": target["leader_id"]}
    if not description.operation.startswith("assign"):
        values["country"] = owner
    else:
        post = destination(index, owner, description, target)
        recovered = catalog.leader_location if catalog else {}
        if not post or not recovered:
            raise ValueError("A current owned leader post and recovered location are required")
        values.update(location_type=recovered[post["kind"]], location_target=post["id"],
                      location_assignment=recovered["location_assignment"],
                      location_position=recovered["location_position"],
                      reset_cooldown=bool(recovered["reset_cooldown"]))
    return native_bindings(action, values)
