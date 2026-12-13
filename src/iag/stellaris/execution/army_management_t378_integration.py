"""Command-specific army-array actor admission. Global role types stay fixed."""
BUILD = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
ARMY_ACTOR = "object_roles.owned.army"
ARRAY_COMMANDS = {"disband_army_command": "CDisbandArmyCommand",
                  "move_army_to_orbit_command": "CMoveArmyToOrbitCommand"}


def army_actor_contract(build_id, command, class_name, selector, bindings):
    if (build_id != BUILD or ARRAY_COMMANDS.get(command) != class_name or selector != ARMY_ACTOR):
        return False
    by_name = {b.field: b for b in bindings}
    expected = {"army", "retreat"} if command == "move_army_to_orbit_command" else {"army"}
    if len(by_name) != len(bindings) or set(by_name) != expected:
        return False
    army = by_name["army"]
    if (army.storage_kind != "reference_array" or army.reference_type != "CArmy" or army.value
            or army.text_value or not 1 <= len(army.reference_ids) <= 16
            or len(set(army.reference_ids)) != len(army.reference_ids)
            or any(type(v) is not int or not 0 <= v < 0xFFFFFFFF for v in army.reference_ids)):
        return False
    if "retreat" in by_name:
        retreat = by_name["retreat"]
        if (retreat.storage_kind != "bool" or retreat.reference_type or retreat.value not in (0, 1)
                or retreat.reference_ids or retreat.text_value):
            return False
    return True
