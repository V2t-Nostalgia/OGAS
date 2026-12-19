"""Own current-state artifact-family candidates, bindings and saved effects.

Rules supply definition-specific declarations, never prices or engine eligibility.
Only unconditional country modifiers/flags are selected for scripted actions.
"""
import json
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP,matches_where,validate_where
from .native_runtime import NativeProbeBinding
from .science_actions_t378 import _country,_block
from .megastructure_actions_t378 import _territory
from .artifact_targets_t378 import TARGET_MODELS,ArtifactCurrentValues
from .artifact_profile_t378 import BINARY_SHA256,HUMAN_FACTORY_DEFAULT,RELATION_TYPE

RELIC="activate_relic"
ARTIFACT="artifact_action"
ASTRAL="activate_astral_action"
ACCORD="activate_accord"
FAMILIES={RELIC:"relics",ARTIFACT:"artifact_actions",ASTRAL:"astral_actions",ACCORD:"patrons"}


def _target(action,target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode="json")


def _definitions(saved,action):
    return {n.key:n for _,n in saved.rules.index.effective_roots(FAMILIES[action])}


def _markers(node):
    """Only guaranteed statements in this country scope; no conditional descent."""
    result=[]
    if node is None:
        return result
    for child in node.children or ():
        if child.key=="hidden_effect":
            result.extend(_markers(child))
        elif child.key=="add_modifier" and (key:=child.scalar("modifier")):
            result.append({"kind":"modifier","key":key})
        elif child.key=="set_country_flag" and child.value:
            result.append({"kind":"flag","key":child.value})
    return result


def declaration(saved,action,target):
    definitions=_definitions(saved,action)
    if action==ACCORD:
        patron=definitions.get(target["patron_key"])
        rows=[n for n in patron.all("active_accord") if n.scalar("name")==target["accord_key"]] if patron else []
        return {"kind":"accord_activation_date","key":target["accord_key"]} if len(rows)==1 else None
    node=definitions.get(target["relic_key" if action==RELIC else "action_key"])
    markers=_markers(node.one("active_effect" if action==RELIC else "effect")) if node else []
    # This batch declares a concrete scripted effect, not last_activated_relic,
    # command history, charges or use counters as a substitute for that effect.
    return {"kind":"country_markers","markers":markers} if markers else None


def _relations(index,owner):
    result={}
    for identity,raw in index.optional_numeric_map("patron_relations").items():
        row=dict(parse_clausewitz(raw,preserve_anonymous=True))
        if record_id(row.get("owner"))==owner and isinstance(row.get("patron"),str):
            result[identity]=row
    return result


def _relics(country):
    raw=country.get("relics",[])
    if not isinstance(raw,list):
        return set()
    return {value for key,value in raw if key=="__value__" and isinstance(value,str)}


def _accord_state(relation,native_index):
    raw=relation.get("unlocked_active_accords",[])
    if not isinstance(raw,list):
        return None
    # Current relation constructor -> active-accord vector -> element vtable
    # writer saves anonymous states containing date/notification, in native
    # vector order. The index is captured from the exact native binding, never
    # generated from metadata file order.
    rows=[dict(value) for name,value in raw if name=="__block__" and isinstance(value,list)]
    return rows[native_index] if type(native_index) is int and 0<=native_index<len(rows) else None


def _state(index,owner,target,declared):
    country=_country(index,owner)
    if country is None:
        return None
    if declared["kind"]=="accord_activation_date":
        relation=_relations(index,owner).get(target["relation_id"])
        if not relation or relation["patron"]!=target["patron_key"]:
            return None
        row=_accord_state(relation,declared.get("native_index"))
        return {"date":row.get("date") if row else None}
    flags=_block(country.get("flags",[]))
    timed=_block(country.get("timed_modifier",[]))
    entries=timed.get("items",[]) if timed else []
    modifiers={dict(v).get("modifier"):dict(v).get("days") for k,v in entries
               if k=="__block__" and isinstance(v,list)}
    return {"markers":[{"kind":m["kind"],"key":m["key"],
                        "value":modifiers.get(m["key"]) if m["kind"]=="modifier"
                        else (flags.get(m["key"]) if flags else None)}
                       for m in declared["markers"]]}


def _selectable(index,owner,action,target,declared):
    if declared is None or _country(index,owner) is None:
        return False
    if action==RELIC and target["relic_key"] not in _relics(_country(index,owner)):
        return False
    if action==ASTRAL and target["system_id"] not in _territory(index,owner):
        return False
    if action==ACCORD:
        r=_relations(index,owner).get(target["relation_id"])
        return r is not None and r["patron"]==target["patron_key"]
    return True


