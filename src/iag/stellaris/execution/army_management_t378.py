"""Own 4.6.2 army candidates, exact typed bindings and declared save effects.

All three settings are explicitly toggles, as their native producers are.
Planet/colony refs are joined by the carrier and reverse link. Rally is a
fleet property; it has no invented planet field or troop-arrival receipt.
"""
from __future__ import annotations

from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.fleet_profiles import owned_fleet_ids
from iag.stellaris.state.state_index import WorldStateIndex
from .army_management_t378_targets import (
    EmbarkArmiesTargetT378, DisbandArmyTargetT378, TogglePlanetArmyDeployTargetT378,
    ToggleColonyArmyBuilderTargetT378, ToggleFleetRallyTroopsTargetT378,
)
from .blocker_actions import _id, _owned_colony, _parse, _refs, _section, _string
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .army_management_t378_profile import SETTINGS

EMBARK = "embark_armies"
DISBAND = "disband_army"
DEPLOY = "toggle_planet_army_deploy_in_orbit"
INCLUDE = "toggle_colony_include_in_army_builder"
RALLY = "toggle_fleet_rally_troops"
MODELS = {EMBARK: EmbarkArmiesTargetT378, DISBAND: DisbandArmyTargetT378,
          DEPLOY: TogglePlanetArmyDeployTargetT378, INCLUDE: ToggleColonyArmyBuilderTargetT378,
          RALLY: ToggleFleetRallyTroopsTargetT378}
COMMANDS = {EMBARK: "move_army_to_orbit_command", DISBAND: "disband_army_command",
            DEPLOY: "toggle_deploy_in_orbit_command", INCLUDE: "toggle_include_in_army_builder_command",
            RALLY: "rally_troops_command"}


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("army_management_action_unsupported")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def parameters(action):
    if action not in MODELS:
        raise ValueError("army_management_action_unsupported")
    result = []
    for key, spec in MODELS[action].model_json_schema()["properties"].items():
        kind = spec["type"]
        opts = ({"type": "uint32_array", "maximum_items": 16} if kind == "array" else
                {"type": "boolean"} if kind == "boolean" else
                {"type": "uint32", "minimum": 0, "maximum": 0xFFFFFFFE})
        result.append(NativeRuntimeParameter(name=key, required="default" not in spec, description=key, **opts))
    return tuple(result)


def _owned_fleet(index, owner, fleet_id):
    country = index.numeric_map("country").get(owner)
    if not country or fleet_id not in owned_fleet_ids(country):
        return None
    if any(other_id != owner and raw and fleet_id in owned_fleet_ids(raw)
           for other_id, raw in index.numeric_map("country").items()):
        return None
    raw = index.optional_numeric_map("fleet").get(fleet_id)
    return _parse(raw) if raw else None


def _flag(node, key, default):
    raw = node.one(key)
    if raw is None:
        return default
    if raw not in ("yes", "no"):
        raise ValueError("ambiguous_boolean_save_setting")
    return raw == "yes"


def _flags(node, default):
    raw = node.one("binary_flags")
    if raw is None:
        return default
    if not isinstance(raw, str) or not raw.isdecimal() or not 0 <= int(raw) <= 0xFFFFFFFF:
        raise ValueError("invalid_binary_flags")
    return int(raw)


def _army(index, identity):
    # A retired slot may be absent or explicitly null. A same-slot newer
    # generation is a different key and never aliases this complete reference.
    raw = index.numeric_map("army").get(identity)
    if not raw:
        return None
    node = _parse(raw)
    return {"army_id": identity, "owner": _id(node.one("owner")),
            "type": _string(node.one("type")), "species_id": _id(node.one("species")),
            "colony_id": _id(node.one("colony")), "ship_id": _id(node.one("ship")),
            "retired": node.one("killed") == "yes"}


def _transport(index, owner, row):
    ship_id = row["ship_id"]
    raw = index.optional_numeric_map("ships").get(ship_id)
    if not raw:
        return None
    ship = _parse(raw)
    fleet_id = _id(ship.one("fleet"))
    fleet = _owned_fleet(index, owner, fleet_id)
    if (fleet is None or _string(fleet.one("ship_class")) != "shipclass_transport"
            or ship_id not in _refs(fleet, "ships") or _id(ship.one("army")) != row["army_id"]):
        return None
    return {"ship_id": ship_id, "fleet_id": fleet_id}


def measure(action, target, owner, index):
    target = target_for(action, target)
    if action in (EMBARK, DISBAND):
        rows = []
        for identity in target["army_ids"]:
            row = _army(index, identity)
            if row is not None:
                row = dict(row, transport=_transport(index, owner, row) if row["owner"] == owner else None)
            rows.append(row)
        return {"armies": rows}
    if action in (DEPLOY, INCLUDE):
        owned = _owned_colony(index, owner, target["colony_id"])
        if owned is None or owned[0] != target["planet_id"]:
            return None
        colony = _parse(index.numeric_map("colony")[target["colony_id"]])
        setting = SETTINGS[COMMANDS[action]]
        flags = _flags(owned[1] if action == DEPLOY else colony, setting["save_default"])
        return {"planet_id": owned[0], "colony_id": target["colony_id"],
                "enabled": bool(flags & setting["mask"])}
    fleet = _owned_fleet(index, owner, target["fleet_id"])
    if fleet is None:
        return None
    props = _section(fleet, "properties")
    return {"fleet_id": target["fleet_id"],
            "enabled": _flag(props, "rally_troops", SETTINGS[COMMANDS[RALLY]]["save_default"])
            if props is not None else SETTINGS[COMMANDS[RALLY]]["save_default"]}


