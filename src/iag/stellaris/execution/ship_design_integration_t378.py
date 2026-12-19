"""Complete design save/update on the existing department/constraint lane.

No process, Native, transport, permission or save-file IO. The actor's catalog
supplies candidates and replacement evidence; Native receives only a new value.
"""
from __future__ import annotations

from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.ship_profiles import _design_profile, quoted_value
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .ship_design_actions_t378 import catalog_state
from .ship_design_targets_t378 import PLAYER_SHIP_OWNER_TYPE, WINDOWS_462
from .ship_design_integration_t378_targets import (COMMAND, CREATE, UPDATE, TARGET_MODELS,
    MAXIMUM_BINDING_DOCUMENT, CompleteBlueprintT378, object_schema, encode_blueprint, decode_value)

BASIS_SCHEMA = "ogas.ship_design_value_basis.t378.29.v1"


def target_for(action, target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode="json")


def replacement_key(blueprint):
    return [blueprint["name"], blueprint["role"], blueprint["fleet_specialization_tag"],
            [stage["ship_size"] for stage in blueprint["growth_stages"]]]


def owned_catalog(index, owner, *, selected_ids=None):
    """Observe owned membership, complete supported values and selection basis."""
    from .ship_design_value_models_t378 import complete_owned_blueprint
    state = catalog_state(index, owner)
    if state is None or state["design_ids"] is None:
        raise ValueError("ship_design_owned_catalog_unobserved")
    designs = index.optional_numeric_map("ship_design")
    entries = {}
    for design_id in state["design_ids"]:
        if selected_ids is not None and design_id not in selected_ids:
            continue
        raw = designs.get(design_id)
        if raw is None:
            raise ValueError("ship_design_owned_catalog_entry_missing")
        profile = _design_profile(design_id, raw)
        key = [profile["name_key"], quoted_value(raw, "role") or "",
               quoted_value(raw, "fleet_specialization_tag") or "",
               [stage["ship_size"] for stage in profile["growth_stages"]]]
        try:
            value = CompleteBlueprintT378.model_validate(
                complete_owned_blueprint(index, owner, design_id).model_dump(mode="json"))
        except ValueError as error:
            # Unsupported saved representations remain visible as such. They
            # cannot become copy/update candidates by silently dropping fields.
            entries[str(design_id)] = {"replacement_key": key, "blueprint": None,
                                       "unavailable_reason": str(error)}
        else:
            entries[str(design_id)] = {"replacement_key": replacement_key(value.model_dump(mode="json")),
                                       "blueprint": value.model_dump(mode="json")}
    return {"design_ids": list(state["design_ids"]), "entries": entries}


def _eligible(action, selected, before):
    wanted = replacement_key(selected["blueprint"])
    matching = [int(i) for i, row in before["entries"].items() if row["replacement_key"] == wanted]
    if action == CREATE:
        return not matching
    old = before["entries"].get(str(selected["design_id"]))
    return (old is not None and old["blueprint"] is not None
            and matching == [selected["design_id"]])


def _saved_actor(saved, owner):
    if not saved.same_version or saved.actor != owner or saved.visible["country_id"] != owner:
        raise ValueError("ship_design_snapshot_actor_or_version_mismatch")


