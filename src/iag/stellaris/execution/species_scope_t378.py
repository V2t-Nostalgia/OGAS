"""Current colony/species project scopes and exact declared save project effect."""
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .blocker_actions import _owned_colony, _parse, _refs
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_candidates import relation_unknown_fallback
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .species_templates_t378 import catalog
from .species_templates_t378_copy import owned, configuration
from .species_scope_t378_targets import (
    SpeciesColonyScopeTargetT378, ApplySpeciesTemplateTargetT378, CreateAndApplySpeciesTemplateTargetT378)

APPLY = "apply_species_template"
INLINE = "create_and_apply_species_template"
UPLIFT = "uplift_species"
MODELS = {APPLY: ApplySpeciesTemplateTargetT378, INLINE: CreateAndApplySpeciesTemplateTargetT378,
          UPLIFT: SpeciesColonyScopeTargetT378}
COMMANDS = {APPLY: "create_species_mod_special_project", INLINE: "create_species_mod_and_start_special_project",
            UPLIFT: "begin_uplifting_command"}


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("species_scope_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _one(entries, key, default=None):
    rows = [v for k, v in entries if k == key]
    if len(rows)>1:
        raise ValueError("species_scope_duplicate_field:"+key)
    return rows[0] if rows else default


def _id(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and int(value)<0xFFFFFFFF else None


def projects(index, actor):
    raw = index.numeric_map("country").get(actor)
    if raw is None:
        return None
    fields = parse_clausewitz(raw, preserve_anonymous=True)
    rows = []
    for key, value in _one(fields, "events", []):
        if key!="special_project" or not isinstance(value,list):
            continue
        id_, convert = _id(_one(value,"id")), _id(_one(value,"convert_to"))
        if id_ is None:
            continue
        scopes = []
        for kind, scope in (_one(value,"species",[]) if convert is not None else []):
            if kind!="__block__" or not isinstance(scope,list):
                raise ValueError("species_project_scope_expected_anonymous_value")
            species, planet = _id(_one(scope,"species")), _id(_one(scope,"planet"))
            if species is None or planet is None:
                raise ValueError("species_project_scope_invalid_refs")
            scopes.append({"species_id":species,"planet_id":planet})
        rows.append({"project_id":id_,"convert_to":convert,"scopes":scopes})
    return rows


def scopes(index, actor):
    db = index.optional_numeric_map("species_db")
    for colony, raw in index.numeric_map("colony").items():
        if not raw:
            continue
        current = _owned_colony(index,actor,colony)
        if current is None:
            continue
        for species in _refs(_parse(raw),"species_refs"):
            if db.get(species):
                yield {"source_colony_id":colony,"species_id":species,"planet_id":current[0]}


def _before(action, target, actor, index):
    source = next((r for r in scopes(index,actor) if r["source_colony_id"]==target["source_colony_id"]
                   and r["species_id"]==target["species_id"]),None)
    if source is None:
        return None
    db = index.optional_numeric_map("species_db")
    templates = catalog(index,actor)
    if action==APPLY and (target["template_species_id"] not in (templates or [])
                          or not db.get(target["template_species_id"])):
        return None
    config = None
    if action==INLINE:
        if target["source_species_id"] not in (owned(index,actor) or []):
            return None
        config = configuration(db.get(target["source_species_id"]))
        if config is None:
            return None
    records = projects(index,actor)
    return {"project_ids":[r["project_id"] for r in records], "template_ids":templates,
            # Legacy serialized key "planet" is a CColony ref for modification projects.
            # Uplifting is outside this correction and retains its existing basis.
            "scope":{"species_id":source["species_id"],"planet_id":(
                source["planet_id"] if action==UPLIFT else source["source_colony_id"])},
            "configuration":config}


def bindings(action, target, actor, index, catalog=None):
    target = target_for(action,target)
    before = _before(action,target,actor,index)
    if before is None:
        raise ValueError("species_project_target_absent_foreign_or_stale")
    rows = [NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=actor)]
    if action==UPLIFT:
        rows.append(NativeProbeBinding(field="species",storage_kind="ref",reference_type="CSpecies",value=target["species_id"]))
    else:
        if action==APPLY:
            rows.append(NativeProbeBinding(field="template",storage_kind="ref",reference_type="CSpecies",value=target["template_species_id"]))
        else:
            rows.append(NativeProbeBinding(field="template",storage_kind="native_text_value",reference_type="",value=0,
                                           text_value=str(target["source_species_id"])))
        rows.append(NativeProbeBinding(field="species",storage_kind="native_text_value",reference_type="",value=0,
                                       text_value=f'{target["species_id"]}.{target["source_colony_id"]}'))
    return tuple(rows)


def parameters(action):
    if action not in MODELS:
        raise ValueError("species_scope_action_not_implemented")
    return tuple(NativeRuntimeParameter(name=name,type="uint32",minimum=0,maximum=0xFFFFFFFE,required=True,
                                       description="Exact current actor colony/species full reference")
                 for name in MODELS[action].model_fields)


def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if (action not in MODELS or type(limit)is not int or not 1<=limit<=SCAN_ROW_CAP or type(lots)is not int
            or lots!=1 or definition_key is not None or resource_key is not None):
        raise ValueError("species_scope_candidate_request_unsupported")
    wanted = target_for(action,target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]),where)
    rows,scanned,capped=[],0,False
    if saved.same_version:
        actor,index=saved.visible["country_id"],saved.snapshot.index
        if wanted is not None:
            probes=[wanted]
        else:
            if action==UPLIFT:
                probes=({"source_colony_id":r["source_colony_id"],"species_id":r["species_id"]} for r in scopes(index,actor))
            else:
                refs=(catalog(index,actor) if action==APPLY else owned(index,actor)) or []
                field="template_species_id" if action==APPLY else "source_species_id"
                # Keep each full colony/species scope together in one domain.
                page = relation_unknown_fallback(
                    ([(0, (("source_colony_id", r["source_colony_id"]), ("species_id", r["species_id"])))
                      for r in scopes(index, actor)],
                     [(0, ((field, ref),)) for ref in refs]),
                    templated_exhausted=True, assess=lambda _: None,
                    candidate_limit=SCAN_ROW_CAP, search_limit=SCAN_ROW_CAP,
                )
                probes=(dict(values) for _,values in page["tuples"])
                capped=page["search_truncated"]
        for probe in probes:
            if scanned==SCAN_ROW_CAP:
                capped=True
                break
            scanned+=1
            if matches_where(probe,where) and _before(action,probe,actor,index) is not None:
                rows.append({"parameters":probe,"evidence":{"ownership":"current_actor_colony_and_exact_species",
                    "eligibility":"saved_candidate_requires_current_native_validation",
                    "uplift_eligibility":"current_engine_IsValid" if action==UPLIFT else None,
                    "price_status":"unknown","time_status":"unknown"}})
            if len(rows)>limit:
                break
    return {"schema":"saved_department_candidates.v1","action_type":action,
        "status":"observed" if saved.same_version else "rules_version_mismatch",
        "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
        "authority":"saved_candidate_requires_current_native_validation","candidates":rows[:limit],
        "truncated":capped or len(rows)>limit,"scan_rows":scanned,"scan_truncated":capped and scanned==SCAN_ROW_CAP}


