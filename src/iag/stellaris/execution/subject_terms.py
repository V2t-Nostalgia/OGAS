"""One discrete term in an active, actor-scoped subject agreement."""
from typing import get_args

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex

from .action_registry import SubjectTermsTarget
from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue
from .save_reconciliation import _evidence
from .subject_relationship import agreements


TERM = "subject_diplomacy"
TAG = "action_negotiate_existing_agreement"
VALUES = get_args(SubjectTermsTarget.model_fields[TERM].annotation)


def term_value(record):
    terms = dict(record.get("term_data") or ()).get("discrete_terms", ())
    return next((dict(entry).get("value") for _, entry in terms if isinstance(entry, list)
                 and dict(entry).get("key") == TERM), None)


def _agreement(raw):
    return dict(parse_clausewitz(raw, preserve_anonymous=True)) if raw else {}


def response_terms(index, origin, recipient):
    """Match the value in this offer against the same parties' active agreement."""
    if origin["tag"] != TAG:
        return None
    offer = dict(origin.get("agreement") or ())
    pair = offer.get("owner"), offer.get("target")
    requested = term_value(offer)
    if set(pair) != {origin["actor"], str(recipient)} or requested not in VALUES:
        return None
    records = [_agreement(raw) for raw in agreements(index).values() if raw]
    current = [term_value(record) for record in records if record.get("active_status") == "active"
               and (record.get("owner"), record.get("target")) == pair]
    if len(current) != 1 or current[0] not in VALUES:
        return None
    return {"requested": requested, "current": current[0]}


def facts(index, actor, target):
    counterpart = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    if actor == counterpart or not countries.get(actor) or not countries.get(counterpart):
        return None
    agreement = _agreement(agreements(index).get(target["agreement_id"]))
    parties = agreement.get("owner"), agreement.get("target")
    if agreement.get("active_status") != "active" or set(parties) != {str(actor), str(counterpart)}:
        return None
    current = term_value(agreement)
    pending = {}
    for identity, row in _queue(countries[counterpart], "incoming_actions", TAG, actor, counterpart):
        proposal = dict(row.get("agreement") or ())
        if (proposal.get("owner"), proposal.get("target")) == parties:
            pending[str(identity)] = term_value(proposal)
    return {"overlord": int(parties[0]), "subject": int(parties[1]), "current": current, "pending": pending}


def _available(state, target):
    return bool(state and state["current"] in VALUES and not state["pending"]
                and target[TERM] in VALUES and state["current"] != target[TERM])


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    index, actor = saved.snapshot.index, saved.actor
    if target is not None:
        inputs = (SubjectTermsTarget.model_validate(target).model_dump(mode="json"),)
    else:
        inputs = ({"agreement_id": ref, "target_country_id": int(other), TERM: value}
                  for ref, raw in sorted(agreements(index).items()) if raw
                  for row in [_agreement(raw)] if row.get("active_status") == "active"
                  for a, other in ((row["owner"], row["target"]), (row["target"], row["owner"]))
                  if a == str(actor) for value in VALUES)
    rows = []
    for params in inputs:
        if where and any(params.get(key) != val for key, val in where.items()):
            continue
        state = facts(index, actor, params)
        if not _available(state, params):
            continue
        rows.append({"parameters": params, "evidence": {"source": "active_subject_agreement",
                     "eligibility": "requires_current_engine", **state}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    if not _available(facts(index, owner, target), target):
        raise ValueError("The subject agreement, parties or current diplomacy rights have changed.")
    return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal", reference_type="", value=0,
            text_value=f"{TERM}.{target['target_country_id']}.{target['agreement_id']}.{target[TERM]}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target, "before": facts(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("owner"), basis.get("target")) == (owner, target) else None
    after = facts(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    stage = "unconfirmed"
    if _available(before, target) and after and before["overlord"] == after["overlord"]:
        if after["current"] == target[TERM]:
            stage = "subject_terms_active"
        elif target[TERM] in after["pending"].values():
            stage = "subject_terms_proposed"
    evidence = _evidence(save, posted, target, {"before": before, "after": after},
                         True if stage != "unconfirmed" else None, stage)
    if evidence["verified"]:
        evidence["effect_stage"] = stage
    return evidence
