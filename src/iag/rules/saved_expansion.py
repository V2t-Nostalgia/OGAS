"""Economy candidates from authorized fleet and system projections."""
from collections import Counter
from functools import cached_property
from math import isfinite

from iag.stellaris.execution.expansion_contracts import EXPANSION_ACTIONS
from iag.stellaris.state.expansion_order_facts import (
    active_station_order_targets, expansion_fleet_ready, staffed_science_fleet, station_occupancy, surveyed_by, surveyed_planet_ids, system_bodies,
)
from iag.stellaris.state.fleet_profiles import (
    CONSTRUCTION_SHIP_CLASS, SCIENCE_SHIP_CLASS, _route_tree, direct_bare_scalar, hyperlane_neighbors,
    integer_scalar, integer_values, known_system_ids, quoted_value,
)


def orbital_deposit_production(index):
    """Unconditional numeric base yields from effective 4.6 deposit rules."""
    result = {}
    for source, node in index.effective_roots("deposits"):
        station = node.scalar("station")
        category = {"shipclass_mining_station": "orbital_mining_deposits",
                    "shipclass_research_station": "orbital_research_deposits"}.get(station)
        if not category:
            continue
        amounts = Counter()
        for resources in node.all("resources"):
            if resources.scalar("category") != category:
                continue
            for produces in resources.all("produces"):
                if produces.all("trigger") or produces.all("potential") or produces.all("limit"):
                    continue
                for row in produces.children or ():
                    try:
                        amount = float(row.value)
                    except (TypeError, ValueError):
                        continue
                    if row.key and isfinite(amount) and amount > 0:
                        amounts[row.key] += amount
        if amounts:
            result[node.key] = (station, dict(amounts), f"{source.relative_path}:{node.line}")
    return result


def resource_prerequisites(index):
    """Technology alternatives for orbital resources, from the active playset."""
    requirements = {}
    for _, resource in index.effective_roots("strategic_resources"):
        block = resource.one("prerequisites")
        if not block:
            continue
        groups = []
        for item in block.children or ():
            options = (item,) if item.key is None else item.children if item.key == "OR" else ()
            if options and all(opt.key is None and opt.value for opt in options):
                groups.append(frozenset(opt.value for opt in options))
        if groups:
            requirements[resource.key] = groups
    return requirements


