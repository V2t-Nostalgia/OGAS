"""Player construction targets, native selectors and attributable save observations."""
from __future__ import annotations

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import (
    owned_colony_construction_queue, owned_colony_planet, owned_queue_items,
)
from iag.stellaris.state.fleet_profiles import integer_scalar, integer_values, optional_section, quoted_value
from iag.stellaris.state.planet_profiles import district_slot_objects
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .candidate_filters import (
    ENUMERATION_BUDGET,
    SCAN_ROW_CAP,
    definition_produces,
    matches_where,
    validate_resource_key,
    validate_where,
)
from .product_hooks import native_bindings

ACTIONS = {
    "build_district": ("districts", "district_type"),
    "build_zone": ("zones", "zone_type"),
    "set_starbase_module": ("starbase_modules", "component_id"),
    "set_starbase_building": ("starbase_buildings", "component_id"),
}
CONSTRUCTION_PENDING_STAGES = frozenset({"order_recorded", "construction_in_progress"})


def _district(index, owner, colony_id, district_id):
    if not owned_colony_planet(index, owner, colony_id):
        return None
    colony = index.numeric_map("colony").get(colony_id, "")
    if district_id not in integer_values(colony, "districts"):
        return None
    return index.numeric_map("districts").get(district_id)


def _slot(index, owner, target):
    district = _district(index, owner, target["colony_id"], target["district_id"])
    if not district:
        raise ValueError("District is absent from the owned colony")
    slots = district_slot_objects(district)
    ordinal = target["slot_index"]
    if ordinal >= len(slots) or slots[ordinal] is None:
        raise ValueError("The current district has no such zone slot")
    slot_id = slots[ordinal]
    raw = index.numeric_map("zone_slots").get(slot_id)
    if not raw:
        raise ValueError("Zone slot reference is unresolved")
    return slot_id, raw


def _starbase(index, owner, starbase_id):
    if index.starbase_identities().get(starbase_id, {}).get("owner_country_id") != owner:
        return None
    return index.starbases().get(starbase_id)


def _component_slots(raw, name):
    return {int(k): v for k, v in parse_clausewitz(optional_section(raw, name))
            if k.isdecimal() and isinstance(v, str)}


