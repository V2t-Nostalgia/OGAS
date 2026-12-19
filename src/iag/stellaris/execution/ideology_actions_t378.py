"""Current saved ideology probes, complete bindings and exact declared effects.

Pending tenets are definition keys (own current PE writer), not CTenet object
IDs. Active tenets are actual CTenet references. All saved candidates still
require the existing current-country Native validation and authorization lane.
"""
from __future__ import annotations
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from .blocker_actions import BlockerSaveIndex, _id, _parse, _refs, _section, _string
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .ideology_actions_t378_targets import (
    AdoptIdeologyTargetT378, AbandonIdeologyTargetT378, SelectIdeologyTenetTargetT378,
    RerollIdeologyTenetsTargetT378, CancelIdeologyActionTargetT378, RenameIdeologyTargetT378,
)

ADOPT, ABANDON = "adopt_ideology", "abandon_ideology"
SELECT, REROLL = "select_ideology_tenet", "reroll_ideology_tenets"
CANCEL, RENAME = "cancel_ideology_action", "rename_ideology"
MODELS = dict(zip((ADOPT, ABANDON, SELECT, REROLL, CANCEL, RENAME),
                 (AdoptIdeologyTargetT378, AbandonIdeologyTargetT378,
                  SelectIdeologyTenetTargetT378, RerollIdeologyTenetsTargetT378,
                  CancelIdeologyActionTargetT378, RenameIdeologyTargetT378)))
COMMANDS = {ADOPT:"ideology_action_command", ABANDON:"ideology_action_command",
            SELECT:"select_active_tenet", REROLL:"reroll_tenets",
            CANCEL:"cancel_ideology_action_command", RENAME:"rename_ideology_command"}
ACTION_KEYS = {ADOPT:"action_adopt_ideology", ABANDON:"action_abandon_ideology"}


def target_for(action, target):
    return MODELS[action].model_validate(target).model_dump(mode="json")


def parameters(action):
    result = []
    for key, spec in MODELS[action].model_json_schema()["properties"].items():
        opts = ({"type":"boolean"} if key == "amendment" else
                {"type":"native_text", "maximum_length":512} if key == "new_name" else
                {"type":"string", "maximum_length":160} if key in ("tenet_key","action_key") else
                {"type":"int32", "minimum":0 if key == "index" else 1, "maximum":0x7FFFFFFF}
                if key in ("tier","index") else
                {"type":"uint32", "minimum":0, "maximum":0xFFFFFFFE})
        result.append(NativeRuntimeParameter(name=key, required="default" not in spec,
                                            description=key, **opts))
    return tuple(result)


def _ideologies(index):
    raw = index.optional_section("ideologies")
    table = _section(_parse(raw), "ideologies") if raw else None
    return BlockerSaveIndex._map(table) if table is not None else {}


def _module(index, owner):
    raw = index.numeric_map("country").get(owner)
    if not raw:
        return None
    modules = _section(_parse(raw), "modules")
    return _section(modules, "standard_ideology_module") if modules is not None else None


def _keys(node, key):
    block = _section(node, key)
    if block is None:
        return []
    rows = []
    for name, raw in block.entries:
        value = _string(raw)
        if name is not None or not isinstance(value, str) or not value or not raw.startswith('"'):
            raise ValueError("ideology_definition_key_list_requires_quoted_keys")
        rows.append(value)
    return rows


def _pending(record):
    block = _section(record, "pending_tenets")
    result = []
    for key, row in block.entries if block is not None else ():
        if key is not None or not hasattr(row, "entries"):
            raise ValueError("pending_tenets_requires_ordered_anonymous_blocks")
        keys = _keys(row, "tenets")
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate_pending_tenet_definition")
        count = row.one("tenets_rerolls_count")
        if count is not None and (not isinstance(count,str) or not count.isdecimal()):
            raise ValueError("invalid_saved_tenet_reroll_count")
        result.append({"keys":keys, "rerolls":int(count) if count is not None else None})
    return result


def _queue(module, ideology_id):
    # Own current module writer serializes ideology_action as a numeric-key
    # map with a `value` list of complete action keys, preserving empty rows.
    block = _section(module, "ideology_action")
    if block is None:
        return []
    selected = []
    seen = set()
    for key, row in block.entries:
        identity = _id(key)
        if identity is None or identity in seen or not hasattr(row,"entries"):
            raise ValueError("invalid_ideology_action_saved_map")
        seen.add(identity)
        keys = _keys(row,"value")
        if len(set(keys)) != len(keys):
            raise ValueError("duplicate_saved_ideology_action")
        if identity == ideology_id:
            selected = keys
    return selected


def _active(index, module):
    result = []
    for identity in _refs(module,"active_tenets"):
        raw = index.optional_numeric_map("tenets").get(identity)
        if not raw:
            return None
        row = _parse(raw)
        key, tier = _string(row.one("type")), _id(row.one("tier"))
        if not isinstance(key,str) or tier is None:
            return None
        result.append({"tenet_id":identity,"tenet_key":key,"tier":tier})
    return result


