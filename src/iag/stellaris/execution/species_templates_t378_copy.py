"""Copy full native species templates; read only declared visible configuration."""
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_candidates import relation_unknown_fallback
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .species_templates_t378 import catalog
from .species_templates_t378_copy_targets import CreateSpeciesTemplateCopyTargetT378, UpdateSpeciesTemplateCopyTargetT378

CREATE = "create_species_template"
UPDATE = "update_species_template"
MODELS = {CREATE: CreateSpeciesTemplateCopyTargetT378, UPDATE: UpdateSpeciesTemplateCopyTargetT378}
COMMANDS = {CREATE: "create_species_mod_template_command", UPDATE: "update_species_mod_template_command"}
# This is the declared visible configuration, not object IDs, history or caches.
CONFIG_FIELDS = ("name_list", "name", "plural", "adjective", "class", "portrait", "traits", "gender")


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("species_template_copy_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _canonical(value):
    if isinstance(value, list):
        return sorted([[key, _canonical(child)] for key, child in value], key=repr)
    return value


def configuration(raw):
    if not raw:
        return None
    fields = parse_clausewitz(raw, preserve_anonymous=True)
    values = {}
    for key in CONFIG_FIELDS:
        rows = [value for name, value in fields if name == key]
        if len(rows) > 1:
            raise ValueError("species_template_duplicate_configuration_field")
        values[key] = _canonical(rows[0]) if rows else None
    if not isinstance(values["class"], str) or not isinstance(values["portrait"], str) or not isinstance(values["traits"], list):
        return None
    return values


def owned(index, actor):
    raw = index.numeric_map("country").get(actor)
    if raw is None:
        return None
    fields = parse_clausewitz(raw, preserve_anonymous=True)
    values = [value for key, value in fields if key == "owned_species_refs"]
    refs = []
    if values:
        if len(values) != 1 or not isinstance(values[0], list):
            raise ValueError("species_template_owned_refs_invalid")
        for key, value in values[0]:
            if key != "__value__" or not isinstance(value, str) or not value.isdecimal() or int(value) >= 0xFFFFFFFF:
                raise ValueError("species_template_owned_refs_invalid")
            refs.append(int(value))
    return list(dict.fromkeys(refs+(catalog(index, actor) or [])))


def _before(action, target, actor, index):
    refs = owned(index, actor)
    templates = catalog(index, actor)
    db = index.optional_numeric_map("species_db")
    if refs is None or target["source_species_id"] not in refs:
        return None
    source = configuration(db.get(target["source_species_id"]))
    if source is None:
        return None
    if action == UPDATE:
        if target["species_id"] not in templates:
            return None
        previous = configuration(db.get(target["species_id"]))
        if previous is None or previous == source:
            return None
    return {"template_ids": list(dict.fromkeys(templates)), "configuration": source}


def bindings(action, target, actor, index, catalog=None):
    target = target_for(action, target)
    if _before(action, target, actor, index) is None:
        raise ValueError("species_template_copy_target_absent_foreign_or_unchanged")
    rows = [
        NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=actor),
        NativeProbeBinding(field="species", storage_kind="ref", reference_type="CSpecies",
                           value=target["source_species_id"] if action == CREATE else target["species_id"]),
        NativeProbeBinding(field="template", storage_kind="native_text_value", reference_type="", value=0,
                           text_value=str(target["source_species_id"])),
    ]
    if action == CREATE:
        rows.append(NativeProbeBinding(field="apply_template", storage_kind="bool", reference_type="", value=0))
    return tuple(rows)


def parameters(action):
    if action not in MODELS:
        raise ValueError("species_template_copy_action_not_implemented")
    return tuple(NativeRuntimeParameter(name=name, type="uint32", minimum=0, maximum=0xFFFFFFFE, required=True,
                                       description="Exact current actor species full reference")
                 for name in MODELS[action].model_fields)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if (action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("species_template_copy_candidate_request_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    rows, scanned, capped = [], 0, False
    if saved.same_version:
        actor, index = saved.visible["country_id"], saved.snapshot.index
        refs, templates = owned(index, actor) or [], catalog(index, actor) or []
        if wanted is not None:
            probes = [wanted]
        elif action == CREATE:
            probes = ({"source_species_id": source} for source in refs)
        else:
            # Independent saved domains remain unproven pending fresh Native IsValid.
            page = relation_unknown_fallback(
                ([(0, (("species_id", ref),)) for ref in templates],
                 [(0, (("source_species_id", ref),)) for ref in refs]),
                templated_exhausted=True, assess=lambda _: None,
                candidate_limit=SCAN_ROW_CAP, search_limit=SCAN_ROW_CAP,
            )
            probes = (dict(values) for _, values in page["tuples"])
            capped = page["search_truncated"]
        for probe in probes:
            if scanned == SCAN_ROW_CAP:
                capped = True
                break
            scanned += 1
            if matches_where(probe, where) and _before(action, probe, actor, index) is not None:
                rows.append({"parameters": probe, "evidence": {
                    "ownership": "current_actor_owned_species_and_template_catalog",
                    "configuration": "copy_complete_current_engine_species_value",
                    "price_status": "unknown", "time_status": "unknown",
                    "eligibility": "saved_candidate_requires_current_native_validation"}})
            if len(rows) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": capped or len(rows) > limit,
            "scan_rows": scanned, "scan_truncated": capped and scanned == SCAN_ROW_CAP}


def basis(action, target, actor, saved, **proof):
    target = target_for(action, target)
    return {"target": target, "owner": actor, "before_game_date": saved.visible["game_date"],
            "snapshot_id": saved.visible["snapshot_id"], "before": _before(action, target, actor, saved.snapshot.index)}


def read_effect(action, target, actor, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, matched, error = proof.get("before"), [], None
    bound = (proof.get("target") == target and proof.get("owner") == actor
             and baseline_date_matches(proof, posted, actor) and isinstance(before, dict)
             and isinstance(before.get("template_ids"), list) and isinstance(before.get("configuration"), dict))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            index = save.get("index") or WorldStateIndex(save["gamestate"])
            refs = catalog(index, actor)
            if refs is not None and (action != UPDATE or target["species_id"] not in refs):
                db = index.optional_numeric_map("species_db")
                matched = [ref for ref in refs if ref not in before["template_ids"]
                           and configuration(db.get(ref)) == before["configuration"]]
        except ValueError as exc:
            error = str(exc)
    verdict = True if matched else None
    result = _evidence(save, posted, target,
                       {"before": before, "new_template_ids": matched, "exact_target_binding": bool(bound), "read_error": error},
                       verdict, "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if verdict:
        result["effect_stage"] = "species_template_configuration_recorded"
    return result
