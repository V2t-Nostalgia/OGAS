"""Remaining identity actions, exact selected country title records and names."""
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from . import identity_actions_t378 as base
from .identity_actions_t378_targets import COMMANDS, target_data, descriptor_rows as original_rows
from .identity_actions_t378_followup_fields import RULER_KEYS, COUNCIL_TITLES, COUNCIL_ENTRY_KEYS
from .native_runtime import NativeProbeBinding

ACTIONS = ("rename_species", "rename_faction", "rename_council_titles", "rename_ruler_titles")
READY_ACTIONS = tuple(COMMANDS)
ACTORS = {"rename_species":"identity_t378.current_player", "rename_faction":"object_country.faction",
          "rename_council_titles":"object_country.council_position", "rename_ruler_titles":"country"}


def descriptor_rows():
    for row in original_rows():
        if row["action_type"] in ACTIONS:
            row["actor_field"] = ACTORS[row["action_type"]]
            for key, method in (("candidate_source","candidates"),("binding_builder","bindings"),
                                ("effect_basis","basis"),("effect_reader","read_effect")):
                row[key] = "iag.stellaris.execution.identity_actions_t378_followup:" + method
        yield row


def council_key(target,index):
    row = base.record("rename_council_titles",target,0,index)
    key = base.one(row,"type")
    return key if isinstance(key,str) else None


def measure(action,target,owner,index):
    if action not in ("rename_ruler_titles","rename_council_titles"):
        return base.measure(action,target,owner,index)
    country = base.fields(index.numeric_map("country").get(owner))
    if not country:
        return None
    if action=="rename_ruler_titles":
        keys=RULER_KEYS[str(int(target["heir"]))]
        return {side:base.name_value(base.one(country,key)) for side,key in keys.items()}
    key=council_key(target,index)
    if key is None:
        return None
    selected=[]
    records=base.one(country,COUNCIL_TITLES,[])
    for kind,entry in records:
        if kind=="__block__" and isinstance(entry,list) and base.one(entry,COUNCIL_ENTRY_KEYS[0])==key:
            selected.append(entry)
    if len(selected)>1:
        raise ValueError("duplicate current custom council title definition")
    entry=selected[0] if selected else []
    return {"definition":key,"male":base.one(entry,COUNCIL_ENTRY_KEYS[1]),
            "female":base.one(entry,COUNCIL_ENTRY_KEYS[2])}


def candidates(action,saved,**query):
    # Base candidate enumeration retains full refs and performs no invented
    # species-wide ownership rejection on an exact current Native target.
    result=base.candidates(action,saved,**query)
    retained=[]
    for candidate in result["candidates"]:
        before=measure(action,candidate["parameters"],saved.visible["country_id"],saved.snapshot.index)
        candidate["evidence"].update(before=before,dispatch="prepared_native_path",
                                     unavailable_reason=None)
        if before is not None:
            retained.append(candidate)
    result["candidates"]=retained
    return result


def bindings(action,target,owner,index,catalog=None):
    target=target_data(action,target)
    if action not in ACTIONS:
        return base.bindings(action,target,owner,index,catalog)
    if measure(action,target,owner,index) is None:
        raise ValueError("identity_current_saved_target_missing")
    out=[]
    if action=="rename_ruler_titles":
        out.append(NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=owner))
    else:
        key,field,typ,_=base.REF_FIELDS[action]
        out.append(NativeProbeBinding(field=field,storage_kind="ref",reference_type=typ,value=target[key]))
    if action in ("rename_ruler_titles","rename_council_titles"):
        for field,key in (("male","male_title"),("female","female_title")):
            out.append(NativeProbeBinding(field=field,
                storage_kind="string" if action=="rename_council_titles" else "native_text_value",
                reference_type="",value=0,text_value=target[key]))
        if action=="rename_ruler_titles":
            out.append(NativeProbeBinding(field="heir",storage_kind="bool",reference_type="",value=int(target["heir"])))
    else:
        for field,key in (("name","new_name"),("plural","new_plural"),("adjective","new_adjective")):
            if key in target:
                out.append(NativeProbeBinding(field=field,storage_kind="native_text_value",
                                              reference_type="",value=0,text_value=target[key]))
    return tuple(out)


def basis(action,target,owner,saved,**proof):
    target=target_data(action,target)
    return {"action":action,"owner":owner,"target":target,"before_game_date":saved.visible["game_date"],
            "before":measure(action,target,owner,saved.snapshot.index)}


def match(action,target,after):
    if after is None:
        return None
    if action=="rename_ruler_titles":
        return True if all(after[side] and after[side]["key"]==target[side+"_title"]
                           and after[side]["literal"] is True for side in ("male","female")) else None
    if action=="rename_council_titles":
        return True if all(after[side]==target[side+"_title"] for side in ("male","female")) else None
    return base.declared_match(action,target,after)


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target=target_data(action,target)
    proof=posted.get("department_effect_basis") or {}
    bound=(proof.get("action")==action and proof.get("owner")==owner and proof.get("target")==target
           and baseline_date_matches(proof, posted, owner) and proof.get("before") is not None)
    after,verdict=None,None
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    if bound and all(dates) and dates[1]>=dates[0]:
        after=measure(action,target,owner,save.get("index") or WorldStateIndex(save["gamestate"]))
        if action!="rename_council_titles" or (after and after["definition"]==proof["before"]["definition"]):
            verdict=match(action,target,after)
    return _evidence(save,posted,target,{"after":after,"exact_target_binding":bound},verdict,
                     "identity_declared_name_observed" if verdict else "identity_name_unconfirmed")
