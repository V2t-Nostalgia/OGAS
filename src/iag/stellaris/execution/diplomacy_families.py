"""Exact saved actors, native selectors, and independent receipts for 4.6.2 diplomacy."""

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import direct_bare_scalar
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .player_diplomacy_receipts import _queue
from .queued_galactic_stance import _community, _refs
from .save_reconciliation import _evidence


RESOLUTION = "propose_galactic_resolution"
FEDERATION_ACTIONS = {
    "create_federation": ("federation_create", "action_invite_to_federation"),
    "invite_to_federation": ("federation_invite", "action_invite_to_federation"),
    "join_federation": ("federation_join", "action_ask_to_join_federation"),
    "leave_federation": ("federation_leave", "action_leave_federation"),
    "kick_from_federation": ("federation_kick", "action_kick_from_federation"),
    "propose_federation_law": ("federation_law", "action_vote_for_federation_law"),
}


def resolution_parameters(action):
    return (NativeRuntimeParameter(name="definition", type="string", required=True,
                                   maximum_length=64, description="Untargeted resolution definition key."),)


def _federation(index, identity):
    for key, raw in index.optional_numeric_map("federation").items():
        if raw and identity in _refs(dict(parse_clausewitz(raw)), "members"):
            return key
    return None


def _selector(action, target, actor, index):
    if action == RESOLUTION:
        if actor not in _refs(_community(index), "members"):
            return None
        selection = target.get("target")
        if selection is not None:
            return f"{target['definition']}.{selection['kind']}.{selection['id']}"
        return f"{target['definition']}.none.4294967295"

    selector, _ = FEDERATION_ACTIONS[action]
    own = _federation(index, actor)
    recipient = target.get("recipient_country_id", target.get("target_country_id"))
    if action in {"leave_federation", "propose_federation_law"}:
        if own is None or own != target["federation_id"]:
            return None
        raw = index.optional_numeric_map("federation").get(own)
        president = direct_bare_scalar(raw or "", "leader")
        if not str(president).isdigit():
            return None
        if action == "leave_federation":
            return f"{selector}.{president}.{own}" if int(president) != actor else None
        return f"{selector}.{president}.{target['law']}"
    if recipient == actor or recipient not in index.optional_numeric_map("country"):
        return None
    other = _federation(index, recipient)
    if action in {"create_federation", "invite_to_federation"}:
        if (own is None) != (action == "create_federation") or other is not None:
            return None
        return f"{selector}.{recipient}.{target['federation_type']}"
    expected = target["federation_id"]
    if (own is None and other == expected and action == "join_federation"
            or own == other == expected and action == "kick_from_federation"):
        return f"{selector}.{recipient}.{expected}"
    return None


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    # These are deliberately exact offers. No saved key list proves present eligibility.
    if not target:
        return {"candidates": [], "truncated": False}
    from .action_registry import builtin_action_registry
    exact = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    if _selector(action, exact, saved.actor, saved.snapshot.index) is None:
        return {"candidates": [], "truncated": False}
    return {"candidates": [{"parameters": exact, "evidence": {"basis": "scoped_save_and_native_rules"}}],
            "truncated": False}


def bindings(action, target, actor, index, catalog=None):
    selected = _selector(action, target, actor, index)
    if selected is None:
        raise ValueError("The diplomatic target does not match the current saved player scope.")
    kind = "diplomacy_variant" if action == RESOLUTION else "diplomatic_proposal"
    return (NativeProbeBinding(field="action", storage_kind=kind, reference_type="",
                               value=0, text_value=selected),)


def _resolutions(index, target, owner):
    community = _community(index)
    if owner not in _refs(community, "members"):
        return None
    rows = {}
    selection = target.get("target")
    for identity in _refs(community, "proposed"):
        section = index.optional_numeric_map("resolution").get(identity)
        row = dict(parse_clausewitz(section or ""))
        actual = row.get("actual_target")
        if selection is None:
            matches = actual is None
        else:
            matches = isinstance(actual, list) and dict(actual) == {
                "type": selection["kind"], "reference": str(selection["id"]),
            }
        if (row.get("country") == str(owner) and row.get("type") == target["definition"]
                and matches and owner in _refs(row, "supporters")):
            rows[str(identity)] = "support"
    return rows


def _pending(index, action, target, actor):
    ids = {}
    _, tag = FEDERATION_ACTIONS[action]
    countries = index.optional_numeric_map("country")
    if action == "propose_federation_law":
        raw = index.optional_numeric_map("federation").get(target["federation_id"])
        members = {str(member) for member in _refs(dict(parse_clausewitz(raw or "")), "members")}
        if actor not in countries or str(actor) not in members:
            return None
        # A vote belongs to its proposer. The saved recipient can be another member.
        return {str(key): "yes" for key, row in _queue(countries[actor], "proposed_actions", tag, actor, None)
                if row.get("recipient") in members and row.get("law") == target["law"]
                and row.get("waiting_for_vote") == "yes"}
    recipient = target.get("recipient_country_id", target.get("target_country_id"))
    if actor not in countries or recipient not in countries:
        return None
    for country, section in ((recipient, "incoming_actions"), (actor, "proposed_actions")):
        for key, row in _queue(countries[country], section, tag, actor, recipient):
            if any(name in target and row.get(name) != target[name] for name in ("law", "federation_type")):
                continue
            expected_vote = "yes" if action in {"invite_to_federation", "kick_from_federation"} else "no"
            if row.get("waiting_for_vote", "no") == expected_vote:
                ids[str(key)] = expected_vote
    return ids


def effect_basis(action, target, owner, saved, **proof):
    index = saved.snapshot.index
    if action == "leave_federation":
        from .federation_departure import departure_terms
        before = departure_terms(index, owner, target["federation_id"])
    else:
        before = _resolutions(index, target, owner) if action == RESOLUTION else _pending(index, action, target, owner)
    if before is None:
        raise ValueError("Missing saved origin for the exact diplomatic action.")
    return {**proof, "owner": owner, "target": target, "before": before}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if basis.get("owner") == owner and basis.get("target") == target else None
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    if action == "leave_federation":
        from iag.stellaris.state.fleet_profiles import integer_scalar

        country = index.optional_numeric_map("country").get(owner)
        federation = target["federation_id"]
        membership_ended = bool(before and country and integer_scalar(country, "federation") != federation
                                and _federation(index, owner) != federation)
        return _evidence(save, posted, target, {"membership_ended": membership_ended},
                         True if membership_ended else None,
                         "federation_departure_observed" if membership_ended else "federation_departure_unconfirmed")
    after = _resolutions(index, target, owner) if action == RESOLUTION else _pending(index, action, target, owner)
    new_ids = sorted(after.keys() - before.keys()) if before is not None and after is not None else []
    verified = True if len(new_ids) == 1 else None
    reason = "galactic_proposal_queue_observed" if action == RESOLUTION else "federation_proposal_observed"
    return _evidence(save, posted, target, {"before": before, "after": after, "new_ids": new_ids},
                     verified, reason if verified else "diplomacy_family_effect_unconfirmed")
