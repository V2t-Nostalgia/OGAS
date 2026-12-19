"""Save joins for system orders, orbital occupation and survey progress."""
from functools import lru_cache

from iag.stellaris.game_knowledge import parse_clausewitz

from .department_action_facts import marked_killed, owned_department_fleet, record_id, saved_stockpile
from .fleet_profiles import (
    CONSTRUCTION_SHIP_CLASS, SCIENCE_SHIP_CLASS, direct_bare_scalar,
    integer_scalar, integer_values, optional_section, owned_fleet_ids, quoted_value, repeated_integer,
)


def system_bodies(index, system_id):
    row = index.optional_numeric_map("galactic_object").get(system_id)
    return tuple(dict.fromkeys(repeated_integer(row, "planet"))) if row else ()


def surveyed_by(planet, owner):
    return (owner in integer_values(planet, "surveyed_by") or
            owner in repeated_integer(planet, "surveyed_by"))


def surveyed_planet_ids(index, owner):
    country = index.numeric_map("country").get(owner) or ""
    return country_surveyed_planet_ids(country)


def country_surveyed_planet_ids(country):
    return set(_surveyed_ids(optional_section(country, "surveyed_deposit_holders")))


@lru_cache(maxsize=16)
def _surveyed_ids(holders):
    return {planet for key, fields in parse_clausewitz(holders, preserve_anonymous=True)
            if key == "__block__" and isinstance(fields, list)
            and (holder := dict(fields)).get("type") == "0"
            and (planet := record_id(holder.get("id"))) is not None}


def disabled_ships(index, ship_ids):
    ships = index.optional_numeric_map("ships")
    result = {}
    for sid in ship_ids:
        raw = ships.get(sid)
        if raw and direct_bare_scalar(raw, "disabled_by_event") == "yes":
            result[sid] = "disabled_by_event"
        elif raw and direct_bare_scalar(raw, "disabled") == "yes":
            result[sid] = "disabled"
    return result


def fleet_unavailable(index, raw):
    ships = integer_values(raw, "ships")
    return bool(ships and (integer_scalar(raw, "cached_disabled_ships") == len(ships)
                           or len(disabled_ships(index, ships)) == len(ships)))


def expansion_fleet_ready(index, owner, fleet):
    row = owned_department_fleet(index, owner, fleet["fleet_id"])
    movement = fleet.get("movement", {})
    return bool(row and not fleet_unavailable(index, row) and fleet.get("ship_ids") and fleet.get("mobile") is not False
                and fleet.get("mia_from_system_id") is None and not fleet.get("in_combat_with")
                and movement.get("current_system_id") is not None
                and movement.get("state") in {"move_idle", "move_orbit", "move_formation"}
                and not any(key in {"current_order", "order", "orders"} and isinstance(value, list) and value
                            for key, value in parse_clausewitz(row)))


def staffed_science_fleet(index, owner, fleet):
    leaders = index.optional_numeric_map("leaders")
    return any((row := leaders.get(leader)) and not marked_killed(row)
               and quoted_value(row, "class") == "scientist"
               and integer_scalar(row, "country") == owner
               for leader in fleet.get("leader_ids", ()))


def system_orders(raw, command, station_class, bodies):
    rows = []
    for key, block in parse_clausewitz(raw):
        if key not in {"current_order", "order"} or not isinstance(block, list):
            continue
        for token, fields in block:
            if token != command or not isinstance(fields, list):
                continue
            order = dict(fields)
            holder = dict(order.get("deposit_holder", []))
            planet = record_id(holder.get("id"))
            identity = record_id(order.get("order_id"))
            if (holder.get("type") == "0" and planet in bodies and identity is not None
                    and order.get("class") == station_class):
                rows.append({"planet_id": planet, "order_id": identity})
    return rows


def station_order_funding(raw, fleet_id):
    """Read direct current/queued station orders; absence differs from an empty block."""
    rows = []
    for key, block in parse_clausewitz(raw):
        if key not in {"current_order", "order"} or not isinstance(block, list):
            continue
        for token, fields in block:
            if token != "build_orbital_station_order" or not isinstance(fields, list):
                continue
            order = dict(fields)
            holder = dict(order.get("deposit_holder", []))
            planet, identity = record_id(holder.get("id")), record_id(order.get("order_id"))
            if (holder.get("type") != "0" or planet is None or identity is None
                    or order.get("class") not in {"shipclass_mining_station", "shipclass_research_station"}):
                continue
            resource_block = order.get("resources")
            rows.append({"fleet_id": fleet_id, "order_id": identity,
                         "deposit_holder": {"type": 0, "id": planet},
                         "station_class": order["class"],
                         "queue_phase": "current" if key == "current_order" else "queued",
                         "resources_present": "resources" in order,
                         "resources": dict(resource_block) if isinstance(resource_block, list) else None})
    return rows


def station_occupancy(index, owner=None):
    """Index stationary mining/research fleets by the planet they actually orbit."""
    fleets = index.optional_numeric_map("fleet")
    allowed = (fleets if owner is None else owned_fleet_ids(index.numeric_map("country").get(owner) or ""))
    result = {}
    for fleet_id in allowed:
        row = fleets.get(fleet_id)
        if not row or marked_killed(row):
            continue
        kind = direct_bare_scalar(row, "ship_class")
        if kind not in {"shipclass_mining_station", "shipclass_research_station"}:
            continue
        if owner is not None and not owned_department_fleet(index, owner, fleet_id):
            continue
        orbit = optional_section(optional_section(row, "movement_manager"), "orbit")
        planet = integer_scalar(optional_section(orbit, "orbitable"), "planet")
        if planet is not None and integer_values(row, "ships"):
            result.setdefault(planet, {})[kind] = fleet_id
    return result


