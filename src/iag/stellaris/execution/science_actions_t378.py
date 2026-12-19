"""Own-save probes and declared effects for the first T-378.12 science batch.

Current Native IsValid remains the eligibility authority. No technology checks,
prices or unrelated world invariants are inferred from a coarse save.
"""
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import owned_department_fleet, record_id
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding
from .player_science_actions import _project_research_positions, _project_rows, _sites
from .science_targets_t378 import TARGET_MODELS
from .science_profile_t378 import TECH_AREAS

AUTO = "auto_research"
CANCEL = "cancel_special_project"
LEAVE = "leave_archaeological_site"
BUY = "configure_auto_buy"
CULL = "configure_auto_culling"
SETTING_ACTIONS = {AUTO,BUY,CULL}


def _target(action,target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode="json")


def _block(value):
    return dict(value) if isinstance(value,list) else None


def _boolean(value):
    return {"yes":True,"no":False}.get(value) if isinstance(value,str) else None


def _country(index,owner):
    raw=index.numeric_map("country").get(owner)
    return dict(parse_clausewitz(raw,preserve_anonymous=True)) if raw else None


def _archive(country):
    modules=_block(country.get("modules")) if country is not None else None
    return _block(modules.get("standard_grand_archive_module")) if modules is not None else None


def _setting(action,target,index,owner):
    country=_country(index,owner)
    if country is None:
        return None
    if action==AUTO:
        tech=_block(country.get("tech_status"))
        enabled=_boolean(tech.get("auto_researching_"+target["area"])) if tech is not None else None
        return {"enabled":enabled} if enabled is not None else None
    archive=_archive(country)
    if archive is None:
        return None
    if action==BUY:
        settings=_block(archive.get("specimen_management_settings"))
        enabled=_boolean(settings.get("auto_buy")) if settings is not None else None
        return {"enabled":enabled} if enabled is not None else None
    settings=_block(archive.get("auto_culling_settings"))
    if settings is None:
        return None
    # The native writer emits only active category keys; an empty settings
    # block is the saved representation of no enabled category.
    active=settings.get("active_auto_culling_ship_categories",[])
    if not isinstance(active,list) or any(k!="__value__" or not isinstance(v,str) for k,v in active):
        return None
    keys={value for key,value in active}
    return {"enabled":target["ship_category_key"] in keys}


def _project(index,owner,project_id):
    country=_country(index,owner)
    if country is None or _block(country.get("tech_status")) is None:
        return None
    project=_project_rows(index,owner).get(project_id)
    positions=_project_research_positions(index,owner).get(project_id,[])
    return {"project":project,"research_queue_positions":positions}


def _site(index,site_id):
    raw=_sites(index).get(site_id)
    if not raw:
        return None
    fields=dict(parse_clausewitz(raw))
    ref=fields.get("excavator_fleet")
    if not isinstance(ref,str) or not ref.isdecimal() or int(ref)>0xFFFFFFFF:
        return None
    return {"archaeological_site_id":site_id,"excavator_fleet":record_id(ref)}


def _state(action,target,owner,index):
    if action in SETTING_ACTIONS:
        return _setting(action,target,index,owner)
    if action==CANCEL:
        return _project(index,owner,target["special_project_id"])
    return _site(index,target["archaeological_site_id"])


def _selectable(action,target,current,index,owner):
    if current is None:
        return False
    if action in SETTING_ACTIONS:
        return current["enabled"]!=target["enabled"]
    if action==CANCEL:
        return (current["project"] is not None
                and current["project"]["type"]==target["expected_project_key"]
                and bool(current["research_queue_positions"]))
    fid=current["excavator_fleet"]
    return fid is not None and owned_department_fleet(index,owner,fid) is not None


