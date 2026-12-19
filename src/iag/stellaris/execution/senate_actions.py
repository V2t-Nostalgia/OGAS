"""Player council actions on an exact resolution in the saved proposal queue."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import integer_scalar, named_sections, optional_section
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .queued_galactic_stance import _community, _refs
from .save_reconciliation import _evidence


OPERATIONS = {"freeze_galactic_proposal": "freeze", "veto_galactic_proposal": "veto"}
BORROW = "borrow_galactic_diplomatic_weight"
END = "end_senate_session"


def _floor(index, owner, ref):
    community = _community(index)
    if owner not in _refs(community, "members"):
        return None
    raw = index.optional_numeric_map("resolution").get(ref)
    return {"voting": community.get("voting") == str(ref),
            "type": dict(parse_clausewitz(raw)).get("type") if raw else None,
            "last": community.get("last"),
            "days": community.get("days")}


def floor_favors(index, owner, ref, community):
    """Read all lenders in one pass over the actor's relations and floor loans."""
    members = _refs(community, "members")
    if owner not in members or community.get("voting") != str(ref):
        return {}
    lenders = members - {owner}
    country = index.optional_numeric_map("country").get(owner) or ""
    balances = {cid: {"available": 0, "borrowed": 0} for cid in sorted(lenders)}
    for row in named_sections(optional_section(country, "relations_manager"), "relation"):
        cid = integer_scalar(row, "country")
        if cid in balances:
            balances[cid]["available"] = integer_scalar(row, "num_favors") or 0
    for _, group in parse_clausewitz(optional_section(country, "borrowed_diplomatic_weight_array"),
                                      preserve_anonymous=True):
        if not isinstance(group, list) or dict(group).get("resolution") != str(ref):
            continue
        for field, entry in group:
            if field == "favors" and isinstance(entry, list):
                values = dict(entry)
                cid = values.get("country")
                if str(cid).isdigit() and int(cid) in balances:
                    balances[int(cid)]["borrowed"] += int(values["num_favors"])
    return balances


def _favor_state(index, owner, target):
    ref, lender = target["resolution_id"], target["target_country_id"]
    body = index.optional_numeric_map("resolution").get(ref)
    if body:
        balance = floor_favors(index, owner, ref, _community(index)).get(lender)
        if balance is not None:
            return {**balance, "type": dict(parse_clausewitz(body)).get("type")}


def _favor_candidates(index, owner, limit, target, where):
    community = _community(index)
    ref = community.get("voting")
    rows = []
    if str(ref).isdigit():
        body = index.optional_numeric_map("resolution").get(int(ref))
        if not body:
            return {"candidates": [], "truncated": False}
        definition = dict(parse_clausewitz(body)).get("type")
        for lender, facts in floor_favors(index, owner, int(ref), community).items():
            pair = {"resolution_id": int(ref), "target_country_id": lender}
            if target and any(target[k] != v for k, v in pair.items()):
                continue
            for count in range(1, min(facts["available"], 10) + 1):
                params = {**pair, "favors": count}
                if (target and params != target) or (where and any(params.get(k) != v for k, v in where.items())):
                    continue
                rows.append({"parameters": params, "evidence": {"source": "saved_senate_floor",
                             "definition": definition, "available": facts["available"],
                             "eligibility": "requires_current_engine"}})
                if len(rows) > limit:
                    return {"candidates": rows[:limit], "truncated": True}
    return {"candidates": rows, "truncated": False}


def _facts(index, owner, ref):
    community = _community(index)
    if owner not in _refs(community, "members"):
        return None
    body = index.optional_numeric_map("resolution").get(ref)
    resolution = dict(parse_clausewitz(body)) if body else {}
    return {"type": resolution.get("type"), "country": resolution.get("country"),
            "queued": ref in _refs(community, "proposed") and str(ref) != community.get("voting"),
            "failed": ref in _refs(community, "failed"), "freeze_date": resolution.get("freeze_date")}