def _probeable(action, target, owner, index):
    before = measure(action, target, owner, index)
    if before is None:
        return False
    if action in (EMBARK, DISBAND):
        rows = before["armies"]
        if any(row is None or row["owner"] != owner or row["retired"] for row in rows):
            return False
        if action == EMBARK:
            return all(row["colony_id"] is not None and row["ship_id"] is None for row in rows)
    return True


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    if not _probeable(action, target, owner, index):
        raise ValueError("army_management_target_not_current_owned_save_probe")
    if action in (EMBARK, DISBAND):
        army = NativeProbeBinding(field="army", storage_kind="reference_array", reference_type="CArmy",
                                  value=0, reference_ids=tuple(target["army_ids"]))
        return (army, NativeProbeBinding(field="retreat", storage_kind="bool", reference_type="",
                    value=int(target["retreat"]))) if action == EMBARK else (army,)
    if action == RALLY:
        return (NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet",
                                   value=target["fleet_id"]),)
    field, kind, identity = (("planet", "CPlanet", target["planet_id"]) if action == DEPLOY else
                             ("colony", "CColony", target["colony_id"]))
    return (NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field=field, storage_kind="ref", reference_type=kind, value=identity))


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    if (action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("army_management_candidate_request_unsupported")
    wanted = target_for(action, target) if target is not None else None
    array_filter = None
    if action in (EMBARK, DISBAND) and type(where) is dict and "army_ids" in where:
        # Partial-model creation does not carry field validators. Reuse the
        # immutable selection model's exact list/tuple validation explicitly.
        array_filter = target_for(DISBAND, {"army_ids": where["army_ids"]})["army_ids"]
        where = {key:value for key,value in where.items() if key!="army_ids"}
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    if array_filter is not None:
        where = {**(where or {}), "army_ids":array_filter}
    rows, scanned, truncated = [], 0, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        if wanted is not None:
            probes = [wanted]
        elif action in (EMBARK, DISBAND):
            probes = ({"army_ids": [identity], **({"retreat": False} if action == EMBARK else {})}
                      for identity in sorted(index.numeric_map("army"))
                      if (row := _army(index, identity)) is not None and row["owner"] == owner and not row["retired"])
        elif action in (DEPLOY, INCLUDE):
            probes = ({"planet_id": owned[0], "colony_id": colony}
                      for colony in sorted(index.numeric_map("colony"))
                      if (owned := _owned_colony(index, owner, colony)) is not None)
        else:
            country = index.numeric_map("country").get(owner)
            probes = ({"fleet_id": identity} for identity in sorted(owned_fleet_ids(country))) if country else ()
        for probe in probes:
            if scanned >= SCAN_ROW_CAP:
                truncated = True
                break
            scanned += 1
            probe = target_for(action, probe)
            if not matches_where(probe, where) or not _probeable(action, probe, owner, index):
                continue
            state = measure(action, probe, owner, index)
            rows.append({"parameters": probe, "evidence": {
                "ownership": "exact_owned_save_objects_requires_current_native_owner_and_IsValid",
                "price_status": "unknown", "time_status": "unknown",
                "declared_enabled": not state["enabled"] if action in (DEPLOY, INCLUDE, RALLY) else None,
                "eligibility": "save_probe_requires_current_native_validation"}})
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or len(rows) > limit,
            "scan_rows": scanned, "scan_truncated": truncated}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    if not _probeable(action, target, owner, saved.snapshot.index):
        raise ValueError("army_management_before_basis_missing")
    before = measure(action, target, owner, saved.snapshot.index)
    return {"before": before, "target": target, "owner": owner,
            "declared_enabled": not before["enabled"] if action in (DEPLOY, INCLUDE, RALLY) else None,
            "before_game_date": saved.visible["game_date"], "snapshot_id": saved.visible["snapshot_id"]}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches

    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    bound = (before is not None and proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    after, error, verified, stage = None, None, None, None
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        except ValueError as exc:
            error = str(exc)
        if after is not None:
            if action in (EMBARK, DISBAND):
                old, new = before["armies"], after["armies"]
                valid_before = (len(old) == len(target["army_ids"]) == len(new) and
                                all(row and row["army_id"] == identity and row["owner"] == owner
                                    and not row["retired"] for identity, row in zip(target["army_ids"], old)))
                if valid_before and action == DISBAND:
                    # An extant captured army never confirms disband.
                    verified = all(row is None or (row["owner"] in (None, owner) and row["retired"]) for row in new) or None
                    stage = "army_retired_or_absent"
                elif valid_before and action == EMBARK:
                    verified = all(previous["ship_id"] is None and previous["colony_id"] is not None
                                   and current and current["owner"] == owner and not current["retired"]
                                   and current["colony_id"] is None and current["transport"] is not None
                                   for previous, current in zip(old, new)) or None
                    stage = "army_bound_to_transport_ship"
            elif (proof.get("declared_enabled") is (not before["enabled"])
                  and after["enabled"] is proof["declared_enabled"]):
                verified, stage = True, "selected_setting_toggled"
    result = _evidence(save, posted, target, {"before": before, "after": after,
                       "exact_target_binding": bound, "read_error": error}, verified,
                       "department_effect_observed" if verified else "department_effect_remains_unconfirmed")
    if verified:
        result["effect_stage"] = stage
    return result