def bindings(action, target, owner, index, catalog=None):
    target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    key = target[ACTIONS[action][1]]
    if "." in key:
        raise ValueError("Construction definition keys cannot contain selector separators")
    if action in {"build_district", "build_zone"}:
        queue = owned_colony_construction_queue(index, owner, target["colony_id"])
        if queue is None:
            raise ValueError("Owned colony construction queue is unresolved")
        if action == "build_district":
            selector = f"district.{target['colony_id']}.{queue}.{key}"
        else:
            slot, _ = _slot(index, owner, target)
            selector = f"zone.{target['colony_id']}.{target['district_id']}.{slot}.{key}"
    else:
        raw = _starbase(index, owner, target["starbase_id"])
        queue = integer_scalar(raw, "build_queue") if raw else None
        if queue is None or owned_queue_items(index, owner, queue) is None:
            raise ValueError("Owned starbase construction queue is unresolved")
        kind = action.removeprefix("set_")
        selector = f"{kind}.{target['starbase_id']}.{target['slot_index']}.{key}"
    return native_bindings(action, {"country": owner, "queue": queue, "buildable": selector})


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None,
               scan_cap=SCAN_ROW_CAP):
    if (action not in ACTIONS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1):
        raise ValueError("Unsupported player construction candidate request")
    if type(scan_cap) is not int or not limit <= scan_cap <= SCAN_ROW_CAP:
        raise ValueError("Scan cap must stay within the internal scan budget")
    if definition_key is not None and (type(definition_key) is not str or not 1 <= len(definition_key) <= 160):
        raise ValueError("Expected a construction definition key")
    resource_key = validate_resource_key(resource_key)
    spec = builtin_action_registry().get(action)
    where = validate_where(spec, where)
    wanted = spec.validate_target(target).model_dump(mode="json") if target is not None else None
    rows = []
    scan_probes = 0
    scan_truncated = False
    family, key_field = ACTIONS[action]
    def result(truncated=False):
        return {"schema": "saved_department_candidates.v1", "action_type": action,
                "status": "observed" if saved.same_version else "rules_version_mismatch",
                "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
                "authority": "saved_candidate_requires_current_native_validation",
                "candidates": rows[:limit], "truncated": truncated or len(rows) > limit or scan_truncated,
                "scan_probes": scan_probes, "scan_rows": len(rows), "scan_truncated": scan_truncated}
    if not saved.same_version:
        return result()
    from iag.rules.saved_department_actions import disabled, members
    rules_index = getattr(getattr(saved, "rules", None), "index", None)
    definitions = [(node.key, source) for source, node in saved.rules.index.effective_roots(family)
                   if not disabled(node) and members(node, "prerequisites") <= saved.known
                   and (wanted is None or node.key == wanted[key_field])
                   and (definition_key is None or node.key == definition_key)
                   and (where is None or key_field not in where or node.key == where[key_field])
                   and (resource_key is None
                        or resource_key in definition_produces(rules_index, family, node.key, node,
                                                               resource_key=resource_key))]
    targets = []
    if action in {"build_district", "build_zone"}:
        planets = saved.planets
        if action == "build_district" and wanted is None and definition_key is None and not where and resource_key is None:
            from iag.rules.economic_discovery import (
                PRODUCTION, district_investment_funded, established_districts, shortage_resources,
            )

            economy = saved.order_domain("economy") if hasattr(saved, "order_domain") else saved.visible.get("domains", {}).get("economy", {})
            preferred = ([PRODUCTION[r][1] for r in shortage_resources(economy)]
                         if district_investment_funded(economy) else [])
            if preferred:
                priority = {key: i for i, key in enumerate(preferred)}
                definitions.sort(key=lambda row: priority.get(row[0], len(priority)))
                established = set(established_districts(economy, preferred[0]))
                planets = sorted(planets, key=lambda planet: planet.get("colony_id") not in established)
        for planet in planets:
            colony = planet.get("colony_id")
            if owned_colony_construction_queue(saved.snapshot.index, saved.actor, colony) is None:
                continue
            if action == "build_district":
                targets.append({"colony_id": colony})
            else:
                for district in planet.get("districts", []):
                    raw = _district(saved.snapshot.index, saved.actor, colony, district["district_id"])
                    for ordinal, slot in enumerate(district_slot_objects(raw or "")):
                        if slot is not None:
                            targets.append({"colony_id": colony, "district_id": district["district_id"], "slot_index": ordinal})
    else:
        kind = action.removeprefix("set_starbase_")
        for base in saved.expansion["starbases"]:
            if not base["build_queue"]:
                continue
            count = int(base["level_rule"].get(f"{kind}_slot_count") or 0)
            for slot in range(count):
                targets.append({"starbase_id": base["starbase_index"], "slot_index": slot})
    # Location targets whose non-key fields are pinned by `where` never enter
    # the probe loop below, so they never spend the scan budget.
    if where is not None:
        location_fields = set(where) - {key_field}
        if location_fields:
            targets = [location for location in targets
                       if all(location.get(key) == where[key] for key in location_fields)]
    # Exact coverage accounting: scan_truncated means at least one probeable
    # (location, definition) combination of the filtered domain was never
    # measured. Combinations contradicted by an exact target are not probeable
    # and leave no budget.
    scan_truncated = False
    # Interleave colonies before spending the bounded validation/scan allowance.
    from itertools import zip_longest
    grouped = {}
    for location in targets:
        grouped.setdefault(location.get("colony_id", location.get("starbase_id")), []).append(location)
    def colony_domain(locations):
        return ((location,pair) for location in locations for pair in definitions
                if wanted is None or {**location,key_field:pair[0]} == wanted)
    domain = (item for group in zip_longest(*(colony_domain(locations) for locations in grouped.values()))
              for item in group if item is not None)
    for location, (key, source) in domain:
        if scan_probes >= ENUMERATION_BUDGET or len(rows) >= scan_cap:
            scan_truncated = True  # This next filtered combination was not measured.
            break
        selected = {**location, key_field: key}
        scan_probes += 1
        before = measure(action, selected, saved.actor, saved.snapshot.index)
        if before is None or (action != "build_district" and before["type"] == key):
            continue
        if before["pending_target_items"]:
            continue  # Wait for work already queued at this same target/slot.
        if action == "set_starbase_building" and key in before["installed_types"]:
            continue
        rows.append({"parameters": spec.validate_target(selected).model_dump(mode="json"),
                     "evidence": {"rule": f"{source.relative_path}:{source.line}",
                                  "price": None, "price_status": "unknown",
                                  "eligibility": "owned_save_target_requires_current_native_validation"}})
    return result()