def measure(action, target, owner, index):
    target = target_for(action,target)
    module = _module(index,owner)
    raw = _ideologies(index).get(target["ideology_id"])
    if module is None or not raw:
        return None
    record = _parse(raw)
    country = _parse(index.numeric_map("country")[owner])
    flags = _section(country,"flags")
    name = _section(record,"name")
    return {"adopted":_id(module.one("adopted_ideology")),
            "detected":_refs(module,"detected_ideologies"),
            "custodian":_id(record.one("custodian")),
            "origin":_id(record.one("origin")),
            "active":_active(index,module), "pending":_pending(record),
            "queue":_queue(module,target["ideology_id"]),
            "name":name.text if name is not None else None,
            "literal_name":_string(name.one("key")) if name is not None and name.one("literal") == "yes" else None,
            "abandoning":bool(flags is not None and flags.one("abandoning_ideology") is not None)}


def _probeable(action, target, owner, index):
    state = measure(action,target,owner,index)
    if state is None:
        return False
    ideology = target["ideology_id"]
    if action == ADOPT:
        return state["adopted"] is None and ideology in state["detected"]
    if action == ABANDON:
        return state["adopted"] == ideology and not state["abandoning"]
    if action in (SELECT,REROLL):
        pos = target["index"]
        if action == REROLL and target["amendment"]:
            active=state["active"]
            return (state["custodian"] == owner and state["adopted"] == ideology
                    and active is not None and pos<len(active) and active[pos]["tier"]==target["tier"])
        return (state["custodian"] == owner and state["adopted"] == ideology
                and pos < len(state["pending"]) and bool(state["pending"][pos]["keys"])
                and (action == REROLL or target["tenet_key"] in state["pending"][pos]["keys"]))
    if action == CANCEL:
        return target["action_key"] in state["queue"]
    return state["custodian"] == owner and state["name"] is not None


def bindings(action,target,owner,index,catalog=None):
    target = target_for(action,target)
    if not _probeable(action,target,owner,index):
        raise ValueError("ideology_target_not_current_saved_probe")
    result = [NativeProbeBinding(field="country",storage_kind="ref",reference_type="CCountry",value=owner),
              NativeProbeBinding(field="ideology",storage_kind="ref",reference_type="CIdeology",value=target["ideology_id"])]
    if action in (ADOPT,ABANDON,CANCEL):
        result.append(NativeProbeBinding(field="ideology_action",storage_kind="definition_pointer",
                      reference_type="",value=0,text_value=ACTION_KEYS.get(action,target.get("action_key",""))))
    elif action in (SELECT,REROLL):
        if action == SELECT:
            result.append(NativeProbeBinding(field="tenet",storage_kind="definition_pointer",
                          reference_type="",value=0,text_value=target["tenet_key"]))
        result += [NativeProbeBinding(field=k,storage_kind="i32",reference_type="",value=target[k])
                   for k in ("tier","index")]
        if action == REROLL:
            result.append(NativeProbeBinding(field="amendment",storage_kind="bool",reference_type="",value=int(target["amendment"])))
    else:
        result.append(NativeProbeBinding(field="name",storage_kind="native_text_value",
                      reference_type="",value=0,text_value=target["new_name"]))
    return tuple(result)


def _rule(saved,key):
    return saved.rules.families["ideologies"].get(key)


def _tiers(saved,key):
    definition = _rule(saved,key)
    if not definition:
        return ()
    node = definition[1]
    first = node.scalar("first_tier")
    # The engine's default TENET_TIER_MIN is not assumed. The current vanilla
    # definitions explicitly supply first_tier. Unknown rule defaults emit no probe.
    if first is None or not first.isdecimal():
        return ()
    return range(int(first),int(first)+len(node.all("tier")))


