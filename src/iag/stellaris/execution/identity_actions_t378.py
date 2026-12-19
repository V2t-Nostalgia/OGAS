"""Save-backed literal name changes; only the exact declared name is read."""
from __future__ import annotations
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.fleet_profiles import owned_fleet_ids, integer_values, optional_section
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .identity_actions_t378_targets import COMMANDS, INSPECT_ONLY, READY_ACTIONS, target_models, target_data

REF_FIELDS={
    "rename_fleet":("fleet_id","fleet","CFleet","fleet"),
    "rename_ship":("ship_id","ship","CShip","ships"),
    "rename_planet":("planet_id","planet","CPlanet","planets"),
    "rename_system":("system_id","system","CGalacticObject","galactic_object"),
    "rename_leader":("leader_id","leader","CLeader","leaders"),
    "rename_species":("species_id","species","CSpecies","species_db"),
    "rename_army":("army_id","army","CArmy","army"),
    "rename_sector":("sector_id","sector","CSector","sectors"),
    "rename_faction":("faction_id","faction","CPopFaction","pop_factions"),
    "rename_council_titles":("council_position_id","council_position","CCouncilPosition","council_position"),
    "rename_waystation_network":("waystation_network_id","waystation_network","CWaystationNetwork","waystation_networks"),
}


def one(entries,key,default=None):
    values=[v for k,v in entries if k==key]
    if len(values)>1:
        raise ValueError("duplicate saved identity field:"+key)
    return values[0] if values else default


def fields(raw):
    return parse_clausewitz(raw or "",preserve_anonymous=True)


def ref(v):
    return int(v) if isinstance(v,str) and v.isdecimal() and int(v)<0xFFFFFFFF else None


def objects(index,section):
    if section=="council_position":
        from iag.stellaris.state.planet_profiles import parse_numeric_map
        return parse_numeric_map(optional_section(index.optional_section("council_positions"),"council_positions"))
    return index.planets() if section=="planets" else index.optional_numeric_map(section)


def record(action,target,owner,index):
    if action in ("rename_country","rename_ruler_titles"):
        return fields(index.numeric_map("country").get(owner))
    key,_,_,section=REF_FIELDS[action]
    return fields(objects(index,section).get(target[key]))


def name_value(value):
    if not isinstance(value,list):
        return None
    key=one(value,"key")
    if not isinstance(key,str):
        return None
    return {"key":key,"literal":one(value,"literal","no")=="yes",
            "variables":one(value,"variables",[])}


def measure(action,target,owner,index):
    row=record(action,target,owner,index)
    if not row:
        return None
    if action=="rename_species":
        return {k:name_value(one(row,k)) for k in ("name","plural","adjective")}
    if action=="rename_council_titles":
        # Scene path remains inspect-only until the actual save scope is bound.
        return {k:one(row,k) for k in ("male","female")}
    if action=="rename_ruler_titles":
        # Country-government title keys require their concrete save producer;
        # no whole-world field search is used to manufacture a confirmation.
        return {"male":None,"female":None,"heir":target["heir"],
                "reader_unavailable":"country government ruler/heir title save path not yet bound"}
    value=one(row,"name")
    if action=="rename_leader" and isinstance(value,list):
        value=one(value,"full_names")
    return {"name":name_value(value)}


def scope_ids(action,owner,index):
    country=fields(index.numeric_map("country").get(owner))
    if action in ("rename_country","rename_ruler_titles"):
        return [None]
    if action=="rename_fleet":
        # Candidate source only. Exact targets are still judged by the engine's
        # controller predicate, not an adapter-wide ownership restriction.
        return owned_fleet_ids(index.numeric_map("country").get(owner,""))
    if action=="rename_ship":
        fleets=index.optional_numeric_map("fleet")
        return [s for f in scope_ids("rename_fleet",owner,index)
                for s in integer_values(fleets.get(f) or "","ships")]
    if action=="rename_leader":
        return [ref(v) for k,v in one(country,"owned_leaders",[]) if k=="__value__" and ref(v) is not None]
    if action=="rename_sector":
        own=one(one(country,"sectors",[]),"owned",[])
        return [ref(v) for k,v in own if k=="__value__" and ref(v) is not None]
    if action=="rename_species":
        return [ref(v) for k,v in one(country,"owned_species_refs",[]) if k=="__value__" and ref(v) is not None]
    if action=="rename_planet":
        # Actual CPlanet IDs are obtained through the saved CColony -> Planet
        # reverse ref; a country owned_planets list contains colony refs in 4.6.
        colonies=set(integer_values(index.numeric_map("country").get(owner,""),"owned_planets"))
        return [p for p,raw in index.planets().items() if raw and ref(one(fields(raw),"colony")) in colonies]
    if action=="rename_system":
        planets=index.planets()
        return sorted({ref(one(one(fields(planets[p]),"coordinate",[]),"origin"))
                       for p in scope_ids("rename_planet",owner,index)}-{None})
    if action=="rename_waystation_network":
        # Saved network objects do not serialize an owner in this fixture.
        # Preserve the game's country/network predicate instead of inventing
        # an adapter ownership relation or substituting a colony/system ID.
        return [identity for identity,raw in objects(index,"waystation_networks").items() if raw]
    key,_,_,section=REF_FIELDS[action]
    return [identity for identity,raw in objects(index,section).items()
            if raw and any(ref(one(fields(raw),f))==owner for f in ("owner","country"))]


