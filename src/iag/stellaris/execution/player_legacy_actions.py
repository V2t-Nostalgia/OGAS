"""Save candidate/binding/basis/receipt hooks for T-365's existing contracts.

These hooks grant nothing. ProductAction, current Native validation, exact-build
SDK qualification and the common Broker remain the parent integration points.
No upstream implementation code is copied.
"""
from __future__ import annotations

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state import player_legacy_facts as facts
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding
from .save_reconciliation import _evidence

ACTIONS = ("stop_research", "set_system_restriction", "create_fleet_template",
           "copy_fleet_template", "destroy_fleet_template")
COMMANDS = dict(zip(ACTIONS, ("cancel_research_technology_command", "toggle_restricted_system_command",
                             "create_new_fleet_template_command", "copy_fleet_template_command",
                             "destroy_fleet_template_command")))


def target_for(action, target):
    if action not in ACTIONS:
        raise ValueError("legacy_action_unsupported")
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def measure(action, owner, index, target=None):
    if action == "stop_research":
        return facts.research(index, owner)
    if action == "set_system_restriction":
        return facts.restrictions(index, owner)
    if action in ACTIONS:
        references = (target["fleet_template_id"],) if target and "fleet_template_id" in target else ()
        return facts.templates(index, owner, include_ids=references)
    raise ValueError("legacy_action_unsupported")


def _eligible(action, target, owner, state):
    if state is None:
        return False
    if action == "stop_research":
        queue = state["queues"][target["area"]]
        return (bool(queue) and queue[0]["technology_id"] == target["technology_id"]
                and target["expected_current_technology_id"] in (None, target["technology_id"]))
    if action == "set_system_restriction":
        reference = target["system_id"]
        return (reference in state["live_systems"] and reference in state["known_systems"]
                and (reference in state["restricted_systems"]) != target["restricted"])
    if action == "create_fleet_template":
        return all(str(ref) in state["objects"] and state["owners"].get(str(ref)) == [owner]
                   and state["objects"][str(ref)]["lifecycle"] == "live" for ref in state["owned"])
    return facts.live_empty(state, target["fleet_template_id"], owner)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    spec = builtin_action_registry().get(action)
    if action not in ACTIONS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or lots != 1:
        raise ValueError("legacy_candidate_request_unsupported")
    if definition_key is not None or resource_key is not None:
        raise ValueError("legacy_candidate_filter_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(spec, where)
    rows = []
    already = []
    if saved.same_version:
        owner = saved.actor
        if saved.visible["country_id"] != owner:
            raise ValueError("legacy_snapshot_actor_mismatch")
        state = measure(action, owner, saved.snapshot.index)
        probes = []
        if wanted is not None:
            probes = [wanted]
        elif state is not None:
            if action == "stop_research":
                probes = [{"area": area, "technology_id": queue[0]["technology_id"]}
                          for area, queue in state["queues"].items() if queue and queue[0]["technology_id"]]
            elif action == "set_system_restriction":
                probes = [{"system_id": ref, "restricted": desired}
                          for ref in state["known_systems"] for desired in (False, True)]
            elif action == "create_fleet_template":
                probes = [{}]
            else:
                probes = [{"fleet_template_id": ref} for ref in state["owned"]]
        for probe in probes:
            selected = target_for(action, probe)
            if not matches_where(selected, where):
                continue
            if _eligible(action, selected, owner, state):
                rows.append({"parameters": selected, "evidence": {
                    "source": "authorized_saved_legacy_state", "current_native_validation_required": True,
                    "one_time_cost_status": "unknown", "time_status": "unknown"}})
            elif action == "set_system_restriction" and state is not None and wanted is not None \
                    and selected["system_id"] in state["known_systems"] \
                    and selected["system_id"] in state["live_systems"] \
                    and (selected["system_id"] in state["restricted_systems"]) == selected["restricted"]:
                already.append({"target": selected, "reason": "already_in_effect", "write_offer": False})
            if len(rows) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": len(rows) > limit, "already_in_effect": already}


def bindings(action, target, owner, index, catalog=None):
    selected = target_for(action, target)
    if not _eligible(action, selected, owner, measure(action, owner, index, selected)):
        raise ValueError("legacy_target_not_currently_eligible")
    result = [NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner)]
    if action == "stop_research":
        # A catalog lacking a technology field cannot express ResearchTarget.
        # Do not fall back to country-only or cancel a different queue head.
        if catalog is not None and COMMANDS[action] not in catalog.commands:
            raise ValueError("legacy_research_binding_unexpressible")
        result.append(NativeProbeBinding(field="technology", storage_kind="definition_pointer", reference_type="",
                                         value=0, text_value=selected["technology_id"]))
    elif action == "set_system_restriction":
        result.extend((NativeProbeBinding(field="system", storage_kind="ref", reference_type="CGalacticObject",
                                          value=selected["system_id"]),
                       NativeProbeBinding(field="setting", storage_kind="bool", reference_type="",
                                          value=int(selected["restricted"]))))
    elif action == "create_fleet_template":
        result.append(NativeProbeBinding(field="is_human_request", storage_kind="bool", reference_type="", value=1))
    else:
        result.append(NativeProbeBinding(field="template", storage_kind="ref", reference_type="CFleetTemplate",
                                         value=selected["fleet_template_id"]))
    return tuple(result)


