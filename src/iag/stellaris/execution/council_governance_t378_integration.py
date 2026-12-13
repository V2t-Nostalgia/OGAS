"""Narrow admission for the existing multi-object actor selector.

This declares the exact add-to-council binding shape. Native probe and permit
resolve both full references again; this module does not infer live ownership.
"""

BUILD = "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
PAIR_ACTOR = "object_roles.owned.council_position:owned.leader"
PAIR_TYPES = {"council_position": "CCouncilPosition", "leader": "CLeader"}


def pair_actor_contract(build_id, command, class_name, selector, bindings):
    if (build_id != BUILD or command != "add_to_council_command"
            or class_name != "CAddToCouncilCommand" or selector != PAIR_ACTOR
            or len(bindings) != 2):
        return False
    by_name = {b.field: b for b in bindings}
    return set(by_name) == set(PAIR_TYPES) and all(
        b.storage_kind == "ref" and b.reference_type == PAIR_TYPES[name]
        and type(b.value) is int and 0 <= b.value < 0xFFFFFFFF
        for name, b in by_name.items()
    )
