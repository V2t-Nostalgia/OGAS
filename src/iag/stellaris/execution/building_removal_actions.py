"""Exact owned building removal through the shared generated-command route."""
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.planet_profiles import extract_profiles
from iag.stellaris.state.department_action_facts import owned_colony_planet, saved_stockpile, marked_killed
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .candidate_filters import (
    SCAN_ROW_CAP,
    definition_produces,
    matches_where,
    validate_resource_key,
    validate_where,
)
from .native_runtime import NativeProbeBinding


def owned_buildings(index, owner):
    records = index.optional_numeric_map("buildings")
    return [(planet["colony_id"], {**building, "planet_id": planet["planet_id"],
             "district_id": district["district_id"], "zone_id": zone["zone_id"],
             "slot_selector": zone["slot_selector"]}) for planet in
            extract_profiles(index.text, owner=owner, state_index=index)["planets"]
            if owned_colony_planet(index, owner, planet["colony_id"]) is not None
            for district in planet["districts"] for zone in district["zones"]
            for building in zone["buildings"] if building.get("object_id") is not None
            and records.get(building["object_id"]) and not marked_killed(records[building["object_id"]])
            and building.get("type")]


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action != "demolish_building" or lots != 1 or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("Unsupported building removal query")
    spec = builtin_action_registry().get(action)
    wanted = spec.validate_target(target).model_dump(mode="json") if target else None
    where = validate_where(spec, where)
    resource_key = validate_resource_key(resource_key)
    rows = []
    scan_rows = 0
    scan_truncated = False
    if saved.same_version:
        rules_index = getattr(getattr(saved, "rules", None), "index", None)
        for colony, building in owned_buildings(saved.snapshot.index, saved.visible["country_id"]):
            if scan_rows >= SCAN_ROW_CAP:
                scan_truncated = True
                break
            selected = {"colony_id": colony, "building_object_id": building["object_id"]}
            if wanted is not None and selected != wanted:
                continue
            if not matches_where(selected, where):
                continue
            if definition_key is not None and building["type"] != definition_key:
                continue
            if resource_key is not None:
                if resource_key not in definition_produces(
                        rules_index, "buildings", building["type"], resource_key=resource_key):
                    continue
            scan_rows += 1
            rows.append({"parameters": selected, "evidence": {"building_type": building["type"],
                         "ownership_source": "scoped_colony_zone_building_link"}})
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": scan_truncated or len(rows) > limit,
            "scan_rows": scan_rows, "scan_truncated": scan_truncated}


def _building(index, owner, target):
    if owned_colony_planet(index, owner, target["colony_id"]) is None:
        return None
    return next((building for colony, building in owned_buildings(index, owner)
                 if colony == target["colony_id"] and building["object_id"] == target["building_object_id"]), None)


def bindings(action, target, owner, index, catalog=None):
    target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    if _building(index, owner, target) is None:
        raise ValueError("Building does not belong to the exact actor colony")
    # These are CRef fields in the generated Windows SDK, not i32 values.
    return tuple(NativeProbeBinding(field=field, storage_kind="ref", reference_type=reference_type, value=value)
                 for field, reference_type, value in (
                     ("colony", "CColony", target["colony_id"]),
                     ("building", "CBuilding", target["building_object_id"]),
                     ("building_owner", "CCountry", owner)))


def _resources(index, owner):
    # Preserve the exact saved decimals in the JSON evidence, without a global
    # serializer fallback or changing the arithmetic representation elsewhere.
    stockpile = saved_stockpile(index.numeric_map("country").get(owner, ""))
    return None if stockpile is None else {key: str(value) for key, value in stockpile.items()}


def _location_retained(index, owner, target, before):
    """A destroyed/replaced colony, district or zone is not a demolition witness."""
    if not before or before.get("object_id") != target["building_object_id"]:
        return False
    if before.get("position") is None:
        return False
    return any(planet["planet_id"] == before.get("planet_id")
               and planet["colony_id"] == target["colony_id"]
               and district["district_id"] == before.get("district_id")
               and zone["zone_id"] == before.get("zone_id")
               and zone["slot_selector"] == before.get("slot_selector")
               for planet in extract_profiles(index.text, owner=owner, state_index=index)["planets"]
               for district in planet["districts"] for zone in district["zones"])


def basis(action, target, owner, saved, **proof):
    index = saved.snapshot.index
    return {"before": _building(index, owner, target), "owner": owner,
            "target": target, "resources_before": _resources(index, owner)}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    colony = owned_colony_planet(index, owner, target["colony_id"])
    after = _building(index, owner, target) if colony else None
    raw_building = index.optional_numeric_map("buildings").get(target["building_object_id"])
    removed = raw_building is None or marked_killed(raw_building)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified = (True if before and proof.get("owner") == owner and proof.get("target") == target
                and colony is not None and _location_retained(index, owner, target, before)
                and after is None and removed and all(dates) and dates[1] >= dates[0] else None)
    return _evidence(save, posted, target,
        {"before": before, "after": after, "owned_colony_retained": colony is not None,
         "resources_before": proof.get("resources_before"),
         "resources_after": _resources(index, owner)},
        verified, "exact_owned_building_removed" if verified else "building_removal_unconfirmed")