def basis(action, target, owner, saved, **proof):
    selected = target_for(action, target)
    if saved.visible["country_id"] != owner or saved.actor != owner or not saved.same_version:
        raise ValueError("legacy_snapshot_actor_or_version_mismatch")
    before = measure(action, owner, saved.snapshot.index, selected)
    if not _eligible(action, selected, owner, before):
        raise ValueError("legacy_target_not_currently_eligible")
    return {**proof, "schema": "ogas.legacy_action_basis.v1", "action_type": action,
            "owner": owner, "target": selected, "before": before,
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"]}


def _transition(action, target, owner, before, after):
    if not _eligible(action, target, owner, before):
        return None, "legacy_baseline_ineligible"
    if action == "stop_research":
        area, tech = target["area"], target["technology_id"]
        if after["known_levels"].get(tech, 0) != before["known_levels"].get(tech, 0):
            return None, "research_completed_or_knowledge_changed"
        if any(after["queues"][a] != before["queues"][a] for a in facts.AREAS if a != area):
            return None, "research_other_queue_changed"
        if after["queues"][area] == before["queues"][area][1:] \
                and all(row["technology_id"] != tech for row in after["queues"][area]):
            return True, "specified_active_research_stopped"
    elif action == "set_system_restriction":
        reference = target["system_id"]
        desired = set(before["restricted_systems"])
        desired.add(reference) if target["restricted"] else desired.discard(reference)
        if reference not in after["live_systems"] or reference not in after["known_systems"]:
            return None, "restriction_target_unavailable"
        if set(after["restricted_systems"]) == desired:
            return True, "desired_system_restriction_observed"
    else:
        old, new = before["objects"], after["objects"]
        if action == "destroy_fleet_template":
            ref = target["fleet_template_id"]
            key = str(ref)
            obj = new.get(key)
            if ref in after["owned"] or after["owners"].get(key) or obj is None:
                return None, "template_retirement_unproven"
            if set(after["owned"]) != set(before["owned"]) - {ref}:
                return None, "template_ownership_delta_ambiguous"
            if any(old.get(str(i)) != new.get(str(i)) for i in after["owned"]):
                return None, "existing_template_changed"
            if obj["lifecycle"] == "tombstone" or (obj["lifecycle"] == "retired" and
                    obj["identity_sha256"] == old[key]["identity_sha256"]):
                return True, "owned_empty_template_logically_retired"
            return None, "template_retirement_unproven"
        added = set(after["owned"]) - set(before["owned"])
        if len(added) != 1 or not set(before["owned"]) <= set(after["owned"]):
            return None, "new_template_not_uniquely_attributed"
        ref = next(iter(added))
        # IDs present anywhere before (including tombstones and foreign objects)
        # are reused, not a uniquely new object attributable to this request.
        if facts._fingerprint(str(ref)) in before["seen_reference_hashes"] or not facts.live_empty(after, ref, owner):
            return None, "new_template_reused_or_ineligible"
        if any(old.get(str(i)) != new.get(str(i)) or before["owners"].get(str(i)) != after["owners"].get(str(i))
               for i in before["owned"]):
            return None, "existing_template_changed"
        if action == "copy_fleet_template" and not facts.live_empty(after, target["fleet_template_id"], owner):
            return None, "source_template_changed"
        if new[str(ref)]["human"] is not True:
            return None, "new_template_human_origin_unproven"
        return True, "one_new_owned_empty_template_observed"
    # Persistence alone does not disprove an asynchronously posted command.
    return None, "legacy_effect_unconfirmed"


def read_effect(action, target, owner, save, posted):
    selected = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    valid = (proof.get("schema") == "ogas.legacy_action_basis.v1" and proof.get("owner") == owner
             and proof.get("target") == selected and proof.get("action_type") == action
             and proof.get("snapshot_id") and proof.get("game_date") == posted["game_date"]
             and post_date and save_date and save_date >= post_date and before is not None)
    try:
        after = measure(action, owner, save.get("index") or WorldStateIndex(save["gamestate"]), selected) if valid else None
    except ValueError as error:
        return _evidence(save, posted, selected, {"before": _visible_state(before), "parse_error": str(error)}, None,
                         "legacy_effect_evidence_incomplete")
    verdict, reason = _transition(action, selected, owner, before, after) if after is not None else \
        (None, "legacy_effect_evidence_incomplete")
    return _evidence(save, posted, selected, {"before": _visible_state(before), "after": _visible_state(after)}, verdict, reason)


def _visible_state(state):
    if state is None:
        return None
    return {key: value for key, value in state.items() if key not in {"seen_reference_hashes", "owners"}}