def parameters(action):
    result=[]
    for name,item in target_models()[action].model_json_schema()["properties"].items():
        kind=item["type"]
        kw=({"type":"native_text","maximum_length":512} if kind=="string" else
            {"type":"boolean"} if kind=="boolean" else {"type":"uint32","minimum":0,"maximum":0xFFFFFFFE})
        result.append(NativeRuntimeParameter(name=name,description=name,required=True,**kw))
    return tuple(result)


def candidates(action,saved,**query):
    owner,index=saved.visible["country_id"],saved.snapshot.index
    exact=target_data(action,query["target"]) if query.get("target") is not None else None
    where=query.get("where") or {}
    caller=query.get("caller_values") or {}
    values=dict(where,**caller)
    unknown=set(values)-set(target_models()[action].model_fields)
    if unknown:
        raise ValueError("unknown identity target fields:"+",".join(sorted(unknown)))
    domain=[]
    if exact is not None:
        domain=[exact]
    elif all(k in values for k in target_models()[action].model_fields if k.endswith("name") or "title" in k or k.startswith("new_")):
        for identity in scope_ids(action,owner,index):
            value=dict(values)
            if action in REF_FIELDS:
                value[REF_FIELDS[action][0]]=identity
            if action=="rename_ruler_titles" and "heir" not in value:
                continue
            domain.append(target_data(action,value))
            if len(domain)>=256:
                break
    rows=[]
    if saved.same_version:
        for value in domain:
            before=measure(action,value,owner,index)
            if before is not None:
                rows.append({"parameters":value,"evidence":{"before":before,
                    "eligibility":"current save reference; current Native predicate required",
                    "dispatch":"inspect_only" if action in INSPECT_ONLY else "prepared_native_path",
                    "unavailable_reason":INSPECT_ONLY.get(action),
                    "price_status":"unknown"}})
    limit=query.get("limit",8)
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation",
            "candidates":rows[:limit],"scan_rows":len(domain),"scan_truncated":len(domain)>=256,
            "truncated":len(rows)>limit or len(domain)>=256}


def bindings(action,target,owner,index,catalog=None):
    target=target_data(action,target)
    if action in INSPECT_ONLY:
        raise ValueError("identity_inspect_only:"+INSPECT_ONLY[action])
    if measure(action,target,owner,index) is None:
        raise ValueError("identity_current_save_reference_missing")
    out=[NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=owner)]
    if action in REF_FIELDS:
        key,field,typ,_=REF_FIELDS[action]
        if action=="rename_planet":
            out.append(NativeProbeBinding(field=field,storage_kind="native_text_value",
                reference_type="",value=0,text_value=str(target[key])))
        else:
            out.append(NativeProbeBinding(field=field,storage_kind="ref",reference_type=typ,value=target[key]))
    if action=="rename_ruler_titles":
        for field,key in (("male","male_title"),("female","female_title")):
            out.append(NativeProbeBinding(field=field,storage_kind="native_text_value",reference_type="",value=0,text_value=target[key]))
        out.append(NativeProbeBinding(field="heir",storage_kind="bool",reference_type="",value=int(target["heir"])))
    else:
        out.append(NativeProbeBinding(field="name",storage_kind="native_text_value",reference_type="",value=0,text_value=target["new_name"]))
    return tuple(out)


def basis(action,target,owner,saved,**proof):
    target=target_data(action,target)
    return {"action":action,"owner":owner,"target":target,"before_game_date":saved.visible["game_date"],
            "before":measure(action,target,owner,saved.snapshot.index)}


def declared_match(action,target,after):
    if not after:
        return None
    def literal(row,text):
        return row is not None and row["key"]==text and row["literal"] is True
    if action=="rename_species":
        match=all(literal(after[k],target[t]) for k,t in (("name","new_name"),("plural","new_plural"),("adjective","new_adjective")))
    elif action=="rename_council_titles":
        match=(after["male"],after["female"])==(target["male_title"],target["female_title"])
    elif action=="rename_ruler_titles":
        return None
    else:
        match=literal(after["name"],target["new_name"])
    return True if match else None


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
        verdict=declared_match(action,target,after)
    return _evidence(save,posted,target,{"after":after,"exact_target_binding":bound},verdict,
                     "identity_declared_literal_name_observed" if verdict else "identity_name_unconfirmed")


def quote_data(validation,action=None):
    fixed=validation.native_cost
    return {"price":None if fixed is None else {k:v/100000 for k,v in fixed.items()},
            "price_native_fixed":fixed,"price_scale":100000,
            "price_status":"unknown" if fixed is None else validation.native_cost_source,
            "time":None,"time_status":"unknown","time_unit":"days",
            "identity_quote_reason":None if fixed is not None else "current identity price/debit evaluator not recovered"}
