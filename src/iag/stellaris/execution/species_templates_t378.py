"""Actor template catalog, exact delete binding and declared catalog effect."""
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .species_templates_t378_targets import DeleteSpeciesTemplateTargetT378

DELETE = "delete_species_template"
MODELS = {DELETE: DeleteSpeciesTemplateTargetT378}
COMMANDS = {DELETE: "delete_species_mod_template_command"}


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("species_template_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def catalog(index, owner):
    """Only the current actor's serializer-defined template membership."""
    raw = index.numeric_map("country").get(owner)
    if raw is None:
        return None
    fields = parse_clausewitz(raw, preserve_anonymous=True)
    values = [value for key, value in fields if key == "species_templates_ref"]
    if not values:
        return []
    if len(values) != 1 or not isinstance(values[0], list):
        raise ValueError("species_template_catalog_invalid")
    refs = []
    for key, value in values[0]:
        if (key != "__value__" or not isinstance(value, str) or not value.isdecimal()
                or int(value) >= 0xFFFFFFFF):
            raise ValueError("species_template_catalog_requires_full_refs")
        refs.append(int(value))
    return refs


def _current_target(index, owner, target):
    refs = catalog(index, owner)
    return (refs is not None and target["species_id"] in refs
            and bool(index.optional_numeric_map("species_db").get(target["species_id"])))


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    if not _current_target(index, owner, target):
        raise ValueError("species_template_absent_foreign_or_stale")
    return (
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
        NativeProbeBinding(field="species", storage_kind="ref", reference_type="CSpecies", value=target["species_id"]),
    )


def parameters(action):
    if action not in MODELS:
        raise ValueError("species_template_action_not_implemented")
    return (NativeRuntimeParameter(name="species_id", type="uint32", minimum=0, maximum=0xFFFFFFFE,
                                   required=True, description="Exact current actor template species full reference"),)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if (action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("species_template_candidate_request_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    rows, scanned, exhausted = [], 0, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        refs = catalog(index, owner)
        probes = [wanted] if wanted is not None else ({"species_id": ref} for ref in dict.fromkeys(refs or []))
        for probe in probes:
            if scanned == SCAN_ROW_CAP:
                exhausted = True
                break
            scanned += 1
            if matches_where(probe, where) and _current_target(index, owner, probe):
                rows.append({"parameters": probe, "evidence": {
                    "ownership": "current_actor_species_templates_ref",
                    "price_status": "unknown", "time_status": "unknown",
                    "eligibility": "saved_candidate_requires_current_native_validation"}})
            if len(rows) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": exhausted or len(rows) > limit,
            "scan_rows": scanned, "scan_truncated": exhausted}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    return {"target": target, "owner": owner, "before_game_date": saved.visible["game_date"],
            "snapshot_id": saved.visible["snapshot_id"],
            "before": {"catalog_contains_target": bool(_current_target(saved.snapshot.index, owner, target))}}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, error = proof.get("before"), None, None
    bound = (proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner)
             and isinstance(before, dict) and before.get("catalog_contains_target") is True)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            refs = catalog(save.get("index") or WorldStateIndex(save["gamestate"]), owner)
            if refs is not None:
                after = {"catalog_contains_target": target["species_id"] in refs}
        except ValueError as exc:
            error = str(exc)
    verdict = True if after is not None and after["catalog_contains_target"] is False else None
    result = _evidence(save, posted, target,
                       {"before": before, "after": after, "exact_target_binding": bool(bound), "read_error": error},
                       verdict, "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if verdict:
        result["effect_stage"] = "species_template_removed_from_actor_catalog"
    return result
