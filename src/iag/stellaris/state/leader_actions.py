"""Country-scoped saved leader pool, empty posts and attributable effects."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import (
    fleet_ships, marked_killed, owned_colony_planet, owned_department_fleet, record_id,
)
from iag.stellaris.state.fleet_profiles import (
    SCIENCE_SHIP_CLASS, MILITARY_SHIP_CLASS, direct_bare_scalar, integer_scalar,
    integer_values, optional_section, owned_fleet_ids,
)
from iag.stellaris.state.planet_profiles import parse_numeric_map
from iag.stellaris.execution.leader_actions import LEADER_ACTIONS


def scalar(raw, name):
    return dict(parse_clausewitz(raw)).get(name) if raw else None


def council_positions(index, owner):
    manager = index.optional_section("council_positions")
    inner = optional_section(manager, "council_positions") or manager
    return {identity: raw for identity, raw in parse_numeric_map(inner.strip()).items()
            if raw and integer_scalar(raw, "country") == owner} if inner else {}


def location(raw, name="location"):
    value = optional_section(raw, name)
    if not value:
        return None
    data = dict(parse_clausewitz(value))
    return {"type": data.get("type"), "id": record_id(data.get("id")),
            "assignment": data.get("assignment"), "position": data.get("position")}


def owned_leaders(index, owner):
    raw = index.numeric_map("country").get(owner)
    return set(integer_values(raw, "owned_leaders")) if raw else set()


def scoped_leaders(index, owner):
    return {identity: raw for identity, raw in index.optional_numeric_map("leaders").items()
            if raw and integer_scalar(raw, "country") == owner and not marked_killed(raw)}


def _empty(value):
    return value in (None, 0xFFFFFFFF)


def destination(index, owner, description, target):
    """Resolve semantic IDs to the saved native location; never accept a caller's ship/colony pointer."""
    op = description.operation
    if op == "assign_ship":
        fid = target["fleet_id"]
        fleet = owned_department_fleet(index, owner, fid)
        ships = fleet_ships(index, owner, fid)
        expected = SCIENCE_SHIP_CLASS if description.leader_class == "scientist" else MILITARY_SHIP_CLASS
        if not fleet or scalar(fleet, "ship_class") != expected or not ships:
            return None
        first = index.optional_numeric_map("ships").get(ships[0])
        if not first:
            return None
        return {"kind": "ship", "id": ships[0], "occupant": record_id(direct_bare_scalar(first, "leader")),
                "fleet_id": fid}
    if op == "assign_planet":
        pid = target["planet_id"]
        planet = index.planets().get(pid)
        cid = integer_scalar(planet, "colony") if planet else None
        linked = owned_colony_planet(index, owner, cid)
        if not linked or linked[0] != pid:
            return None
        colony = index.numeric_map("colony").get(cid)
        return {"kind": "planet", "id": cid, "occupant": record_id(direct_bare_scalar(colony, "governor"))}
    if op == "assign_council":
        identity = target["council_position_id"]
        raw = council_positions(index, owner).get(identity)
        if raw:
            return {"kind": "council_position", "id": identity,
                    "occupant": record_id(direct_bare_scalar(raw, "leader")),
                    "position_type": scalar(raw, "type")}
    return None



def posts(index, owner, role):
    """Saved vacancies exist independently of whether any eligible leader is owned."""
    result = {"source": "owned_country_save", "authority": "saved_state_requires_current_native_validation"}
    fleets = []
    action = "assign_fleet_commander" if role == "military" else "assign_scientist"
    country = index.numeric_map("country").get(owner) or ""
    for fleet_id in owned_fleet_ids(country):
        post = destination(index, owner, LEADER_ACTIONS[action], {"fleet_id": fleet_id})
        if post:
            fleets.append({"fleet_id": fleet_id, "leader_id": post["occupant"],
                           "vacant": _empty(post["occupant"])})
    if role == "military":
        return {**result, "military_fleets": fleets}
    colonies = []
    for planet_id, raw in index.planets().items():
        if raw and integer_scalar(raw, "owner") == owner:
            post = destination(index, owner, LEADER_ACTIONS["assign_governor"], {"planet_id": planet_id})
            if post:
                colonies.append({"planet_id": planet_id, "leader_id": post["occupant"],
                                 "vacant": _empty(post["occupant"])})
    council = []
    for position_id in council_positions(index, owner):
        post = destination(index, owner, LEADER_ACTIONS["assign_council_leader"],
                           {"council_position_id": position_id})
        council.append({"council_position_id": position_id, "position_type": post["position_type"],
                        "leader_id": post["occupant"], "vacant": _empty(post["occupant"])})
    return {**result, "science_ships": fleets, "colonies": colonies, "council_positions": council}


