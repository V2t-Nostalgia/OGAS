"""Exact saved subject agreements and native proposals, scoped to their parties.

Pending offers, active agreements and releases have distinct save receipts.
"""
from iag.stellaris.state.fleet_profiles import direct_bare_scalar, integer_scalar, optional_section
from iag.stellaris.state.leader_actions import scalar
from iag.stellaris.state.planet_profiles import parse_numeric_map
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue, relation
from .save_reconciliation import _evidence


ACTION = "change_subject_relationship"
PROPOSE = "propose_subject_agreement"
PROPOSALS = {
    "demand_subjugation": "action_demand_subjugation",
    "ask_to_become_subjugated": "action_ask_to_become_subjugated",
}
OPERATIONS = {
    **PROPOSALS,
    "release_subject": "action_release_subject",
    "ask_to_be_released_subject": "action_ask_to_be_released_subject",
}


def agreements(index):
    """The save has an agreements manager containing a second agreements map."""
    return parse_numeric_map(optional_section(index.optional_section("agreements"), "agreements"))


def active_agreements(index, overlord, subject):
    return sorted(identity for identity, row in agreements(index).items()
                  if row and integer_scalar(row, "owner") == overlord
                  and integer_scalar(row, "target") == subject
                  and direct_bare_scalar(row, "active_status") == "active")


def response_agreements(index, origin, recipient):
    if origin["tag"] not in PROPOSALS.values():
        return None
    owner = int(origin["actor"])
    if origin["tag"] == PROPOSALS["ask_to_become_subjugated"]:
        owner, recipient = recipient, owner
    return active_agreements(index, owner, recipient)


def facts(index, owner, target):
    operation = target["operation"]
    counterpart = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    overlord, subject = ((counterpart, owner) if operation.startswith("ask_to_")
                         else (owner, counterpart))
    if owner == counterpart or not countries.get(overlord) or not countries.get(subject):
        return None
    tag = OPERATIONS[operation]
    pending = dict(_queue(countries[counterpart], "incoming_actions", tag, owner, counterpart))
    if operation in PROPOSALS:
        current = relation(countries[owner], counterpart)
        return {"overlord": overlord, "subject": subject,
                "contact": bool(current and direct_bare_scalar(current, "contact") == "yes"),
                "current_overlord": integer_scalar(countries[subject], "overlord"),
                "agreements": active_agreements(index, overlord, subject),
                "pending": sorted(pending)}
    raw = agreements(index).get(target["agreement_id"])
    agreement = None if not raw else {
        "owner": integer_scalar(raw, "owner"), "target": integer_scalar(raw, "target"),
        "active_status": direct_bare_scalar(raw, "active_status"),
        "date_changed": scalar(raw, "date_changed"),
    }
    if agreement and (agreement["owner"], agreement["target"]) != (overlord, subject):
        return None
    return {"overlord": overlord, "subject": subject,
            "current_overlord": integer_scalar(countries[subject], "overlord"),
            "agreement": agreement, "pending": sorted(pending)}


def _matches(state):
    if state and "agreements" in state:
        return (state["contact"] and not state["agreements"] and not state["pending"]
                and state["current_overlord"] in (None, 0xFFFFFFFF))
    return bool(state and state["current_overlord"] == state["overlord"] and
                state["agreement"] and state["agreement"]["active_status"] == "active")


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    from .action_registry import builtin_action_registry

    index, owner = saved.snapshot.index, saved.actor
    if target is not None:
        inputs = (builtin_action_registry().get(action).validate_target(target).model_dump(mode="json"),)
    elif action == PROPOSE:
        from .player_diplomacy import _destinations
        inputs = ({"operation": operation, "target_country_id": counterpart}
                  for counterpart in _destinations(index, owner)["proposals"] for operation in PROPOSALS)
    else:
        inputs = (
            {"operation": operation, "target_country_id": counterpart, "agreement_id": identity}
            for identity, raw in sorted(agreements(index).items()) if raw
            for overlord, subject in [(integer_scalar(raw, "owner"), integer_scalar(raw, "target"))]
            for operation, counterpart in (
                (("release_subject", subject),) if owner == overlord else
                (("ask_to_be_released_subject", overlord),) if owner == subject else ()
            )
        )
    rows = []
    for parameters in inputs:
        if where and any(parameters.get(k) != v for k, v in where.items()):
            continue
        if not _matches(facts(index, owner, parameters)):
            continue
        rows.append({"parameters": parameters,
                     "evidence": {"source": "actor_scoped_contact" if action == PROPOSE else "actor_scoped_subject_agreement",
                                  "eligibility": "requires_current_engine"}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    if (action == PROPOSE) != (target["operation"] in PROPOSALS):
        raise ValueError("Subject operation does not match the authorized action.")
    if not _matches(facts(index, owner, target)):
        if action == PROPOSE:
            raise ValueError("Subject proposal needs a contacted country and an independent prospective subject.")
        raise ValueError("The exact active subject agreement does not belong to the selected parties.")
    return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal",
                               reference_type="", value=0,
                               text_value=f"{OPERATIONS[target['operation']]}.{target['target_country_id']}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target,
            "before": facts(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("owner"), basis.get("target")) == (owner, target) else None
    after = facts(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    stage = "unconfirmed"
    if action == PROPOSE and _matches(before) and after:
        if after["current_overlord"] == after["overlord"] and set(after["agreements"]) - set(before["agreements"]):
            stage = "subject_agreement_active"
        elif set(after["pending"]) - set(before["pending"]):
            stage = "subject_proposal_observed"
    elif action == ACTION and _matches(before) and after:
        # A different overlord is not evidence that this action granted independence.
        if after["current_overlord"] in (None, 0xFFFFFFFF):
            stage = "subject_released"
        elif target["operation"] == "ask_to_be_released_subject" and (
            set(after["pending"]) - set(before["pending"])
        ):
            stage = "release_request_observed"
    result = _evidence(save, posted, target, {"before": before, "after": after},
                       True if stage != "unconfirmed" else None, stage)
    if result["verified"]:
        result["effect_stage"] = stage
    return result


def quote(target, validation):
    """Report original eligibility and, for a request, the engine's acceptance."""
    acceptance = validation.native_diplomatic_acceptance
    request = target.get("operation") != "release_subject"
    return {
        "eligible": validation.native_is_valid,
        "eligibility_reason": None if validation.native_is_valid else
            (validation.native_reason or validation.reason),
        "acceptance": (
            {"status": "not_applicable", "total": None, "factors": []} if not request else
            {"status": "unknown", "total": None, "factors": []} if acceptance is None else
            {"status": "current_engine", "total": acceptance.total,
             "factors": [line for line in acceptance.factors.splitlines() if line.strip()]}
        ),
    }
