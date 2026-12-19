"""Current actor council/trait probes, exact native fields and save effects.

Unlock resolves a current CGovernmentCouncilorType definition. Add-to-council
binds an existing owned seat and owned leader, and is a distinct recovered
command from the existing assign_leader path. Trait choice starts with the
saved leader's explicit available_trait pool, then uses Native validation.
"""
from __future__ import annotations
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from .blocker_actions import BlockerSaveIndex, _id, _parse, _refs, _section, _string
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_candidates import relation_unknown_fallback
from .council_governance_t378_targets import (
    AddCouncilPositionTargetT378, SelectLeaderTraitTargetT378, UnlockCouncilPositionTargetT378,
)
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter

UNLOCK = "unlock_council_position"
ADD = "add_council_position"
TRAIT = "select_leader_trait"
MODELS = {UNLOCK: UnlockCouncilPositionTargetT378, ADD: AddCouncilPositionTargetT378,
          TRAIT: SelectLeaderTraitTargetT378}
COMMANDS = {UNLOCK: "unlock_council_position_command", ADD: "add_to_council_command",
            TRAIT: "add_trait_from_pool_command"}


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("council_governance_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _government(index, owner):
    raw = index.numeric_map("country").get(owner)
    return _section(_parse(raw), "government") if raw else None


def _position_map(index):
    raw = index.optional_section("council_positions")
    if not raw:
        return {}
    rows = _section(_parse(raw), "council_positions")
    return BlockerSaveIndex._map(rows) if rows is not None else {}


def _owned_positions(index, owner):
    government = _government(index, owner)
    if government is None:
        return None
    # The a69 government omits its empty council membership list. Keep
    # nonempty membership and position-country checks exactly as before.
    membership = _refs(government, "council_positions")
    result = {}
    for ref, raw in _position_map(index).items():
        if not raw or ref not in membership:
            continue
        row = _parse(raw)
        key = _string(row.one("type"))
        if _id(row.one("country")) == owner and key:
            result[ref] = {"type": key, "leader_id": _id(row.one("leader"))}
    return result


def _leader(index, owner, identity):
    raw = index.optional_numeric_map("leaders").get(identity)
    if not raw:
        return None
    row = _parse(raw)
    return row if _id(row.one("country")) == owner else None


def _traits(leader):
    keys = [_string(v) for k, v in leader.entries if k == "traits"]
    # The retained 4.6.2 format repeats scalar `traits`; do not interpret a
    # guessed aggregate or portrait/design trait as the current owned trait.
    return keys if all(isinstance(k, str) and k for k in keys) else None


def available_traits(leader):
    """The repeated saved choice pool, distinct from already owned traits."""
    keys = [_string(value) for key, value in leader.entries if key == "available_trait"]
    return list(dict.fromkeys(keys)) if all(isinstance(key, str) and key for key in keys) else None


def _pool_contains(index, owner, target):
    leader = _leader(index, owner, target["leader_id"])
    return leader is not None and target["trait_key"] in (available_traits(leader) or [])


def measure(action, target, owner, index):
    target = target_for(action, target)
    if action in (UNLOCK, ADD):
        positions = _owned_positions(index, owner)
        if positions is None:
            return None
        if action == UNLOCK:
            return {"positions": [{"council_position_id": ref, **row} for ref, row in positions.items()]}
        seat = positions.get(target["council_position_id"])
        if seat is None or _leader(index, owner, target["leader_id"]) is None:
            return None
        return dict(seat)
    if not index.numeric_map("country").get(owner):
        return None
    leader = _leader(index, owner, target["leader_id"])
    if leader is None:
        return None
    traits = _traits(leader)
    return {"traits": traits} if traits is not None else None


def _probeable(action, target, current):
    if current is None:
        return False
    if action == UNLOCK:
        return target["council_position_type"] not in {s["type"] for s in current["positions"]}
    if action == ADD:
        return current["leader_id"] != target["leader_id"]
    return target["trait_key"] not in current["traits"]


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    if not _probeable(action, target, measure(action, target, owner, index)):
        raise ValueError("council_target_absent_foreign_or_already_in_effect")
    if action == TRAIT and not _pool_contains(index, owner, target):
        raise ValueError("leader_trait_not_in_current_saved_choice_pool")
    if action == ADD:
        return (
            NativeProbeBinding(field="council_position", storage_kind="ref", reference_type="CCouncilPosition",
                               value=target["council_position_id"]),
            NativeProbeBinding(field="leader", storage_kind="ref", reference_type="CLeader", value=target["leader_id"]),
        )
    rows = [NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner)]
    if action == UNLOCK:
        rows.append(NativeProbeBinding(field="council_position", storage_kind="definition_pointer",
                                       reference_type="CGovernmentCouncilorType", value=0,
                                       text_value=target["council_position_type"]))
    else:
        rows.extend((
            NativeProbeBinding(field="leader", storage_kind="ref", reference_type="CLeader", value=target["leader_id"]),
            NativeProbeBinding(field="trait", storage_kind="string", reference_type="", value=0,
                               text_value=target["trait_key"]),
        ))
    return tuple(rows)