class SavedExpansionCandidates:
    def __init__(self, index, owner, domains, deposits):
        self.index = index
        self.owner = owner
        self.deposits = deposits
        fleet_domain = domains.get("military", {})
        self.fleets = fleet_domain.get("fleets", ())
        # Geometry is public. A list of bodies to survey needs actual frontier intelligence.
        galactic = index.optional_numeric_map("galactic_object")
        self.restricted = set(integer_values(index.numeric_map("country")[owner], "restricted_systems"))
        self.known = known_system_ids(index.numeric_map("country")[owner], owner=owner, systems=galactic)
        self.systems = {r["system_id"]: r for r in fleet_domain.get("systems", ())}
        for system_id, raw in galactic.items():
            if system_id in self.systems or raw is None:
                continue
            self.systems[system_id] = {
                "system_id": system_id,
                "owned_by_owner": None,
                "discovered_by_owner": owner in integer_values(raw, "discovery"),
                "ownership_status": "unknown",
                "hyperlane_neighbors": hyperlane_neighbors(raw),
            }
        self.graph = {system_id: sorted(n for n in hyperlane_neighbors(galactic.get(system_id) or "")
                                        if n in self.systems)
                      for system_id in self.systems}

    @cached_property
    def idle(self):
        kinds = {SCIENCE_SHIP_CLASS, CONSTRUCTION_SHIP_CLASS}
        return [r for r in self.fleets if r.get("ship_class") in kinds
                and expansion_fleet_ready(self.index, self.owner, r)]

    @cached_property
    def unstaffed(self):
        return [r["fleet_id"] for r in self.idle if r["ship_class"] == SCIENCE_SHIP_CLASS
                and not staffed_science_fleet(self.index, self.owner, r)]

    @cached_property
    def occupied(self):
        return station_occupancy(self.index)

    @cached_property
    def reserved_stations(self):
        return active_station_order_targets(self.index, self.owner)

    @cached_property
    def surveyed(self):
        return surveyed_planet_ids(self.index, self.owner)

    def has_surveyed(self, planet_id, planet):
        return planet_id in self.surveyed or surveyed_by(planet, self.owner)

    def saved_unclaimed(self, system):
        raw = self.index.numeric_map("galactic_object").get(system["system_id"]) or ""
        return (system.get("ownership_status") == "unknown" and system.get("owned_by_owner") is None
                and integer_values(raw, "starbases") == [0xFFFFFFFF])

    def permits_outpost(self, body):
        owner = direct_bare_scalar(body, "owner")
        if owner in {None, "4294967295"}:
            return True
        from iag.stellaris.state.domain_facts import fields
        country = self.index.numeric_map("country").get(int(owner)) if owner.isdecimal() else None
        return bool(country and fields(country).get("type") == "primitive")

    def targets(self, action, station, system):
        system_id = system["system_id"]
        if system_id in self.restricted:
            return None
        planets = self.index.planets()
        bodies = system_bodies(self.index, system_id)
        if not bodies or any(not planets.get(planet) for planet in bodies):
            return None
        if action == "survey_system":
            if system_id not in self.known and not (system.get("discovered_by_owner") or system.get("owned_by_owner")):
                return None
            if system.get("discovered_by_owner") and not system.get("owned_by_owner"):
                raw = self.index.numeric_map("galactic_object")[system_id]
                if any(ref != 0xFFFFFFFF for ref in integer_values(raw, "starbases")):
                    return None
            required = sorted(planet for planet in bodies
                              if not self.has_surveyed(planet, planets.get(planet) or ""))
            return {"survey_progress": "incomplete", "required_planet_ids": required} if required else None
        if action == "build_outpost":
            adjacent = sorted(key for key in system.get("hyperlane_neighbors", ())
                              if self.systems.get(key, {}).get("owned_by_owner") is True)
            if (adjacent and self.saved_unclaimed(system)
                    and all(self.has_surveyed(planet, planets[planet])
                            and self.permits_outpost(planets[planet])
                            for planet in bodies)):
                return {"adjacent_owned_system_ids": adjacent,
                        "cost": {"influence": None, "alloys": None}}
            return None
        if system.get("owned_by_owner") is not True:
            return None
        deposits = self.index.optional_numeric_map("deposit")
        eligible = []
        for planet_id in system.get("planet_ids", ()):
            planet = planets.get(planet_id) or ""
            if quoted_value(planet, "anomaly") or integer_values(planet, "megastructures"):
                continue
            orbital = integer_scalar(planet, "shipclass_orbital_station")
            if (not self.has_surveyed(planet_id, planet) or planet_id in self.occupied or planet_id in self.reserved_stations
                    or orbital not in {None, 0xFFFFFFFF}):
                continue
            yields, sources = Counter(), set()
            for deposit_id in integer_values(planet, "deposits"):
                key = quoted_value(deposits.get(deposit_id) or "", "type")
                entry = self.deposits().get(key)
                if entry and entry[0] == station:
                    yields.update(entry[1])
                    sources.add(entry[2])
            if yields:
                eligible.append({"planet_id": planet_id, "base_yield": dict(yields),
                                 "rule_sources": sorted(sources)})
        if not eligible:
            return None
        eligible.sort(key=lambda row: (-sum(row["base_yield"].values()), row["planet_id"]))
        return {"eligible_planets": eligible, "base_yield_total": sum(
            sum(row["base_yield"].values()) for row in eligible), "yield_scope": "unmodified_rule_base",
            "target_deposit_count": len(eligible),
            "total_cost": None, "total_cost_status": "unknown",
            "total_cost_basis": "native_current_station_cost_unavailable"}

    def missing_target(self, action, target):
        return self.exclusion(action, target) or "target_outside_current_route_or_candidate_list"

    def exclusion(self, action, target):
        """Local exclusion for a whole-system order. Only Native can accept it."""
        fleet, system = target["fleet_id"], target["system_id"]
        station = EXPANSION_ACTIONS[action].station_class
        kind = SCIENCE_SHIP_CLASS if station is None else CONSTRUCTION_SHIP_CLASS
        if not any(f["fleet_id"] == fleet and f["ship_class"] == kind for f in self.idle):
            return "fleet_not_ready_for_order"
        if fleet in self.unstaffed:
            return "science_ship_needs_scientist"
        if system in self.restricted:
            return "system_restricted_by_owner"
        row = self.systems.get(system)
        if not row:
            return "system_outside_observation"
        if action == "survey_system":
            if system not in self.known and not (row.get("discovered_by_owner") or row.get("owned_by_owner")):
                return "survey_target_outside_current_intelligence"
            if row.get("discovered_by_owner") and not row.get("owned_by_owner"):
                raw = self.index.numeric_map("galactic_object")[system]
                if any(ref != 0xFFFFFFFF for ref in integer_values(raw, "starbases")):
                    return "survey_target_has_foreign_starbase"
        elif action == "build_outpost":
            if row.get("owned_by_owner"):
                return "system_already_owned"
            if row.get("ownership_status") == "other":
                return "system_owned_by_other_empire"
            if not self.saved_unclaimed(row):
                return "system_ownership_unconfirmed"
            if not any(self.systems.get(n, {}).get("owned_by_owner") for n in self.graph[system]):
                return "outpost_requires_adjacent_owned_system"
        elif row.get("owned_by_owner") is not True:
            return "station_requires_owned_system"
        bodies = system_bodies(self.index, system)
        if not bodies or any(not self.index.planets().get(b) for b in bodies):
            return "system_body_observation_incomplete"
        if not self.targets(action, station, row):
            if action == "survey_system":
                return "survey_already_complete"
            if action == "build_outpost":
                return ("outpost_requires_full_survey" if any(
                    not self.has_surveyed(b, self.index.planets()[b]) for b in bodies)
                    else "outpost_requires_unowned_bodies")
            return "no_free_surveyed_deposit_for_station"
        return None

    def candidates(self, action, *, target=None):
        station = EXPANSION_ACTIONS[action].station_class
        ship_class = SCIENCE_SHIP_CLASS if station is None else CONSTRUCTION_SHIP_CLASS
        # A science ship may cross unexplored space; a construction ship keeps to space that is
        # owned or unclaimed. The nearest targets come first and the list stays short.
        passable = (set(self.systems) if station is None else
                    {key for key, r in self.systems.items()
                     if r.get("owned_by_owner") is True or self.saved_unclaimed(r)})
        selected = passable if target is None else passable.intersection({target["system_id"]})
        systems = [(key, result) for key in selected
                   if (result := self.targets(action, station, self.systems[key]))]
        rows = []
        for fleet in self.idle:
            if target is not None and fleet["fleet_id"] != target["fleet_id"]:
                continue
            if fleet["ship_class"] != ship_class or fleet["fleet_id"] in self.unstaffed:
                continue
            origin = fleet["movement"]["current_system_id"]
            if origin not in passable:
                continue
            routes, _ = _route_tree(source_system=origin, graph=self.graph, allowed_systems=passable, terminal_systems=set())
            for system_id, fact in systems:
                if system_id in routes:
                    rows.append(({"fleet_id": fleet["fleet_id"], "system_id": system_id},
                                 {**fact, "hyperlane_jumps": routes[system_id], "cost_status": "unknown",
                                  "estimated_days": None, "route_scope": "known_hyperlanes_requires_native_validation"}))
        rows.sort(key=lambda row: (-row[1].get("base_yield_total", 0), row[1]["hyperlane_jumps"],
                                   row[0]["system_id"], row[0]["fleet_id"]))
        return rows[:64] if station is None else rows


def expansion_idle_transitions(previous, current):
    """Compare ordered authorized snapshots from one campaign and timeline."""
    result = {"science_fleet_idle": [], "construction_fleet_idle": []}
    if previous is None or previous.owner != current.owner:
        return result
    prior_ids = {row["fleet_id"]: row["ship_class"] for row in previous.fleets}
    previously_ready = {row["fleet_id"] for row in previous.idle} - set(previous.unstaffed)
    for fleet in current.idle:
        identity, kind = fleet["fleet_id"], fleet["ship_class"]
        if identity in previously_ready or identity in current.unstaffed or prior_ids.get(identity) != kind:
            continue
        key = "science_fleet_idle" if kind == SCIENCE_SHIP_CLASS else "construction_fleet_idle"
        result[key].append(identity)
    return {key: sorted(ids) for key, ids in result.items()}
