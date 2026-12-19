"""Five own-save archive operations; current Native IsValid decides eligibility."""
from decimal import Decimal
import json
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id,saved_stockpile
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP,matches_where,validate_where
from .native_runtime import NativeProbeBinding
from .science_actions_t378 import _country,_archive,_block,_boolean
from .science_next_profile_t378 import BINARY_SHA256,EXHIBIT_NATIVE_TYPE
from .science_next_targets_t378 import TARGET_MODELS,ScienceNextArchive

UNLOCK="unlock_exhibit"
TOGGLE="toggle_exhibit"
SELL="sell_specimen"
STORE="store_specimen"
DISPLAY="display_specimen"
INDEX_ACTIONS={UNLOCK,TOGGLE}


def _target(action,target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode="json")


def _ids(value):
    if not isinstance(value,list):
        return None
    result=[]
    for key,raw in value:
        if key!="__value__" or (ref:=record_id(raw)) is None:
            return None
        result.append(ref)
    return result


def inventory(index,owner):
    archive=_archive(_country(index,owner))
    if archive is None:
        return None
    displayed=_block(archive.get("exhibits",[]))
    storage=_ids(archive.get("storage_slots",[]))
    if displayed is None or storage is None:
        return None
    locations={}
    for category,value in displayed.items():
        refs=_ids(value)
        if refs is None:
            return None
        for identity in refs:
            locations[identity]=("displayed",category)
    for identity in storage:
        locations[identity]=("storage",None)
    objects=index.optional_numeric_map("exhibits")
    result={}
    for identity,(location,category) in locations.items():
        raw=objects.get(identity)
        if not raw:
            continue
        obj=dict(parse_clausewitz(raw,preserve_anonymous=True))
        if record_id(obj.get("owner"))!=owner:
            continue
        specimen=_block(obj.get("specimen"))
        key=specimen.get("specimen") if specimen is not None else None
        if not isinstance(key,str) or not key:
            continue
        active=_boolean(obj.get("activated","no"))
        if active is None:
            continue
        result[identity]={"exhibit_id":identity,"specimen_key":key,"location":location,
                          "category":category,"state":obj.get("exhibit_state"),
                          "active":active,
                          # Payload identity survives the native copy. Its
                          # exhibition/cooldown dates are action metadata.
                          "identity":json.loads(json.dumps({name:specimen.get(name) for name in (
                              "specimen","data","types","origin","date_added")}))}
    return result


def _current(index,owner,target):
    items=inventory(index,owner)
    if items is None:
        return None
    key=target["expected_specimen_key"]
    return {"item":items.get(target["exhibit_id"]),
            "destinations":[{"exhibit_id":row["exhibit_id"],"location":row["location"],
                             "identity":row["identity"]}
                            for row in items.values() if row["specimen_key"]==key]}


def _selectable(action,target,state):
    item=state.get("item") if state else None
    if not item or item["specimen_key"]!=target["expected_specimen_key"]:
        return False
    if action==UNLOCK:
        return item["location"]=="displayed" and item["state"]=="locked"
    if action==TOGGLE:
        return item["location"]=="displayed" and item["state"]=="unlocked" and item["active"]!=target["enabled"]
    if action==STORE:
        return item["location"]=="displayed"
    if action==DISPLAY:
        return item["location"]=="storage"
    return True


def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if type(limit) is not int or not 1<=limit<=SCAN_ROW_CAP or type(lots) is not int or lots!=1:
        raise ValueError("Unsupported archive candidate query")
    if resource_key is not None:
        raise ValueError("Archive resource impact needs current engine evaluation")
    where=validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]),where)
    wanted=_target(action,target) if target is not None else None
    rows=[]
    if saved.same_version:
        index,owner=saved.snapshot.index,saved.visible["country_id"]
        current=inventory(index,owner) or {}
        options=[wanted] if wanted else [
            {**{"exhibit_id":identity,"expected_specimen_key":row["specimen_key"]},
             **({"enabled":not row["active"]} if action==TOGGLE else {})}
            for identity,row in sorted(current.items())]
        for selected in options:
            if not matches_where(selected,where) or (definition_key is not None and
                    selected["expected_specimen_key"]!=definition_key):
                continue
            state=_current(index,owner,selected)
            if _selectable(action,selected,state):
                rows.append({"parameters":selected,"evidence":{
                    "before":state,"eligibility":"requires_current_native_validation",
                    "indices":"current_native_producer_only" if action in INDEX_ACTIONS else "typed_current_object_ref"}})
                if len(rows)>SCAN_ROW_CAP:
                    break
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation",
            "candidates":rows[:limit],"truncated":len(rows)>limit,
            "scan_rows":min(len(rows),SCAN_ROW_CAP),"scan_truncated":len(rows)>SCAN_ROW_CAP}


