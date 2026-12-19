"""Exact 4.6 save joins shared by candidate and effect readers."""
from decimal import Decimal

from iag.stellaris.game_knowledge import NUMERIC_RE, parse_clausewitz
from iag.stellaris.state.extract_game_state import construction_item_profile
from iag.stellaris.state.fleet_profiles import (
    anonymous_sections, describe_queue_position, direct_bare_scalar, integer_scalar, integer_values, optional_section, owned_fleet_ids,
)
from iag.stellaris.state.planet_profiles import find_braced_section, planet_active_modifiers


def record_id(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and int(value) < 0xFFFFFFFF else None


def country_actions(raw, *, entries=None):
    data = dict(entries if entries is not None else parse_clausewitz(raw, preserve_anonymous=True))
    policies = {}
    for kind, row in data.get("active_policies", []):
        if kind != "__block__":
            continue
        item = dict(row)
        if item.get("policy") and item.get("selected"):
            policies[item["policy"]] = {"selected": item["selected"], "date": item.get("date")}
    edicts = {}
    # The economy module also has nested edicts expense tables. Only the
    # country's direct-child list records active edicts.
    for kind, row in data.get("edicts", []):
        if kind != "__block__":
            continue
        item = dict(row)
        if key := item.get("edict"):
            edicts[key] = item.get("start_date")
    return {"policies": policies, "edicts": edicts,
            "traditions": {value for key, value in data.get("traditions", []) if key == "__value__"},
            "tradition_categories": {value for key, value in data.get("tradition_categories", []) if key == "__value__"}}


def owned_queue_items(index, owner, queue_id):
    """Return only linked items owned and paid by this country."""
    queue = index.construction_queues().get(queue_id)
    if not queue or integer_scalar(queue, "owner") != owner:
        return None
    item_ids = integer_values(queue, "items")
    records = index.construction_items()
    result = []
    simultaneous = integer_scalar(queue, "simultaneous")
    for position, item_id in enumerate(item_ids, 1):
        item = records.get(item_id)
        if not item:
            return None
        if integer_scalar(item, "paying_country") == owner and integer_scalar(item, "queue") == queue_id:
            profile = construction_item_profile(item_id, item, state_index=index)
            describe_queue_position(profile, position, simultaneous)
            result.append(profile)
    return result


def owned_colony_planet(index, owner, colony_id):
    raw_colony = index.numeric_map("colony").get(colony_id)
    if not raw_colony:
        return None
    carrier = dict(parse_clausewitz(optional_section(raw_colony, "carrier")))
    planet_id = record_id(carrier.get("reference")) if carrier.get("type") == "planet" else None
    planet = index.planets().get(planet_id)
    if planet and integer_scalar(planet, "owner") == owner and integer_scalar(planet, "colony") == colony_id:
        return planet_id, planet
    return None


def owned_colony_construction_queue(index, owner, colony_id):
    """Join the colony's planet and its owned construction queue."""
    colony = owned_colony_planet(index, owner, colony_id)
    if colony is None:
        return None
    planet_id, planet = colony
    queue_id = record_id(direct_bare_scalar(planet, "build_queue"))
    queue = index.construction_queues().get(queue_id)
    if not queue or integer_scalar(queue, "owner") != owner:
        return None
    location = optional_section(queue, "location")
    if (direct_bare_scalar(queue, "type") == "planet" and integer_scalar(location, "id") == planet_id):
        return queue_id
    return None


def market_counter(index, owner, direction, ordinal):
    """Read an extant full country reference through the market's slot-index key.

    4.6 market resources_bought/resources_sold serialize the CCountry slot (low
    24 bits), while country objects and monthly trades serialize the full ref.
    T-194 managed-empire same-day pairs verify the join and stock/currency delta.
    Never normalize the execution actor or resolve a different live generation.
    """
    if not index.numeric_map("country").get(owner):
        return None
    market_country_slot = owner & 0x00FFFFFF
    market = index.optional_section("market")
    if not market:
        return None
    try:
        block = find_braced_section(market, f"resources_{direction}", allow_indent=True)
    except ValueError:
        return 0
    own = None
    for key, value in parse_clausewitz(block):
        if key == "country":
            own = record_id(value)
        elif key == "amount" and own == market_country_slot:
            amounts = [v for k, v in value if k == "__value__"]
            if 0 <= ordinal < len(amounts):
                raw = amounts[ordinal]
                return int(raw) if raw.isdecimal() else None
            return None
    return 0


def planet_modifier_keys(raw):
    yield from planet_active_modifiers(raw)
    for key, value in parse_clausewitz(raw):
        if key == "planet_modifier" and isinstance(value, str):
            yield value
        elif key == "modifier" and isinstance(value, list):
            modifier = dict(value).get("modifier")
            if isinstance(modifier, str):
                yield modifier


def active_colonization_order(fleet):
    """The primary order's planet, separate from the fleet's movement target."""
    order = optional_section(fleet, "current_order")
    return record_id(dict(parse_clausewitz(optional_section(order, "colonize_planet_order"))).get("planet"))


def marked_killed(record):
    return (direct_bare_scalar(record, "killed") == "yes"
            or direct_bare_scalar(optional_section(record, "properties"), "killed") == "yes")


def saved_stockpile(raw_country):
    modules = optional_section(raw_country, "modules")
    economy = optional_section(modules, "standard_economy_module")
    stock = optional_section(economy, "resources")
    if not stock:
        return None
    return {key: Decimal(value) for key, value in parse_clausewitz(stock)
            if isinstance(value, str) and NUMERIC_RE.fullmatch(value)}


def owned_department_fleet(index, owner, fleet_id):
    """Use full save object IDs and reject mismatched recorded controllers."""
    raw = index.optional_numeric_map("fleet").get(fleet_id)
    country = index.numeric_map("country").get(owner, "")
    if not raw or fleet_id not in owned_fleet_ids(country) or marked_killed(raw):
        return None
    for key in ("owner", "controller"):
        country_id = record_id(direct_bare_scalar(raw, key))
        if country_id is not None and country_id != owner:
            return None
    return raw


def fleet_ships(index, owner, fleet_id):
    raw = index.numeric_map("country").get(owner)
    if not raw:
        return None
    owned = owned_fleet_ids(raw)
    if fleet_id not in owned:
        return []
    fleet = index.optional_numeric_map("fleet").get(fleet_id)
    if not fleet:
        return None
    return [] if marked_killed(fleet) else integer_values(fleet, "ships")


def owned_ship_design_sources(index, owner):
    """Join live owned ship objects to the exact saved design implementation."""
    country = index.numeric_map("country").get(owner, "")
    fleets = index.optional_numeric_map("fleet")
    ships = index.optional_numeric_map("ships")
    sources = {}
    for fleet_id in integer_values(optional_section(country, "fleets_manager"), "owned_fleets"):
        fleet = fleets.get(fleet_id)
        if not fleet or marked_killed(fleet):
            continue
        for ship_id in integer_values(fleet, "ships"):
            ship = ships.get(ship_id)
            if not ship or marked_killed(ship):
                continue
            design_id = integer_scalar(optional_section(ship, "ship_design_implementation"), "design")
            if design_id is not None and design_id < 0xFFFFFFFF:
                sources.setdefault(design_id, []).append(ship_id)
    return {design_id: sorted(ids) for design_id, ids in sources.items()}