def basis(action,target,actor,saved,**proof):
    target=target_for(action,target)
    return {"target":target,"owner":actor,"before_game_date":saved.visible["game_date"],
            "snapshot_id":saved.visible["snapshot_id"],"before":_before(action,target,actor,saved.snapshot.index)}


def read_effect(action,target,actor,save,posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target=target_for(action,target)
    proof=posted.get("department_effect_basis") or {}
    before,matched,error=proof.get("before"),[],None
    bound=(proof.get("target")==target and proof.get("owner")==actor and baseline_date_matches(proof, posted, actor)
           and isinstance(before,dict) and isinstance(before.get("project_ids"),list) and isinstance(before.get("scope"),dict))
    if bound and action==INLINE:
        bound=isinstance(before.get("configuration"),dict) and isinstance(before.get("template_ids"),list)
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    if bound and all(dates) and dates[1]>=dates[0]:
        try:
            index=save.get("index") or WorldStateIndex(save["gamestate"])
            conversions={target["template_species_id"]} if action==APPLY else {target["species_id"]}
            if action==INLINE:
                db=index.optional_numeric_map("species_db")
                conversions={ref for ref in (catalog(index,actor) or []) if ref not in before["template_ids"]
                             and configuration(db.get(ref))==before["configuration"]}
            matched=[row for row in (projects(index,actor) or []) if row["project_id"] not in before["project_ids"]
                     and row["convert_to"] in conversions and before["scope"] in row["scopes"]]
        except ValueError as exc:
            error=str(exc)
    verdict=True if matched else None
    result=_evidence(save,posted,target,{"before":before,"new_projects":matched,"exact_target_binding":bool(bound),
                                       "read_error":error},verdict,
                     "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if verdict:
        result["effect_stage"]="species_modification_project_recorded"
    return result
