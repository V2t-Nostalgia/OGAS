"""War intents and save effects scoped to the bound country and exact war."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.player_events import fields
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue
from .save_reconciliation import _evidence


DECLARE = "declare_war"
DEFENDER = "set_defender_war_goal"
PEACE = {"offer_status_quo_peace": "status_quo", "offer_surrender": "surrender",
         "offer_force_demands": "demand_surrender"}
SELECTORS = {"offer_status_quo_peace": "peace_status_quo", "offer_surrender": "peace_surrender",
             "offer_force_demands": "peace_force_demands"}


def _side(values):
    """Read country references inside the saved war's participant array."""
    result = set()
    for key, value in values:
        if key in ("country", "__value__") and str(value).isdigit():
            result.add(int(value))
        elif isinstance(value, list):
            result.update(_side(value))
    return result


def wars(index):
    result = {}
    for identity, raw in index.optional_numeric_map("war").items():
        if raw is None:
            continue
        row = fields(parse_clausewitz(raw, preserve_anonymous=True))
        result[identity] = {
            "attackers": sorted(_side(row.get("attackers", []))),
            "defenders": sorted(_side(row.get("defenders", []))),
            "attacker_goal": fields(row.get("attacker_war_goal", [])).get("type"),
            "defender_goal": fields(row.get("defender_war_goal", [])).get("type"),
            "ended": row.get("end") == "yes" or bool(row.get("end_date")),
        }
    return result


def _opponents(war, actor, other):
    return (actor in war["attackers"] and other in war["defenders"]
            or actor in war["defenders"] and other in war["attackers"])


def _scoped(action, target, owner, index):
    countries = index.optional_numeric_map("country")
    if owner not in countries:
        return False
    if action == DECLARE:
        other = target["target_country_id"]
        return other != owner and other in countries
    war = wars(index).get(target["war_id"])
    if not war or war["ended"]:
        return False
    if action == DEFENDER:
        return owner in war["defenders"]
    other = target["target_country_id"]
    return other in countries and other != owner and _opponents(war, owner, other)


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    if not target:
        return {"candidates": [], "truncated": False}
    from .action_registry import builtin_action_registry
    exact = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    return {"candidates": [{"parameters": exact, "evidence": {"basis": "scoped_saved_war_parties"}}]
            if _scoped(action, exact, saved.actor, saved.snapshot.index) else [], "truncated": False}


def bindings(action, target, owner, index, catalog=None):
    if not _scoped(action, target, owner, index):
        raise ValueError("The war intent does not match the current saved country and war.")
    kind = "diplomacy_variant" if action == DEFENDER else "diplomatic_proposal"
    if action == DECLARE:
        selector = f"war_declare.{target['target_country_id']}.{target['war_goal_type_key']}"
    elif action == DEFENDER:
        selector = f"defender_goal.{target['war_id']}.{target['war_goal_type_key']}"
    else:
        selector = f"{SELECTORS[action]}.{target['target_country_id']}.{target['war_id']}"
    return (NativeProbeBinding(field="action", storage_kind=kind, reference_type="", value=0, text_value=selector),)


def _offers(index, target, owner, action):
    other = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    return sorted(identity for identity, row in _queue(countries.get(other, ""), "incoming_actions",
        "action_offer_peace", owner, other)
        for offer in [fields(row.get("peace_offer", []))]
        if offer.get("actor") == str(owner) and offer.get("recipient") == str(other)
        and offer.get("war") == str(target["war_id"]) and offer.get("status") == PEACE[action])


def _facts(action, target, owner, index):
    if not _scoped(action, target, owner, index):
        return None
    saved = wars(index)
    if action == DECLARE:
        return {"war_ids": sorted(saved)}
    result = {"war": saved[target["war_id"]]}
    if action in PEACE:
        result["pending"] = _offers(index, target, owner, action)
    return result


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "action": action, "target": target, "owner": owner,
            "before": _facts(action, target, owner, saved.snapshot.index)}


def concluded(before, after):
    return bool(before and not before.get("ended", before.get("end_date"))
                and (after is None or after["ended"]))


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("action"), basis.get("target"), basis.get("owner")) == (
        action, target, owner) else None
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    current = wars(index)
    stage, observed = "war_effect_unconfirmed", {}
    if before:
        if action == DECLARE:
            new = {identity: row for identity, row in current.items() if identity not in before["war_ids"]
                   and owner in row["attackers"] and target["target_country_id"] in row["defenders"]
                   and row["attacker_goal"] == target["war_goal_type_key"] and not row["ended"]}
            observed["new_matching_wars"] = new
            if new:
                stage = "war_declared"
        elif action == DEFENDER:
            war = current.get(target["war_id"])
            observed["war"] = war
            if (war and owner in war["defenders"] and not war["ended"]
                    and before["war"]["defender_goal"] != war["defender_goal"] == target["war_goal_type_key"]):
                stage = "defender_war_goal_set"
        else:
            war = current.get(target["war_id"])
            observed["war"] = war
            if concluded(before["war"], war):
                stage = "peace_concluded"
            else:
                pending = _offers(index, target, owner, action)
                observed["pending"] = pending
                if set(pending) - set(before["pending"]):
                    stage = "peace_proposal_observed"
    evidence = _evidence(save, posted, target, observed,
                         True if stage != "war_effect_unconfirmed" else None, stage)
    evidence["effect_stage"] = stage
    return evidence


def response_war(index, origin, owner):
    offer = fields(origin.get("peace_offer", []))
    if (origin.get("tag") != "action_offer_peace" or offer.get("recipient") != str(owner)
            or offer.get("actor") != origin.get("actor") or not str(offer.get("war", "")).isdigit()):
        return None
    identity = int(offer["war"])
    war = wars(index).get(identity)
    return {"war_id": identity, "war": war}
