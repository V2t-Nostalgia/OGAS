"""Actor-local governance probes, native bindings and declared save effects.

Saved history is a source of probe keys, never a catalog of current eligibility.
Caller-specified agenda/approach keys go to the game's current key lookup and
IsValid. Saved progress, script prices and cooldowns are never engine quotes.
"""
from __future__ import annotations

from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from .blocker_actions import BlockerSaveIndex, _id, _owned_colony, _parse, _section, _string
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .empire_governance_t378_targets import (
    AgendaTargetT378, AscendColonyTargetT378, SituationApproachTargetT378,
)
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter

SELECT = "select_council_agenda"
LAUNCH = "launch_council_agenda"
EARLY = "launch_council_agenda_early"
ASCEND = "ascend_colony"
APPROACH = "set_situation_approach"
MODELS = {SELECT: AgendaTargetT378, LAUNCH: AgendaTargetT378, EARLY: AgendaTargetT378,
          ASCEND: AscendColonyTargetT378, APPROACH: SituationApproachTargetT378}
COMMANDS = {
    SELECT: "set_council_agenda_command", LAUNCH: "finish_agenda_command",
    EARLY: "early_finish_agenda_command", ASCEND: "increase_planetary_ascension_tier",
    APPROACH: "set_situation_approach_command",
}


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("governance_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _government(index, owner):
    raw = index.numeric_map("country").get(owner)
    return _section(_parse(raw), "government") if raw else None


def _agenda(index, owner, *, include_cooldowns=False):
    gov = _government(index, owner)
    if gov is None:
        return None
    selected = _string(gov.one("council_agenda"))
    if selected in ("", "none"):
        selected = None
    if selected is not None:
        AgendaTargetT378(agenda_key=selected)
    cooldowns = []
    for key, row in gov.entries:
        if not include_cooldowns or key != "council_agenda_cooldowns":
            continue
        if not hasattr(row, "one"):
            raise ValueError("governance_invalid_agenda_cooldown")
        agenda, date = _string(row.one("council_agenda")), _string(row.one("start_date"))
        if agenda is None or not game_date_parts(date):
            raise ValueError("governance_incomplete_agenda_cooldown")
        AgendaTargetT378(agenda_key=agenda)
        cooldowns.append({"agenda_key": agenda, "start_date": date})
    return {"agenda_key": selected, "cooldowns": cooldowns}


def _situations(index):
    # Real 4.6.2: root situations -> nested situations -> full numeric refs.
    raw = index.optional_section("situations")
    if not raw:
        return {}
    collection = _section(_parse(raw), "situations")
    return BlockerSaveIndex._map(collection) if collection is not None else {}


def _situation(index, owner, identity):
    raw = _situations(index).get(identity)
    if not raw:
        return None
    row = _parse(raw)
    if _id(row.one("country")) != owner or row.one("killed") == "yes":
        return None
    key, approach = _string(row.one("type")), _string(row.one("approach"))
    if not key or not approach:
        return None
    if "revolt" in key:
        target = _section(row, "target")
        if target is not None and _string(target.one("type")) == "planet":
            planet = index.planets().get(_id(target.one("id")))
            if not planet or _id(_parse(planet).one("owner")) != owner:
                return None
    SituationApproachTargetT378(situation_id=identity, approach_key=approach)
    return {"situation_type": key, "approach_key": approach}


def measure(action, target, owner, index):
    target = target_for(action, target)
    if action in (SELECT, LAUNCH, EARLY):
        return _agenda(index, owner, include_cooldowns=action in (LAUNCH, EARLY))
    if action == APPROACH:
        return _situation(index, owner, target["situation_id"])
    owned = _owned_colony(index, owner, target["colony_id"])
    if owned is None:
        return None
    raw = index.numeric_map("colony")[target["colony_id"]]
    tier = _parse(raw).one("ascension_tier")
    if not isinstance(tier, str) or not tier.isdecimal():
        return None
    return {"planet_id": owned[0], "ascension_tier": int(tier)}


def _probeable(action, target, before):
    if before is None:
        return False
    if action == SELECT:
        return before["agenda_key"] != target["agenda_key"]
    if action in (LAUNCH, EARLY):
        return before["agenda_key"] == target["agenda_key"]
    if action == APPROACH:
        return before["approach_key"] != target["approach_key"]
    return True


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    if not _probeable(action, target, measure(action, target, owner, index)):
        raise ValueError("governance_target_absent_foreign_or_unchanged")
    if action == ASCEND:
        return (NativeProbeBinding(field="colony", storage_kind="ref",
                                   reference_type="CColony", value=target["colony_id"]),)
    if action == APPROACH:
        return (
            NativeProbeBinding(field="situation", storage_kind="ref",
                               reference_type="CSituation", value=target["situation_id"]),
            NativeProbeBinding(field="key", storage_kind="string", reference_type="",
                               value=0, text_value=target["approach_key"]),
        )
    rows = [NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner)]
    if action == SELECT:
        rows.append(NativeProbeBinding(field="name", storage_kind="string", reference_type="",
                                       value=0, text_value=target["agenda_key"]))
    # Launch's agenda_key binds the saved target, not an invented native field.
    return tuple(rows)


