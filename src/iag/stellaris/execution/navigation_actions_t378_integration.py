"""Exact navigation commands recheck their selected CFleet controller in Native."""
BUILD = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
ACTOR = "navigation_t378.fleet"


def navigation_actor_contract(build_id, command, class_name, selector, bindings):
    from .product_actions import _NAVIGATION378_CLASSES
    if (build_id != BUILD or selector != ACTOR
            or command not in _NAVIGATION378_CLASSES
            or command in {"fleet_cancel_orders", "fleet_cancel_order",
                           "set_fleet_automation_default_command"}
            or _NAVIGATION378_CLASSES[command] != class_name):
        return False
    name, kind = ("fleets", "reference_array") if command == "mia_command" else ("fleet", "ref")
    selected = [row for row in bindings if row.field == name]
    if len(selected) != 1:
        return False
    row = selected[0]
    if row.storage_kind != kind or row.reference_type != "CFleet" or row.text_value:
        return False
    ids = row.reference_ids if kind == "reference_array" else (row.value,)
    return (1 <= len(ids) <= 16 and len(set(ids)) == len(ids)
            and all(type(value) is int and 0 <= value < 0xFFFFFFFF for value in ids))