def measure(action, target, owner, index):
    if action in {"build_district", "build_zone"}:
        colony_id = target["colony_id"]
        if not owned_colony_planet(index, owner, colony_id):
            return None
        queue = owned_colony_construction_queue(index, owner, colony_id)
        if action == "build_district":
            raw = index.numeric_map("colony").get(colony_id, "")
            districts = index.numeric_map("districts")
            matching = [districts[ref] for ref in integer_values(raw, "districts")
                        if ref in districts and quoted_value(districts[ref], "type") == target["district_type"]]
            levels = [integer_scalar(raw, "level") for raw in matching]
            if any(level is None for level in levels):
                return None
            observed = {"level": sum(levels)}
            fields = {"kind": "district", "colony_id": colony_id, "district_type": target["district_type"]}
        else:
            try:
                slot_id, slot = _slot(index, owner, target)
            except ValueError:
                return None
            zone_id = integer_scalar(slot, "zone")
            zone = index.numeric_map("zones").get(zone_id)
            # Empty 4.6 slots omit the zone field (T-147 click-before witness).
            if zone_id not in (None, 0xffffffff) and not zone:
                return None
            observed = {"slot_id": slot_id, "zone_id": zone_id, "type": quoted_value(zone, "type") if zone else None}
            fields = {"kind": "zone", "colony_id": colony_id, "district_id": target["district_id"],
                      "slot_selector": target["slot_index"], "zone_type": target["zone_type"]}
    else:
        raw = _starbase(index, owner, target["starbase_id"])
        if not raw:
            return None
        queue = integer_scalar(raw, "build_queue")
        kind = action.removeprefix("set_starbase_")
        slots = _component_slots(raw, "modules" if kind == "module" else "buildings")
        observed = {"type": slots.get(target["slot_index"]), "installed_types": list(slots.values())}
        fields = {"kind": "starbase_" + kind, "starbase_object": target["starbase_id"],
                  "component_id": target["component_id"], "slot_index": target["slot_index"]}
    items = owned_queue_items(index, owner, queue) if queue is not None else None
    if items is None:
        return None
    observed["queue"] = queue
    matching = [row for row in items if all(row.get(k) == v for k, v in fields.items())]
    observed["queue_items"] = [row["item_id"] for row in matching]
    observed["orders"] = [{key: row[key] for key in ("item_id", "progress", "progress_needed", "resources")}
                          for row in matching]
    position = {key: value for key, value in fields.items()
                if action == "build_district" or key not in {"zone_type", "component_id"}}
    observed["pending_target_items"] = [row["item_id"] for row in items
                                        if all(row.get(k) == v for k, v in position.items())]
    return observed


def basis(action, target, owner, saved, **proof):
    return {"before": measure(action, target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    before = (posted.get("department_effect_basis") or {}).get("before")
    after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"])) if before is not None else None
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage = None, None
    if before is not None and after is not None and post_date and save_date and save_date >= post_date:
        added = set(after["queue_items"]) - set(before["queue_items"])
        if after["queue"] == before["queue"] and added:
            started = any(row["item_id"] in added and (row["progress"] or 0) > 0 for row in after["orders"])
            verdict, stage = True, "construction_in_progress" if started else "order_recorded"
        if action == "build_district":
            completed = after["level"] == before["level"] + 1
        else:
            key = target[ACTIONS[action][1]]
            completed = before["type"] != key and after["type"] == key
            if action == "build_zone":
                completed = completed and after["slot_id"] == before["slot_id"]
        if completed:
            verdict, stage = True, "construction_completed"
    reason = "department_effect_observed" if verdict else "department_effect_remains_unconfirmed"
    evidence = _evidence(save, posted, target, {"before": before, "after": after}, verdict, reason)
    if stage:
        evidence["effect_stage"] = stage
    return evidence