def candidates(index, owner, action):
    description = LEADER_ACTIONS[action]
    country = index.numeric_map("country").get(owner) or ""
    owned = owned_leaders(index, owner)
    ruler = integer_scalar(country, "ruler")
    leaders = scoped_leaders(index, owner)
    for identity, raw in leaders.items():
        cls = scalar(raw, "class")
        if description.leader_class and cls != description.leader_class:
            continue
        if cls not in {"official", "scientist", "commander"}:
            continue
        hired = identity in owned
        target = {"leader_id": identity}
        proof = {"source": "country_owned_leaders_and_country_scoped_leader_records",
                 "class": cls, "owned": hired, "location": location(raw),
                 "council_location": location(raw, "council_location"),
                 "cost_status": "current_engine_affordability_required" if description.operation == "hire" else "no_hiring_cost",
                 "cost": None}
        if description.operation == "hire":
            if not hired and scalar(raw, "recruitment_date") == "0.01.01":
                yield target, proof
            continue
        if not hired or identity == ruler:
            continue
        if description.operation == "dismiss":
            if action == "dismiss_civilian_leader" and cls not in {"official", "scientist"}:
                continue
            yield target, proof
            continue
        if description.operation == "assign_ship":
            targets = ({"fleet_id": fid} for fid in owned_fleet_ids(country))
        elif description.operation == "assign_planet":
            targets = ({"planet_id": pid} for pid, p in index.planets().items()
                       if p and integer_scalar(p, "owner") == owner)
        else:
            targets = ({"council_position_id": p} for p in council_positions(index, owner))
        for post in targets:
            binding = destination(index, owner, description, post)
            if binding and binding["occupant"] != identity:
                yield {**target, **post}, {**proof, "destination": binding,
                                         "post_empty": _empty(binding["occupant"]),
                                         "replaces_leader_id": binding["occupant"]}


def measure(action, target, owner, index):
    description = LEADER_ACTIONS[action]
    owned = owned_leaders(index, owner)
    raw = index.optional_numeric_map("leaders").get(target["leader_id"])
    if raw and integer_scalar(raw, "country") != owner:
        return None
    alive = bool(raw and not marked_killed(raw))
    observed = {"owned": target["leader_id"] in owned, "alive": alive,
                "location": location(raw) if alive else None,
                "council_location": location(raw, "council_location") if alive else None,
                "recruitment_date": scalar(raw, "recruitment_date") if alive else None}
    if description.operation.startswith("assign"):
        post = destination(index, owner, description, target)
        if post is None:
            return None
        observed["destination"] = post
    return observed


def transition(action, target, before, after):
    operation = LEADER_ACTIONS[action].operation
    if operation == "hire":
        return True if not before["owned"] and after["owned"] and after["alive"] else None
    if operation == "dismiss":
        return True if before["owned"] and not after["owned"] else None
    old, new = before.get("destination"), after.get("destination")
    if not old or not new or old["id"] != new["id"] or old["kind"] != new["kind"]:
        return None
    observed = after["council_location"] if operation == "assign_council" else after["location"]
    if (before["owned"] and after["owned"] and after["alive"] and old["occupant"] != target["leader_id"]
            and new["occupant"] == target["leader_id"] and observed
            and observed["type"] == new["kind"] and observed["id"] == new["id"]):
        return True
    return None