def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if type(limit) is not int or not 1<=limit<=SCAN_ROW_CAP or type(lots) is not int or lots!=1:
        raise ValueError("Unsupported science candidate query")
    if resource_key is not None:
        raise ValueError("Science resource impact requires current engine evaluation")
    if definition_key is not None and action not in {CULL,CANCEL}:
        raise ValueError("This science action has no definition selector")
    where=validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]),where)
    wanted=_target(action,target) if target is not None else None
    rows=[];truncated=False

    def options():
        if wanted is not None:
            yield wanted
            return
        index,owner=saved.snapshot.index,saved.visible["country_id"]
        if action==AUTO:
            for area in TECH_AREAS:
                for enabled in (True,False):
                    yield {"area":area,"enabled":enabled}
        elif action==BUY:
            yield {"enabled":True}
            yield {"enabled":False}
        elif action==CULL:
            for _,node in saved.rules.index.effective_roots("ship_categories"):
                for enabled in (True,False):
                    yield {"ship_category_key":node.key,"enabled":enabled}
        elif action==CANCEL:
            for project_id,project in sorted(_project_rows(index,owner).items()):
                if project["type"]:
                    yield {"special_project_id":project_id,"expected_project_key":project["type"]}
        else:
            for site in sorted(_sites(index)):
                yield {"archaeological_site_id":site}

    if saved.same_version:
        index,owner=saved.snapshot.index,saved.visible["country_id"]
        key_field="ship_category_key" if action==CULL else "expected_project_key"
        for selected in options():
            if not matches_where(selected,where) or (definition_key is not None and selected[key_field]!=definition_key):
                continue
            current=_state(action,selected,owner,index)
            if not _selectable(action,selected,current,index,owner):
                continue
            if len(rows)==SCAN_ROW_CAP:
                truncated=True
                break
            rows.append({"parameters":selected,"evidence":{
                **({"setting":"Grand Archive specimen purchase"} if action==BUY else
                   {"setting":"Space fauna auto-culling by ship category"} if action==CULL else {}),
                "before":current,"eligibility":"requires_current_native_validation",
                "one_time_cost_status":"unknown","time_status":"unknown"}})
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation",
            "candidates":rows[:limit],"truncated":truncated or len(rows)>limit,
            "scan_rows":len(rows),"scan_truncated":truncated}


def bindings(action,target,owner,index,catalog=None):
    target=_target(action,target)
    current=_state(action,target,owner,index)
    if not _selectable(action,target,current,index,owner):
        raise ValueError("Science target is absent, foreign, unchanged or no longer active")
    result=[]
    def add(name,kind,value,cls=""):
        result.append(NativeProbeBinding(field=name,storage_kind=kind,reference_type=cls,
                                        value=0 if kind=="definition_pointer" else int(value),
                                        text_value=value if kind=="definition_pointer" else ""))
    if action==LEAVE:
        add("archaeological_site","ref",target["archaeological_site_id"],"CArchaeologicalSite")
    else:
        add("country","ref",owner,"CCountry")
        if action==AUTO:
            add("tech_area","u8",TECH_AREAS[target["area"]])
            add("set_enabled","bool",target["enabled"])
        elif action==CANCEL:
            add("special_project","u32",target["special_project_id"])
        else:
            add("enabled","bool",target["enabled"])
            if action==CULL:
                add("ship_category","definition_pointer",target["ship_category_key"])
    return tuple(result)


def basis(action,target,owner,saved,**proof):
    target=_target(action,target)
    return {"owner":owner,"target":target,"before":_state(action,target,owner,saved.snapshot.index)}


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence
    target=_target(action,target)
    proof=posted.get("department_effect_basis") or {}
    before=proof.get("before")
    after=_state(action,target,owner,save.get("index") or WorldStateIndex(save["gamestate"]))
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    verified=None
    if (before is not None and after is not None and proof.get("owner")==owner and proof.get("target")==target
            and all(dates) and dates[1]>=dates[0]):
        if action in SETTING_ACTIONS:
            matched=before["enabled"]!=target["enabled"] and after["enabled"]==target["enabled"]
        elif action==CANCEL:
            matched=(before["project"] is not None
                     and before["project"]["type"]==target["expected_project_key"]
                     and bool(before["research_queue_positions"])
                     and not after["research_queue_positions"]
                     and (after["project"] is None or after["project"]["type"]==target["expected_project_key"]))
        else:
            matched=before["excavator_fleet"] is not None and after["excavator_fleet"] is None
        if matched:
            verified=True
    return _evidence(save,posted,target,{"before":before,"after":after},verified,
                     action+"_saved" if verified else "science_effect_unconfirmed")