def parameters(action):
    if action not in MODELS:
        raise ValueError("governance_action_not_implemented")
    result = []
    for key, field in MODELS[action].model_json_schema()["properties"].items():
        opts = ({"type": "string", "maximum_length": field["maxLength"]} if field["type"] == "string"
                else {"type": "uint32", "minimum": field["minimum"], "maximum": field["exclusiveMaximum"]-1})
        result.append(NativeRuntimeParameter(name=key, description=key, required=True, **opts))
    return tuple(result)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or type(lots) is not int or lots != 1:
        raise ValueError("governance_candidate_request_unsupported")
    if definition_key is not None or resource_key is not None:
        raise ValueError("governance_definition_or_resource_filter_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    rows, scanned, exhausted = [], 0, True
    key_source = "explicit_request_or_actor_saved_agenda_history"
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        probes = []
        eligible = None
        if wanted is not None:
            probes = [wanted]
        elif action == ASCEND:
            probes = ({"colony_id": ref} for ref in index.numeric_map("colony"))
        elif action == APPROACH:
            choices = getattr(getattr(saved, "rules", None), "situation_approaches", {})
            for ref in _situations(index):
                current = _situation(index, owner, ref)
                if current:
                    keys = ([where["approach_key"]] if where and "approach_key" in where
                            else choices.get(current["situation_type"], ()))
                    probes.extend({"situation_id": ref, "approach_key": key} for key in keys)
        else:
            current = _agenda(index, owner, include_cooldowns=action == SELECT)
            if current is not None:
                if where and "agenda_key" in where:
                    probes = [{"agenda_key": where["agenda_key"]}]
                elif action in (LAUNCH, EARLY) and current["agenda_key"]:
                    probes = [{"agenda_key": current["agenda_key"]}]
                elif action == SELECT:
                    if hasattr(saved, "rules"):
                        keys = saved.rules.agenda_keys_for(index, owner)
                        eligible = set(keys)
                        key_source = "effective_council_agendas"
                    else:
                        keys = dict.fromkeys(row["agenda_key"] for row in current["cooldowns"])
                    probes = ({"agenda_key": key} for key in keys)
        if eligible is None and action == SELECT and hasattr(saved, "rules"):
            eligible = set(saved.rules.agenda_keys_for(index, owner))
        for probe in probes:
            if eligible is not None and probe["agenda_key"] not in eligible:
                continue
            if scanned == SCAN_ROW_CAP:
                exhausted = False
                break
            scanned += 1
            if not matches_where(probe, where):
                continue
            before = measure(action, probe, owner, index)
            if not _probeable(action, probe, before):
                continue
            rows.append({"parameters": probe, "evidence": {
                "ownership": "current_actor_country_or_owned_object",
                "price_status": "unknown", "time_status": "unknown",
                "eligibility": "saved_candidate_requires_current_native_validation",
                "key_source": key_source,
            }})
            if len(rows) > limit:
                exhausted = False
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": not exhausted,
            "scan_rows": scanned, "scan_truncated": scanned == SCAN_ROW_CAP and not exhausted}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    return {"action_type": action, "target": target, "owner": owner,
            "before_game_date": saved.visible["game_date"], "snapshot_id": saved.visible["snapshot_id"],
            "before": measure(action, target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, error = proof.get("before"), None, None
    bound = (proof.get("action_type") == action and proof.get("target") == target
             and proof.get("owner") == owner and baseline_date_matches(proof, posted, owner)
             and _probeable(action, target, before))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        except ValueError as exc:
            error = str(exc)
    verdict, stage = None, None
    if after is not None:
        if action == SELECT and after["agenda_key"] == target["agenda_key"]:
            verdict, stage = True, "council_agenda_selected"
        elif action in (LAUNCH, EARLY):
            added = [row for row in after["cooldowns"] if row not in before["cooldowns"]
                     and row["agenda_key"] == target["agenda_key"]]
            if added:
                verdict, stage = True, "council_agenda_launched"
        elif action == ASCEND and (after["planet_id"] == before["planet_id"]
                                  and after["ascension_tier"] == before["ascension_tier"]+1):
            verdict, stage = True, "colony_ascension_tier_increased"
        elif action == APPROACH and (after["situation_type"] == before["situation_type"]
                                    and after["approach_key"] == target["approach_key"]):
            verdict, stage = True, "situation_approach_selected"
    result = _evidence(save, posted, target, {
        "before": before, "after": after, "exact_target_binding": bool(bound), "read_error": error,
    }, verdict, "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if stage:
        result["effect_stage"] = stage
    return result