def active_station_order_targets(index, owner):
    """T375: own current/sub-orders already reserve their deposit holders."""
    reserved = set()

    def visit(block):
        for token, value in block:
            if not isinstance(value, list):
                continue
            if token == 'build_orbital_station_order':
                holder = dict(dict(value).get('deposit_holder', ()))
                planet = record_id(holder.get('id'))
                if holder.get('type') == '0' and planet is not None:
                    reserved.add(planet)
            visit(value)

    country = index.numeric_map('country').get(owner) or ''
    for fleet_id in owned_fleet_ids(country):
        raw = owned_department_fleet(index, owner, fleet_id)
        if raw:
            for key, value in parse_clausewitz(raw):
                if key in ("current_order", "order", "orders") and isinstance(value, list):
                    visit(value)
    return reserved


def measure_expansion(action, target, owner, index, descriptor):
    raw = owned_department_fleet(index, owner, target["fleet_id"])
    ship_class = SCIENCE_SHIP_CLASS if descriptor.station_class is None else CONSTRUCTION_SHIP_CLASS
    bodies = system_bodies(index, target["system_id"])
    if not raw or direct_bare_scalar(raw, "ship_class") != ship_class or not bodies:
        return None
    if descriptor.station_class is None:
        planets = index.planets()
        surveyed = surveyed_planet_ids(index, owner)
        completed = {planet: planet for planet in bodies
                     if planet in surveyed or surveyed_by(planets.get(planet) or "", owner)}
    elif action == "build_outpost":
        system = index.numeric_map("galactic_object")[target["system_id"]]
        completed = {}
        planets = index.planets()
        for base in integer_values(system, "starbases"):
            if base == 0xFFFFFFFF:
                continue
            identity = index.starbase_identities().get(base, {})
            station = identity.get("station_fleet_id")
            if (station is not None and identity.get("system_id") == target["system_id"]
                    and identity.get("owner_country_id") == owner
                    and quoted_value(index.starbases().get(base) or "", "level") == "starbase_level_outpost"):
                for planet in bodies:
                    if integer_scalar(planets.get(planet) or "", "orbital_defence") == station:
                        completed[planet] = base
    else:
        stations = station_occupancy(index, owner)
        completed = {planet: kinds[descriptor.station_class] for planet in bodies
                     if descriptor.station_class in (kinds := stations.get(planet, {}))}
    return {"orders": system_orders(raw, descriptor.command, descriptor.station_class, bodies),
            "completed": [{"planet_id": planet, "object_id": obj} for planet, obj in sorted(completed.items())]}


def station_effect_facts(target, owner, index, descriptor):
    """Station-only evidence: live hull links and an authorized preexisting ID set."""
    facts = measure_expansion(descriptor.action_type, target, owner, index, descriptor)
    if facts is None:
        return None
    fleets = index.optional_numeric_map("fleet")
    ships = index.optional_numeric_map("ships")
    owned = owned_fleet_ids(index.numeric_map("country").get(owner) or "")
    facts["existing_owned_fleet_ids"] = sorted(owned)
    facts["existing_owned_ship_ids"] = sorted({ship for fleet in owned
        for ship in integer_values(fleets.get(fleet) or "", "ships")})
    facts["actor_starbases"] = sorted([row["starbase_index"], row["station_ship_id"]]
        for row in index.starbase_identities().values() if row.get("system_id") == target["system_id"]
        and row.get("owner_country_id") == owner and row.get("ownership_status") == "resolved")
    facts["system_owner_country_ids"] = sorted({row["owner_country_id"]
        for row in index.starbase_identities().values() if row.get("system_id") == target["system_id"]
        and row.get("owner_country_id") is not None})
    deposits = index.optional_numeric_map("deposit")
    planets = index.planets()
    facts["planet_deposits"] = {str(planet): [
        {"deposit_id": deposit, "rule_key": quoted_value(deposits.get(deposit) or "", "type"),
         "deposit_holder": {"type": integer_scalar(optional_section(deposits.get(deposit) or "", "deposit_holder"), "type"),
                            "id": integer_scalar(optional_section(deposits.get(deposit) or "", "deposit_holder"), "id")}}
        for deposit in integer_values(planets.get(planet) or "", "deposits")]
        for planet in system_bodies(index, target["system_id"])}
    completed = []
    for row in facts["completed"]:
        fleet = row["object_id"]
        raw = fleets[fleet]
        hulls = integer_values(raw, "ships")
        if not hulls or any(not (ship := ships.get(hull)) or marked_killed(ship)
                            or integer_scalar(ship, "fleet") != fleet for hull in hulls):
            continue
        completed.append({**row, "ship_ids": sorted(hulls), "ship_class": descriptor.station_class,
                          "owner_country_id": owner,
                          "controller_country_id": integer_scalar(raw, "controller"),
                          "orbit_planet_id": row["planet_id"]})
    facts["completed"] = completed
    facts["order_funding"] = [row for fleet in sorted(owned)
        if (raw := owned_department_fleet(index, owner, fleet))
        for row in station_order_funding(raw, fleet)]
    stock = saved_stockpile(index.numeric_map("country").get(owner) or "")
    facts["resource_stockpile"] = ({k: str(v) for k, v in stock.items()} if stock is not None else None)
    return facts