def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if type(limit) is not int or not 1<=limit<=SCAN_ROW_CAP or type(lots) is not int or lots!=1:
        raise ValueError("Unsupported artifact candidate query")
    if resource_key is not None:
        raise ValueError("Artifact impact requires the current engine quote")
    where=validate_where(SimpleNamespace(target_model=TARGET_MODELS[action]),where)
    wanted=_target(action,target) if target is not None else None
    rows=[];scanned=0
    if saved.same_version:
        index,owner=saved.snapshot.index,saved.visible["country_id"]
        defs=_definitions(saved,action)
        if wanted is not None:
            options=[wanted]
        elif action==ACCORD:
            options=({"relation_id":rid,"patron_key":r["patron"],"accord_key":n.scalar("name")}
                     for rid,r in sorted(_relations(index,owner).items())
                     if r["patron"] in defs for n in defs[r["patron"]].all("active_accord")
                     if n.scalar("name"))
        elif action==ASTRAL:
            # One current own system for country effects; explicit requests can
            # select another own system. IsValid decides each definition's scope.
            systems=sorted(_territory(index,owner))
            options=({"action_key":k,"system_id":systems[0]} for k in sorted(defs)) if systems else []
        else:
            keys=_relics(_country(index,owner) or {}) if action==RELIC else defs
            options=({"relic_key" if action==RELIC else "action_key":k} for k in sorted(keys))
        for selected in options:
            scanned+=1
            if scanned>SCAN_ROW_CAP:break
            key=selected.get("relic_key",selected.get("action_key",selected.get("accord_key")))
            if not matches_where(selected,where) or definition_key is not None and key!=definition_key:
                continue
            declared=declaration(saved,action,selected)
            if _selectable(index,owner,action,selected,declared):
                rows.append({"parameters":selected,"evidence":{"declared_effect":declared,
                    "eligibility":"requires_current_native_validation",
                    "before":_state(index,owner,selected,declared)}})
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation",
            "candidates":rows[:limit],"truncated":len(rows)>limit,"scan_rows":min(scanned,SCAN_ROW_CAP),
            "scan_truncated":scanned>SCAN_ROW_CAP}


def _current_accord(catalog,target,owner):
    if catalog is None or catalog.build_id!="sha256:"+BINARY_SHA256:
        raise ValueError("Current exact-build accord producer unavailable")
    current=getattr(catalog,"artifact_current_values",None)
    if current is None:
        raise ValueError("Current accord value producer unavailable")
    current=current if isinstance(current,ArtifactCurrentValues) else ArtifactCurrentValues.model_validate(current)
    if current.owner!=owner:
        raise ValueError("Current accord producer belongs to another actor")
    rows=[r for r in current.accords if r.owner==owner and r.relation_id==target["relation_id"]
          and r.patron_key==target["patron_key"] and r.accord_key==target["accord_key"]]
    if len(rows)!=1:
        raise ValueError("Current definition key absent or ambiguous")
    return rows[0]


def bindings(action,target,owner,index,catalog=None):
    target=_target(action,target)
    if _country(index,owner) is None:
        raise ValueError("Current saved actor absent")
    def bind(name,kind,value,ref="",text=""):
        return NativeProbeBinding(field=name,storage_kind=kind,reference_type=ref,value=value,text_value=text)
    if action==ACCORD:
        r=_relations(index,owner).get(target["relation_id"])
        if not r or r["patron"]!=target["patron_key"]:
            raise ValueError("Current own relation or patron changed")
        current=_current_accord(catalog,target,owner)
        return (bind("relation","ref",target["relation_id"],RELATION_TYPE),
                bind("active_accord","i32",current.native_index))
    rows=[bind("country","ref",owner,"CCountry")]
    if action==RELIC:
        if target["relic_key"] not in _relics(_country(index,owner)):
            raise ValueError("Selected relic is not currently owned")
        rows.extend((bind("relic","string",0,text=target["relic_key"]),
                     bind("human","i32",HUMAN_FACTORY_DEFAULT&0xFFFFFFFF)))
    else:
        rows.append(bind("artifact_action" if action==ARTIFACT else "astral_action","definition_pointer",
                         0,text=target["action_key"]))
        if action==ASTRAL:
            if target["system_id"] not in _territory(index,owner):
                raise ValueError("Selected system is not currently owned")
            rows.append(bind("galactic_object","ref",target["system_id"],"CGalacticObject"))
    return tuple(rows)


def basis(action,target,owner,saved,**proof):
    target=_target(action,target)
    declared=declaration(saved,action,target)
    if not _selectable(saved.snapshot.index,owner,action,target,declared):
        raise ValueError("Current target or declared observable definition unavailable")
    if action==ACCORD:
        bindings=proof.get("native_bindings",())
        selected=[r for r in bindings if r["field"]=="active_accord" and r["storage_kind"]=="i32"]
        if len(selected)==1 and type(selected[0]["value"]) is int and selected[0]["value"]>=0:
            declared={**declared,"native_index":selected[0]["value"]}
    return json.loads(json.dumps({"owner":owner,"target":target,"declared":declared,
                                 "before":_state(saved.snapshot.index,owner,target,declared)}))


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence
    target=_target(action,target)
    proof=posted.get("department_effect_basis") or {}
    declared=proof.get("declared")
    before=proof.get("before");after=None;verified=None
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    if declared is not None and proof.get("owner")==owner and proof.get("target")==target:
        after=_state(save.get("index") or WorldStateIndex(save["gamestate"]),owner,target,declared)
        if before is not None and after is not None and all(dates) and dates[1]>=dates[0]:
            if declared["kind"]=="accord_activation_date":
                old,new=before["date"],after["date"]
                newdate=game_date_parts(new) if isinstance(new,str) else None
                olddate=game_date_parts(old) if isinstance(old,str) else None
                # Execute stores the current game date, not an expiry date.
                # Cooldown eligibility is computed by the engine from it.
                matched=bool(newdate and newdate==dates[0] and newdate!=olddate)
            else:
                # A new or refreshed selected definition's actual scripted
                # marker confirms the declared effect, independent of changes
                # to other resources, modifiers or objects (D047).
                pairs=list(zip(before["markers"],after["markers"]))
                matched=(bool(pairs) and all(new["value"] is not None for old,new in pairs)
                         and any(new["value"]!=old["value"] for old,new in pairs))
            if matched:verified=True
    return _evidence(save,posted,target,{"declared":declared,"before":before,"after":after},verified,
                     action+"_saved" if verified else "artifact_effect_unconfirmed")