def parameters(action):
    if action not in MODELS:
        raise ValueError("council_governance_action_not_implemented")
    rows = []
    for key, field in MODELS[action].model_json_schema()["properties"].items():
        opts = ({"type": "string", "maximum_length": field["maxLength"]} if field["type"] == "string" else
                {"type": "uint32", "minimum": field["minimum"], "maximum": field["exclusiveMaximum"]-1})
        rows.append(NativeRuntimeParameter(name=key, description=key, required=True, **opts))
    return tuple(rows)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or type(lots) is not int or lots != 1:
        raise ValueError("council_candidate_request_unsupported")
    if definition_key is not None or resource_key is not None:
        raise ValueError("council_use_typed_target_key_filter")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    rows, scanned, truncated, search_truncated = [], 0, False, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        probes = []
        if wanted is not None:
            probes = [wanted]
        elif action == UNLOCK:
            if where and "council_position_type" in where:
                probes = [{"council_position_type": where["council_position_type"]}]
        else:
            leaders = [ref for ref in index.optional_numeric_map("leaders") if _leader(index, owner, ref) is not None]
            if action == ADD:
                seats = _owned_positions(index, owner) or {}
                seat_ids = [ref for ref in seats if not where or "council_position_id" not in where
                            or ref == where["council_position_id"]]
                leader_ids = [ref for ref in leaders if not where or "leader_id" not in where
                              or ref == where["leader_id"]]
                # Saved actor domains propose research probes, not Native legality.
                page = relation_unknown_fallback(
                    ([(0, (("council_position_id", ref),)) for ref in seat_ids],
                     [(0, (("leader_id", ref),)) for ref in leader_ids]),
                    templated_exhausted=True, assess=lambda _: None,
                    candidate_limit=SCAN_ROW_CAP, search_limit=SCAN_ROW_CAP,
                )
                probes = (dict(values) for _, values in page["tuples"])
                search_truncated = page["search_truncated"]
            elif action == TRAIT:
                ids = [where["leader_id"]] if where and "leader_id" in where else leaders
                probes = ({"leader_id": ref, "trait_key": key}
                          for ref in ids
                          if (leader := _leader(index, owner, ref)) is not None
                          for key in available_traits(leader) or [])
        for probe in probes:
            if scanned == SCAN_ROW_CAP:
                truncated = True
                break
            scanned += 1
            if not matches_where(probe, where) or not _probeable(action, probe, measure(action, probe, owner, index)):
                continue
            if action == TRAIT and not _pool_contains(index, owner, probe):
                continue
            rows.append({"parameters": probe, "evidence": {
                "ownership": "current_actor_government_or_owned_seat_and_leader",
                "definition_source": "explicit_requested_key_resolved_by_current_native_database_or_pool",
                "eligibility": "saved_candidate_requires_current_native_validation",
                **({"choice_source": "saved_leader_available_trait"} if action == TRAIT else {}),
                "price_status": "unknown", "time_status": "unknown",
            }})
            if len(rows) > limit:
                truncated = True
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or search_truncated, "scan_rows": scanned,
            "scan_truncated": scanned == SCAN_ROW_CAP and (truncated or search_truncated)}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    return {"action_type": action, "target": target, "owner": owner,
            "before_game_date": saved.visible["game_date"], "snapshot_id": saved.visible["snapshot_id"],
            "before": measure(action, target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, error = proof.get("before"), None, None
    bound = (proof.get("action_type") == action and proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner) and _probeable(action, target, before))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        except ValueError as exc:
            error = str(exc)
    verdict, stage = None, None
    if after is not None:
        if action == UNLOCK:
            old_ids = {s["council_position_id"] for s in before["positions"]}
            if any(s["type"] == target["council_position_type"] and s["council_position_id"] not in old_ids
                   for s in after["positions"]):
                verdict, stage = True, "council_position_unlocked"
        elif action == ADD and after["type"] == before["type"] and after["leader_id"] == target["leader_id"]:
            verdict, stage = True, "council_position_leader_recorded"
        elif action == TRAIT and target["trait_key"] in after["traits"]:
            verdict, stage = True, "leader_trait_recorded"
    result = _evidence(save, posted, target, {"before": before, "after": after, "exact_target_binding": bool(bound),
                                            "read_error": error}, verdict,
                       "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if stage:
        result["effect_stage"] = stage
    return result