def _native_row(catalog,target,owner):
    if catalog is None or catalog.build_id!="sha256:"+BINARY_SHA256:
        raise ValueError("Current exact-build archive producer unavailable")
    value=getattr(catalog,"science_next_archive",None)
    if value is None:
        raise ValueError("Current Native archive producer unavailable")
    profile=value if isinstance(value,ScienceNextArchive) else ScienceNextArchive.model_validate(value)
    if profile.owner!=owner:
        raise ValueError("Native archive belongs to a different actor")
    rows=[row for row in profile.rows if row.owner==owner and row.exhibit_id==target["exhibit_id"]
          and row.location=="displayed"]
    if len(rows)!=1 or rows[0].exhibition_index is None or rows[0].exhibit_index is None:
        raise ValueError("Native indexed exhibit absent or ambiguous")
    return rows[0]


def bindings(action,target,owner,index,catalog=None):
    target=_target(action,target)
    if not _selectable(action,target,_current(index,owner,target)):
        raise ValueError("Archive target absent, foreign, changed or no longer selectable")
    rows=[NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=owner)]
    if action in INDEX_ACTIONS:
        native=_native_row(catalog,target,owner)
        if action==UNLOCK and native.unlocked or action==TOGGLE and (
                not native.unlocked or native.active==target["enabled"]):
            raise ValueError("Current Native exhibit state no longer matches the requested transition")
        rows.extend(NativeProbeBinding(field=name,storage_kind="i32",reference_type="",value=value) for name,value in (
            ("exhibition_index",native.exhibition_index),("exhibit_index",native.exhibit_index)))
    else:
        rows.append(NativeProbeBinding(field="exhibit",storage_kind="ref",
                                       reference_type=EXHIBIT_NATIVE_TYPE,value=target["exhibit_id"]))
    return tuple(rows)


def quote_data(validation):
    state=validation.native_cost_state or {}
    quote=state.get("credit_native_fixed") if state.get("schema")=="ogas.science_next_sale_credit.v1" else None
    return {"credit_native_fixed":quote,"credit_scale":100000,
            "credit_status":"current_engine" if quote is not None else "unknown"}


def basis(action,target,owner,saved,**proof):
    target=_target(action,target)
    result={"owner":owner,"target":target,"before":_current(saved.snapshot.index,owner,target)}
    quote=proof.get("quoted_credit_native_fixed")
    if action==SELL and isinstance(quote,dict) and all(
            isinstance(k,str) and type(v) is int and v>=0 for k,v in quote.items()):
        stock=saved_stockpile(saved.snapshot.index.numeric_map("country").get(owner,""))
        if stock is not None:
            result["credit"]={"quote":quote,"before":{key:str(stock.get(key,0)) for key in quote}}
    return result


def _declared(action,target,before,after):
    if not _selectable(action,target,before):
        return False
    item=after["item"]
    same=item is not None and item["specimen_key"]==target["expected_specimen_key"]
    if action==UNLOCK:
        return same and item["location"]=="displayed" and item["state"]=="unlocked"
    if action==TOGGLE:
        return same and item["location"]=="displayed" and item["state"]=="unlocked" and item["active"]==target["enabled"]
    identity=before["item"]["identity"]
    selected_still_here=same and item["identity"]==identity
    if action in {STORE,DISPLAY}:
        source,destination=("displayed","storage") if action==STORE else ("storage","displayed")
        previous={row["exhibit_id"] for row in before["destinations"]
                  if row["location"]==destination and row["identity"]==identity}
        new={row["exhibit_id"] for row in after["destinations"]
             if row["location"]==destination and row["identity"]==identity}
        return (not selected_still_here or item["location"]!=source) and bool(new-previous)
    return not selected_still_here


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence
    target=_target(action,target)
    proof=posted.get("department_effect_basis") or {}
    before=proof.get("before")
    index=save.get("index") or WorldStateIndex(save["gamestate"])
    after=_current(index,owner,target)
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    identity=proof.get("owner")==owner and proof.get("target")==target
    verified=None
    if identity and before is not None and after is not None and all(dates) and dates[1]>=dates[0]:
        if _declared(action,target,before,after):
            verified=True
    observed={"before":before,"after":after}
    credit=proof.get("credit") if identity and action==SELL else None
    if credit:
        stock=saved_stockpile(index.numeric_map("country").get(owner,""))
        delta={key:(stock.get(key,Decimal(0))-Decimal(credit["before"][key]))*100000
               for key in credit["quote"]} if stock is not None else None
        observed["credit_check"]={"quoted_native_fixed":credit["quote"],
            "observed_credit_native_fixed":{k:str(v) for k,v in delta.items()} if delta is not None else None,
            "exact_match":all(delta[k]==v for k,v in credit["quote"].items()) if delta is not None else None}
    return _evidence(save,posted,target,observed,verified,
                     action+"_saved" if verified else "archive_effect_unconfirmed")