def candidates(action,saved,*,limit=16,target=None,lots=1,definition_key=None,where=None,resource_key=None):
    if (action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("ideology_candidate_request_unsupported")
    wanted = target_for(action,target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]),where)
    rows, scanned, truncated = [],0,False
    if saved.same_version:
        owner,index = saved.visible["country_id"],saved.snapshot.index
        module = _module(index,owner)
        adopted = _id(module.one("adopted_ideology")) if module is not None else None
        detected = _refs(module,"detected_ideologies") if module is not None else []
        def probes():
            if wanted is not None:
                yield wanted
                return
            for identity,raw in sorted(_ideologies(index).items()):
                if not raw:
                    continue
                record = _parse(raw)
                if action == ADOPT and adopted is None and identity in detected:
                    yield {"ideology_id":identity}
                elif action == ABANDON and adopted == identity:
                    yield {"ideology_id":identity}
                elif action in (SELECT,REROLL) and adopted == identity and _id(record.one("custodian")) == owner:
                    for pos,group in enumerate(_pending(record)):
                        for tier in sorted({tier for key in group["keys"] for tier in _tiers(saved,key)}):
                            if action == REROLL:
                                yield {"ideology_id":identity,"tier":tier,"index":pos,"amendment":False}
                            else:
                                for key in group["keys"]:
                                    if tier in _tiers(saved,key):
                                        yield {"ideology_id":identity,"tenet_key":key,"tier":tier,"index":pos}
                    if action == REROLL:
                        for pos,active in enumerate(_active(index,module) or ()):
                            yield {"ideology_id":identity,"tier":active["tier"],"index":pos,"amendment":True}
                elif action == CANCEL and module is not None:
                    for key in _queue(module,identity):
                        yield {"ideology_id":identity,"action_key":key}
                elif (action == RENAME and _id(record.one("custodian")) == owner
                      and where and isinstance(where.get("new_name"),str)):
                    yield {"ideology_id":identity,"new_name":where["new_name"]}
            # Rename has a caller-supplied literal, not an invented proposed name.
        for probe in probes():
            if scanned >= SCAN_ROW_CAP:
                truncated=True
                break
            scanned+=1
            probe=target_for(action,probe)
            if not matches_where(probe,where) or not _probeable(action,probe,owner,index):
                continue
            key = ACTION_KEYS.get(action,probe.get("action_key",probe.get("tenet_key")))
            if key is not None and _rule(saved,key) is None:
                continue
            if action == SELECT and probe["tier"] not in _tiers(saved,probe["tenet_key"]):
                continue
            rows.append({"parameters":probe,"evidence":{
                "authority":"saved_probe_requires_current_native_country_and_IsValid",
                "definition_source":"current_effective_rules_and_live_engine_definition_database",
                "price_status":"unknown","time_status":"unknown"}})
    return {"schema":"saved_department_candidates.v1","action_type":action,
            "status":"observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id":saved.visible["snapshot_id"],"game_date":saved.visible["game_date"],
            "authority":"saved_candidate_requires_current_native_validation",
            "candidates":rows[:limit],"truncated":truncated or len(rows)>limit,
            "scan_rows":scanned,"scan_truncated":truncated}


def basis(action,target,owner,saved,**proof):
    target=target_for(action,target)
    if not _probeable(action,target,owner,saved.snapshot.index):
        raise ValueError("ideology_before_basis_missing")
    return {"target":target,"owner":owner,"before":measure(action,target,owner,saved.snapshot.index),
            "before_game_date":saved.visible["game_date"],"snapshot_id":saved.visible["snapshot_id"]}


def transition(action,target,before,after):
    ideology=target["ideology_id"]
    if action == ADOPT:
        return before["adopted"] != ideology and after["adopted"] == ideology
    if action == ABANDON:
        return (before["adopted"] == ideology and
                (after["adopted"] is None or
                 (after["adopted"] == ideology and not before["abandoning"] and after["abandoning"])))
    if action == SELECT:
        old={(r["tenet_key"],r["tier"]) for r in before["active"] or ()}
        new={(r["tenet_key"],r["tier"]) for r in after["active"] or ()}
        return (before["adopted"] == after["adopted"] == ideology
                and (target["tenet_key"],target["tier"]) in new-old)
    if action == REROLL:
        pos=target["index"]
        if pos >= len(after["pending"]):
            return False
        if pos>=len(before["pending"]):
            return target["amendment"] and bool(after["pending"][pos]["keys"])
        old,new=before["pending"][pos],after["pending"][pos]
        # An engine reroll may legitimately draw the same list. Its exact
        # selected-group reroll counter is the declared persistent effect.
        return ((old["rerolls"] is not None and new["rerolls"] == old["rerolls"]+1) or
                (target["amendment"] and not old["keys"] and bool(new["keys"])))
    if action == CANCEL:
        return target["action_key"] in before["queue"] and target["action_key"] not in after["queue"]
    return before["literal_name"] != target["new_name"] == after["literal_name"]


def read_effect(action,target,owner,save,posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target=target_for(action,target)
    proof=posted.get("department_effect_basis") or {}
    before=proof.get("before")
    bound=(before is not None and proof.get("target")==target and proof.get("owner")==owner
           and baseline_date_matches(proof, posted, owner))
    dates=game_date_parts(posted["game_date"]),game_date_parts(save["date"])
    after,error,verified=None,None,None
    if bound and all(dates) and dates[1]>=dates[0]:
        try:
            after=measure(action,target,owner,save.get("index") or WorldStateIndex(save["gamestate"]))
        except ValueError as exc:
            error=str(exc)
        if after is not None:
            verified=True if transition(action,target,before,after) else None
    return _evidence(save,posted,target,{"before":before,"after":after,
                     "exact_target_binding":bound,"read_error":error},verified,
                     "department_effect_observed" if verified else "department_effect_remains_unconfirmed")