def _new_name(blueprint, before):
    names = {row["replacement_key"][0] for row in before["entries"].values()}
    stem = blueprint["name"][:140]
    # At most |catalog names| collisions: this supplies a name, never an ID.
    for suffix in range(len(names) + 2):
        name = stem + (" Copy" if suffix == 0 else f" Copy {suffix}")
        if name not in names:
            return name
    raise ValueError("ship_design_copy_name_unavailable")


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if (action not in TARGET_MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("ship_design_value_candidate_request_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]), where)
    rows, already = [], []
    if saved.same_version:
        _saved_actor(saved, saved.actor)
        before = owned_catalog(saved.snapshot.index, saved.actor)
        if wanted is not None:
            probes = [wanted]
        else:
            probes = []
            for design_id, row in before["entries"].items():
                if row["blueprint"] is None:
                    continue
                value = row["blueprint"]
                probes.append({"blueprint": {**value, "name": _new_name(value, before)}} if action == CREATE
                              else {"design_id": int(design_id), "blueprint": value})
        for selected in probes:
            if not matches_where(selected, where) or not _eligible(action, selected, before):
                continue
            if action == UPDATE and before["entries"][str(selected["design_id"])]["blueprint"] == selected["blueprint"]:
                already.append(selected)
                continue
            rows.append({"parameters": selected, "evidence": {
                "ownership_source": "country.ship_design_collection",
                "declared_basis": before["entries"].get(str(selected.get("design_id"))),
                "one_time_cost_status": "unknown", "time_status": "unknown",
            }})
            if len(rows) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": len(rows) > limit, "already_in_effect": already}


def bindings(action, target, owner, index, catalog=None):
    from .native_runtime import NativeProbeBinding
    selected = target_for(action, target)
    if not _eligible(action, selected, owned_catalog(index, owner)):
        raise ValueError("ship_design_value_catalog_replacement_mismatch")
    if catalog is not None and (catalog.build_id != WINDOWS_462
            or "ship_design_value" not in catalog.constraint_storage_kinds):
        raise ValueError("ship_design_value_runtime_support_missing")
    wire = encode_blueprint(selected["blueprint"])
    result = (
        NativeProbeBinding(field="design", storage_kind="ship_design_value", reference_type="",
                           value=0, complete_value=wire),
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
        NativeProbeBinding(field="alliance", storage_kind="u32", reference_type="", value=0xFFFFFFFF),
        NativeProbeBinding(field="ship_owner_type", storage_kind="i32", reference_type="", value=PLAYER_SHIP_OWNER_TYPE),
        NativeProbeBinding(field="ignore_auto_gen", storage_kind="bool", reference_type="", value=0),
        NativeProbeBinding(field="update_upgrade_for_all_variants", storage_kind="bool", reference_type="", value=0),
    )
    # Account for names, kind tags, separators and ALL other bindings, retaining
    # exactly the existing total request envelope.
    document = "|".join(f"{b.field}~{b.storage_kind}~{b.complete_value if b.storage_kind == 'ship_design_value' else b.value}"
                        for b in result)
    if len(document) > MAXIMUM_BINDING_DOCUMENT:
        raise ValueError("ship_design_value_binding_document_exceeds_8192")
    return result


def parameters(action):
    from .native_runtime import NativeRuntimeParameter
    if action not in TARGET_MODELS:
        raise ValueError("ship_design_value_action_unsupported")
    result = [NativeRuntimeParameter(name="blueprint", parameter_type="object", required=True,
                                    description="Complete immutable ship design blueprint",
                                    object_schema=object_schema())]
    if action == UPDATE:
        result.insert(0, NativeRuntimeParameter(name="design_id", parameter_type="uint32", required=True,
                      description="Exact old actor-owned catalog identity", minimum=0, maximum=0xFFFFFFFE))
    return tuple(result)


def basis(action, target, owner, saved, **proof):
    selected = target_for(action, target)
    _saved_actor(saved, owner)
    before = owned_catalog(saved.snapshot.index, owner)
    if not _eligible(action, selected, before):
        raise ValueError("ship_design_value_catalog_replacement_mismatch")
    return {**proof, "schema": BASIS_SCHEMA, "action_type": action, "owner": owner,
            "target": selected, "before": before, "snapshot_id": saved.visible["snapshot_id"],
            "game_date": saved.visible["game_date"]}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    selected = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    valid = (proof.get("schema") == BASIS_SCHEMA and proof.get("owner") == owner
             and proof.get("action_type") == action and proof.get("target") == selected
             and proof.get("snapshot_id") and proof.get("game_date") == posted["game_date"]
             and post_date and save_date and save_date >= post_date and isinstance(before, dict))
    after = None
    if valid and _eligible(action, selected, before):
        index = save.get("index") or WorldStateIndex(save["gamestate"])
        state = catalog_state(index, owner)
        if state is not None and state["design_ids"] is not None:
            after = {"design_ids": state["design_ids"], "entries": {}}
            for design_id in set(state["design_ids"]) - set(before["design_ids"]):
                try:
                    row = owned_catalog(index, owner, selected_ids={design_id})["entries"][str(design_id)]
                except ValueError as error:
                    row = {"blueprint": None, "unavailable_reason": str(error)}
                after["entries"][str(design_id)] = row
    verified, reason, identity = None, "ship_design_value_effect_evidence_incomplete", None
    if after is not None:
        new = [int(i) for i, row in after["entries"].items()
               if int(i) not in before["design_ids"] and row["blueprint"] == selected["blueprint"]]
        retired = action == CREATE or selected["design_id"] not in after["design_ids"]
        if len(new) == 1 and retired:
            verified, identity = True, new[0]
            reason = "complete_design_added_to_actor_catalog" if action == CREATE else "old_catalog_identity_replaced_by_complete_design"
        else:
            verified = False if save_date > post_date else None
            reason = "ship_design_value_declared_catalog_effect_unconfirmed"
    return _evidence(save, posted, selected, {"before": before, "after": after,
                     "new_catalog_design_id": identity}, verified, reason)
