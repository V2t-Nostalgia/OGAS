"""Save witness for a player's stance on one exact queued resolution."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.core.campaign_strategy import game_date_parts

from .managed_pending_product import measure
from .save_reconciliation import _evidence


def _community(index):
    return dict(parse_clausewitz(index.optional_section("galactic_community")))


def _refs(community, field):
    return {int(value) for key, value in community.get(field, [])
            if key == "__value__" and str(value).isdigit()}


def queued_stance(target, owner, index):
    community = _community(index)
    if owner not in _refs(community, "members") or target["resolution_id"] not in _refs(community, "proposed"):
        return None
    return measure("cast_galactic_vote", target, owner, index)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target,
            "before": queued_stance(target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    before = (posted.get("department_effect_basis") or {}).get("before")
    after = queued_stance(target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
    verified = True if (before and after and before["type"] == after["type"]
                        and before["stance"] != target["stance"] == after["stance"]) else None
    return _evidence(save, posted, target, {"before": before, "after": after}, verified,
                     "queued_resolution_stance_observed" if verified else "queued_resolution_stance_unconfirmed")


def withdrawal(target, owner, index):
    resolution = target["resolution_id"]
    community = _community(index)
    raw = index.optional_numeric_map("resolution").get(resolution)
    if not raw or owner not in _refs(community, "members"):
        return None
    row = dict(parse_clausewitz(raw))
    if row.get("country") != str(owner) or not row.get("type"):
        return None
    return {"type": row["type"], "queued": resolution in _refs(community, "proposed"),
            "floor": community.get("voting")}


def withdraw_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target, "before": withdrawal(target, owner, saved.snapshot.index)}


def read_withdrawal(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if basis.get("owner") == owner and basis.get("target") == target else None
    after = withdrawal(target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
    same_day = game_date_parts(save["date"]) == game_date_parts(posted["game_date"])
    verified = True if (same_day and before and after and before["queued"] and not after["queued"]
                        and before["type"] == after["type"] and before["floor"] == after["floor"]
                        and after["floor"] != str(target["resolution_id"])) else None
    return _evidence(save, posted, target, {"before": before, "after": after}, verified,
                     "queued_resolution_withdrawal_observed" if verified else "queued_resolution_withdrawal_unconfirmed")