def _queued(facts):
    return bool(facts and facts["queued"] and facts["type"] and not facts["failed"])


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    from .action_registry import builtin_action_registry

    index = saved.snapshot.index
    if target is not None:
        target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    if action == BORROW:
        return _favor_candidates(index, saved.actor, limit, target, where)
    if action == END:
        ref = _community(index).get("voting")
        rows = []
        if str(ref).isdigit():
            params = {"resolution_id": int(ref)}
            facts = _floor(index, saved.actor, int(ref))
            if (facts and facts["type"] and (target is None or params == target)
                    and not any(params.get(k) != v for k, v in (where or {}).items())):
                rows.append({"parameters": params, "evidence": {"source": "saved_senate_floor",
                             "definition": facts["type"], "eligibility": "requires_current_engine"}})
        return {"candidates": rows[:limit], "truncated": len(rows) > limit}
    ids = [target["resolution_id"]] if target else sorted(_refs(_community(index), "proposed"))
    rows = []
    for ref in ids:
        params = {"resolution_id": ref}
        if where and any(params.get(k) != v for k, v in where.items()):
            continue
        facts = _facts(index, saved.actor, ref)
        if _queued(facts):
            rows.append({"parameters": params, "evidence": {
                "source": "saved_galactic_queue", "definition": facts["type"],
                "proposer_country_id": int(facts["country"]), "eligibility": "requires_current_engine"}})
            if len(rows) > limit:
                break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    ref = target["resolution_id"]
    if action == BORROW:
        state = _favor_state(index, owner, target)
        if not state or not 1 <= target["favors"] <= min(state["available"], 10):
            raise ValueError("The current floor resolution or the specified favors are unavailable.")
        return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant", reference_type="",
                                   value=0, text_value=f"borrow.{ref}.{target['target_country_id']}.{target['favors']}"),)
    if action == END:
        current = _floor(index, owner, ref)
        if not current or not current["voting"] or not current["type"]:
            raise ValueError("Expected the current floor resolution.")
    elif not _queued(_facts(index, owner, ref)):
        raise ValueError("Expected a queued resolution and a current community member.")
    operation = "end" if action == END else OPERATIONS[action]
    return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant", reference_type="",
                               value=0, text_value=f"senate.{operation}.{ref}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target, "action": action,
            "before": (_favor_state(saved.snapshot.index, owner, target) if action == BORROW
                       else _floor(saved.snapshot.index, owner, target["resolution_id"]) if action == END
                       else _facts(saved.snapshot.index, owner, target["resolution_id"]))}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("action"), basis.get("owner"), basis.get("target")) == (
        action, owner, target) else None
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    after = (_favor_state(index, owner, target) if action == BORROW
             else _floor(index, owner, target["resolution_id"]) if action == END
             else _facts(index, owner, target["resolution_id"]))
    stage = "unconfirmed"
    if action == BORROW:
        if (before and after and before["type"] == after["type"]
                and before["available"] - after["available"] == target["favors"]
                and after["borrowed"] - before["borrowed"] == target["favors"]):
            stage = "diplomatic_weight_borrowed"
    elif action == END:
        if (before and before["voting"] and after and not after["voting"]
                and after["last"] == str(target["resolution_id"])):
            stage = "senate_session_ended"
    elif _queued(before) and after and before["type"] == after["type"] and before["country"] == after["country"]:
        if OPERATIONS[action] == "freeze":
            if (after["queued"] and after["freeze_date"] == posted["game_date"]
                    and before["freeze_date"] != after["freeze_date"]):
                stage = "resolution_frozen"
        elif not after["queued"] and after["failed"]:
            stage = "resolution_vetoed"
    evidence = _evidence(save, posted, target, {"before": before, "after": after},
                         True if stage != "unconfirmed" else None, stage)
    if evidence["verified"]:
        evidence["effect_stage"] = stage
    return evidence
