"""Exact-command faction actor admission; leave the global role set alone."""
BUILD = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
FACTION_ACTOR = "object_roles.owned.faction"


def faction_actor_contract(build_id, command, class_name, selector, bindings):
    if (build_id != BUILD or command != "execute_faction_action_command"
            or class_name != "CExecuteFactionActionCommand" or selector != FACTION_ACTOR):
        return False
    by_name = {b.field: b for b in bindings}
    if len(by_name) != len(bindings) or set(by_name) != {"faction", "action"}:
        return False
    faction, action = by_name["faction"], by_name["action"]
    return (faction.storage_kind == "ref" and faction.reference_type == "CPopFaction"
            and type(faction.value) is int and 0 <= faction.value < 0xFFFFFFFF
            and not faction.text_value and not faction.reference_ids
            and action.storage_kind == "native_text_value" and not action.reference_type
            and action.value == 0 and not action.reference_ids and bool(action.text_value))
