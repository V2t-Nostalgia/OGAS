"""Actor-scoped save facts for Willpower receipts."""
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import fleet_ships
from iag.stellaris.state.empire_profiles import (
    _entries, _reference, _tenet_rows, owned_arkship_halls, owned_galactic_halls,
)
from iag.stellaris.state.fleet_profiles import current_ship_size_evidence


def _measure_ideology(index, raw_country, target, owner):
    country = dict(parse_clausewitz(raw_country, preserve_anonymous=True))
    module = _entries(country.get("modules")).get("standard_ideology_module")
    if not isinstance(module, list):
        return None
    module = dict(module)
    manager = dict(parse_clausewitz(index.optional_section("ideologies"), preserve_anonymous=True))
    record = _entries(_entries(manager.get("ideologies")).get(str(target["ideology_id"])))
    selected, selectable, rerolls = _tenet_rows(index, record, module)
    return {"adopted": _reference(module.get("adopted_ideology")),
            "active_tenet_ids": [row["tenet_id"] for row in selected],
            "custodian": _reference(record.get("custodian")),
            "selectable": selectable if record.get("custodian") == str(owner) else None,
            "reroll_counts": rerolls if record.get("custodian") == str(owner) and selectable is not None else None,
            "last_reroll_date": record.get("last_reroll_date") if record.get("custodian") == str(owner) else None}


def measure_willpower_effect(action, target, owner, index, raw_country):
    if action in {"adopt_ideology", "abandon_ideology", "select_ideology_tenet", "reroll_ideology_tenets"}:
        return _measure_ideology(index, raw_country, target, owner)
    if action in {"build_galactic_hall", "build_galactic_hall_module"}:
        halls = owned_galactic_halls(index, owner)
        if halls is None:
            return None
        if action == "build_galactic_hall":
            return {"matching_halls": [row["megastructure_id"] for row in halls
                                      if row["type"] == target["structure_key"] and row["planet_id"] == target["planet_id"]]}
        hall = next((row for row in halls if row["megastructure_id"] == target["megastructure_id"]), None)
        return {"modules": [row for row in hall["modules"] if row["type"] == target["module_key"]]} \
            if hall and hall["modules"] is not None else None
    if action == "build_arkship_galactic_hall":
        bases = owned_arkship_halls(index, owner, include_without_hall=True)
        base = next((row for row in bases or [] if row["starbase_id"] == target["starbase_id"]), None)
        if base is None:
            return None
        slot = next((slot for slot in base["module_slots"] if slot["slot_index"] == target["slot_index"]), {})
        return {"station_ship_id": base["station_ship_id"], "module_key": slot.get("type")}
    ship_id, fleet_id, planet_id = (target[key] for key in ("ship_id", "fleet_id", "planet_id"))
    ships = index.optional_numeric_map("ships")
    designs = index.optional_numeric_map("ship_design")
    ship_ids = fleet_ships(index, owner, fleet_id)
    planet = index.planets().get(planet_id)
    if ship_ids is None or planet is None:
        return None
    envoy = ship_id in ship_ids and "cultural_envoy_ship" in current_ship_size_evidence([ship_id], ships, designs)["sizes"]
    # The target's marker is visible for an owned colony but cannot identify the ordering ship.
    row = dict(parse_clausewitz(planet))
    owned = row.get("owner") == str(owner)
    marker = "cultural_envoy_convert_in_progress"
    named_marker = owned and marker in _entries(row.get("flags"))
    return {"owned_envoy_in_fleet": envoy, "target_is_owned": owned,
            "target_conversion_in_progress_marker": True if named_marker else None}


def willpower_transition(action, target, before, after, post_date):
    if action == "adopt_ideology" and before["adopted"] is None:
        return True if after["adopted"] == target["ideology_id"] else None
    if action == "abandon_ideology" and before["adopted"] == target["ideology_id"]:
        return True if after["adopted"] is None else None
    if action == "select_ideology_tenet" and before["adopted"] == after["adopted"] == target["ideology_id"]:
        return (True if target["tenet_id"] in set(after["active_tenet_ids"]) - set(before["active_tenet_ids"]) else None)
    if action == "reroll_ideology_tenets":
        tier = target["tier"]
        rerolled = game_date_parts(after["last_reroll_date"])
        if (before["custodian"] is not None and before["custodian"] == after["custodian"]
                and before["selectable"] is not None and after["selectable"] is not None
                and rerolled and rerolled >= post_date and before["last_reroll_date"] != after["last_reroll_date"]):
            old = {row["tenet_id"] for row in before["selectable"] if row["tier"] == tier}
            new = {row["tenet_id"] for row in after["selectable"] if row["tier"] == tier}
            return True if old and new and old != new else None
    if action == "build_galactic_hall" and not before["matching_halls"]:
        return True if after["matching_halls"] else None
    if action == "build_galactic_hall_module" and not before["modules"]:
        return True if any((date := game_date_parts(row["construction_date"])) and date >= post_date
                           for row in after["modules"]) else None
    if action == "build_arkship_galactic_hall" and before["station_ship_id"] == after["station_ship_id"]:
        return True if before["module_key"] != target["module_key"] == after["module_key"] else None
    # The cultural envoy's exact serialized conversion target has no positive witness.
    return None
