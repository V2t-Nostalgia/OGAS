"""Terraforming probes, exact Native bindings and declared saved effects.

Link indices come from the current engine database, never rule file ordering.
Saved ownership/class/process fields narrow probes; the existing same-frame
Native validator decides technology, conditions, affordability and eligibility.
"""
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id
from iag.stellaris.state.fleet_profiles import repeated_integer
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding
from .terraforming_targets_t378 import NativeTerraformLink, TARGET_MODELS

START = "start_terraforming"
CANCEL = "cancel_terraforming"


def _model(action):
    if action not in TARGET_MODELS:
        raise ValueError("Unsupported terraforming action")
    return TARGET_MODELS[action]


def _target(action, target):
    return _model(action).model_validate(target).model_dump(mode="json")


def _decimal(value):
    if not isinstance(value, str):
        return None
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    return str(number) if number.is_finite() and number >= 0 else None


def _territory(index, owner):
    # Existing full-reference starbase identity joins establish system ownership.
    owned = {r["system_id"] for r in index.starbase_identities().values()
             if r.get("owner_country_id") == owner}
    return {planet: system for system, raw in index.numeric_map("galactic_object").items()
            if raw and system in owned for planet in repeated_integer(raw, "planet")}


def _state(index, owner, planet_id, territory=None):
    raw = index.planets().get(planet_id)
    if not raw:
        return None
    fields = dict(parse_clausewitz(raw))
    planet_owner = record_id(fields.get("owner"))
    if planet_owner != owner:
        if planet_owner is not None:
            return None
        territory = _territory(index, owner) if territory is None else territory
        if planet_id not in territory:
            return None
    scripted = "scripted_terraform_process" in fields and "terraform_process" not in fields
    process = fields.get("scripted_terraform_process" if scripted else "terraform_process")
    if process is None:
        active = None
    elif isinstance(process, list):
        values = dict(process)
        active = {key: values.get(key) for key in (
            "planet_class", "who", "terraform_link", "paid")}
        active.update({key: _decimal(values.get(key)) for key in (
            "progress", "total", "initial_total_days", "total_days_effect_mult")})
    else:
        # A malformed or unknown process shape is not proof of cancellation.
        active = {"unparsed": process}
    if scripted and active is not None:
        active["scripted"] = True
    return {"planet_id": planet_id, "owner": planet_owner,
            "planet_class": fields.get("planet_class"), "process": active}


def _links(native_links):
    rows = [r if isinstance(r, NativeTerraformLink) else NativeTerraformLink.model_validate(r)
            for r in native_links]
    if len({r.index for r in rows}) != len(rows):
        raise ValueError("Current Native terraform link indices must be unique")
    return rows


def candidates(action, saved, *, native_links=(), limit=16, target=None, lots=1,
               definition_key=None, where=None, resource_key=None):
    model = _model(action)
    if type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or lots != 1:
        raise ValueError("Unsupported terraforming candidate query")
    if resource_key is not None:
        raise ValueError("Terraforming resource impact requires current engine evaluation")
    wanted = _target(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=model), where)
    links = _links(native_links)
    rows = []
    truncated = False
    if saved.same_version:
        owner = saved.visible["country_id"]
        index = saved.snapshot.index
        territory = None
        for planet_id in sorted(index.planets()):
            if wanted is not None and planet_id != wanted["planet_id"]:
                continue
            if where and "planet_id" in where and planet_id != where["planet_id"]:
                continue
            raw = index.planets()[planet_id]
            if raw and record_id(dict(parse_clausewitz(raw)).get("owner")) is None and territory is None:
                territory = _territory(index, owner)
            current = _state(index, owner, planet_id, territory)
            if current is None:
                continue
            if action == START:
                options = [{"planet_id": planet_id, "terraform_link_index": link.index,
                            "target_class": link.to_class}
                           for link in links if link.from_class == current["planet_class"]
                           and link.to_class != current["planet_class"]] if current["process"] is None else []
            else:
                process = current["process"]
                options = [{"planet_id": planet_id, "expected_target_class": process["planet_class"]}] \
                    if process and not process.get("scripted") and process.get("planet_class") and record_id(process.get("who")) == owner else []
            for selected in options:
                destination = selected.get("target_class", selected.get("expected_target_class"))
                if (wanted is not None and selected != wanted) or not matches_where(selected, where) \
                        or (definition_key is not None and destination != definition_key):
                    continue
                if len(rows) == SCAN_ROW_CAP:
                    truncated = True
                    break
                rows.append({"parameters": selected, "evidence": {
                    "before": current, "eligibility": "requires_current_native_validation",
                    "link_source": "current_engine_database" if action == START else "saved_active_process",
                    "governance_impact": {"changes": "terraform_process", "one_time_cost_status": "unknown",
                        "refund_status": "unknown", "time_status": "unknown"}}})
            if truncated:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or len(rows) > limit,
            "scan_rows": len(rows), "scan_truncated": truncated}


def bindings(action, target, owner, index, catalog=None):
    target = _target(action, target)
    current = _state(index, owner, target["planet_id"])
    if current is None:
        raise ValueError("Terraforming target is not in player-owned territory")
    result = [NativeProbeBinding(field="planet", storage_kind="ref", reference_type="CPlanet",
                                 value=target["planet_id"])]
    if action == START:
        links = _links(catalog.terraform_links if catalog is not None else ())
        matches = [r for r in links if r.index == target["terraform_link_index"]
                   and r.from_class == current["planet_class"] and r.to_class == target["target_class"]]
        if current["process"] is not None or len(matches) != 1:
            raise ValueError("Start requires the current Native link and an idle planet")
        result.append(NativeProbeBinding(field="terraform_link", storage_kind="i32", reference_type="",
                                        value=target["terraform_link_index"]))
    else:
        process = current["process"]
        if not process or process.get("scripted") or process.get("planet_class") != target["expected_target_class"] \
                or record_id(process.get("who")) != owner:
            raise ValueError("Cancel requires the player's exact active terraform target")
    result.append(NativeProbeBinding(field="who", storage_kind="ref", reference_type="CCountry", value=owner))
    return tuple(result)


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    return {"owner": owner, "target": target,
            "before": _state(saved.snapshot.index, owner, target["planet_id"])}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    after = _state(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target["planet_id"])
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified = None
    if (before and after and proof.get("owner") == owner and proof.get("target") == target
            and all(dates) and dates[1] >= dates[0]):
        if action == START:
            process = after["process"]
            if (before["process"] is None and process and not process.get("scripted")
                    and process.get("planet_class") == target["target_class"]
                    and record_id(process.get("who")) == owner
                    and process.get("progress") is not None and process.get("total") is not None):
                verified = True
        elif (before["process"] and not before["process"].get("scripted")
              and before["process"].get("planet_class") == target["expected_target_class"]
              and record_id(before["process"].get("who")) == owner and after["process"] is None
              and after["planet_class"] == before["planet_class"]):
            verified = True
    return _evidence(save, posted, target, {"before": before, "after": after}, verified,
                     "terraform_process_started" if verified and action == START else
                     "terraform_process_cancelled" if verified else "terraform_effect_unconfirmed")
