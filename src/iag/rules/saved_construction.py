"""Building candidates from effective installed declarations and a frozen save."""

from collections import Counter
from dataclasses import dataclass

from .inline_facts import expand_definition


CONJUNCTIVE_SCOPES = {"owner", "owner?", "planet", "planet?", "AND", "custom_tooltip"}
BUILD_CONDITIONS = ("potential", "allow", "build_trigger")


def _members(root, key):
    return {child.value for block in root.all(key) for child in block.children or ()
            if child.key is None and child.value is not None}


def _integer(value):
    if type(value) is int:
        return value
    if isinstance(value, str) and value.isdecimal():
        return int(value)
    return None


def _live_unlock(node):
    if node.key == "check_variable":
        return bool(node.children)
    if node.operator != "=":
        return False
    if node.key == "is_fallen_empire":
        return node.value == "yes"
    return node.key in {"has_country_flag", "has_carrier_flag", "has_planet_flag"} and node.value is not None


def _script_unlocks(node):
    """Yield the saved technology alternatives for each necessary live unlock."""
    for child in node.children or ():
        if _live_unlock(child):
            yield frozenset()
        elif child.key in CONJUNCTIVE_SCOPES:
            yield from _script_unlocks(child)
        elif child.key == "OR" and child.children:
            tech = frozenset(branch.value for branch in child.children
                             if branch.key == "has_technology" and branch.operator == "=" and branch.value)
            dynamic = {branch for branch in child.children if _live_unlock(branch)}
            if dynamic and all(branch in dynamic or (
                branch.key == "has_technology" and branch.operator == "=" and branch.value in tech
            ) for branch in child.children):
                yield tech


def _origin_requirements(node, aliases):
    for child in node.children or ():
        if child.key in CONJUNCTIVE_SCOPES:
            yield from _origin_requirements(child, aliases)
        elif child.operator == "=":
            if child.key == "has_origin" and child.value:
                yield child.value, True
            elif child.key in aliases and child.value in {"yes", "no"}:
                yield aliases[child.key], child.value == "yes"


@dataclass(frozen=True)
class Building:
    key: str
    source: str
    category: str | None
    sets: frozenset[str]
    prerequisites: frozenset[str]
    planet_limit: int | None
    empire_limit: int | None
    unchecked_conditions: tuple[str, ...]
    script_unlocks: tuple[frozenset[str], ...]
    origins: tuple[tuple[str, bool], ...]


@dataclass(frozen=True)
class Zone:
    capacity: int
    source: str
    included: frozenset[str]
    included_sets: frozenset[str]
    excluded: frozenset[str]
    excluded_sets: frozenset[str]

    def accepts(self, building):
        return (
            ("all" in self.included or building.key in self.included or bool(self.included_sets & building.sets))
            and "all" not in self.excluded and building.key not in self.excluded
            and not (building.sets & self.excluded_sets)
        )


class SavedConstruction:
    """Static layout comparison; all remaining runtime predicates stay unverified."""

    def __init__(self, index):
        self.zones = {}
        for source, raw in index.effective_roots("zones"):
            node, origins = expand_definition(index, raw, source)

            def literal(field):
                value = field.value
                if value and value.startswith("@"):
                    file, _ = origins.get(id(field), (source, ()))
                    declarations = index.variable_declarations(file, value)
                    value = declarations[0][1].value if len(declarations) == 1 else None
                return _integer(value)

            additions = {literal(field) for modifier in node.all("planet_modifier")
                         for field in modifier.all("zone_building_slots_add")}
            limits = {literal(field) for field in node.all("max_buildings")}
            capacities = additions or limits
            if len(capacities) != 1 or None in capacities:
                continue
            self.zones[node.key] = Zone(
                capacities.pop(), f"{source.relative_path}:{raw.line}",
                *(frozenset(_members(node, name)) for name in (
                    "included_buildings", "included_building_sets",
                    "excluded_buildings", "excluded_building_sets",
                )),
            )

        definitions = index.effective_roots("buildings")
        origin_aliases = {
            node.key: child.value for _, node in index.effective_roots("scripted_triggers")
            if node.children and len(node.children) == 1
            for child in node.children if child.key == "has_origin" and child.operator == "=" and child.value
        }
        upgrade_targets = {key for _, node in definitions for key in _members(node, "upgrades")}
        buildings = []
        for source, node in definitions:
            if node.scalar("can_build") != "yes" or node.key in upgrade_targets:
                continue
            expanded, _ = expand_definition(index, node, source)
            conditions = tuple(block for name in BUILD_CONDITIONS for block in expanded.all(name))
            buildings.append(Building(
                node.key, f"{source.relative_path}:{node.line}", node.scalar("category"),
                frozenset(_members(node, "building_sets")),
                frozenset(_members(node, "prerequisites")),
                _integer(node.scalar("planet_limit")), _integer(node.scalar("empire_limit")),
                tuple(name for name in (*BUILD_CONDITIONS, "planet_limit", "empire_limit", "inline_script")
                      if any(child.children or child.value for child in node.all(name))
                      and (name not in {"planet_limit", "empire_limit"} or _integer(node.scalar(name)) is None)),
                tuple(unlock for block in conditions for unlock in _script_unlocks(block)),
                tuple(requirement for block in conditions for requirement in _origin_requirements(block, origin_aliases)),
            ))
        self.buildings = tuple(buildings)

    def candidates(self, economy, research, *, limit_per_zone=18, definition_keys=None, selected_colony=None, selected_zone=None):
        known = research.get("known_technologies")
        known = set(known) if isinstance(known, list) else None
        observed_techs = known or frozenset()
        origin = economy.get("country", {}).get("origin")
        planets = economy.get("planets", [])
        empire_totals = Counter()
        colony_totals = {}
        for planet in planets:
            built = [building["type"] for zone in planet.get("zones", []) for building in zone["buildings"]]
            pending = [item for item in planet.get("construction", {}).get("pending_items", [])
                       if item.get("kind") == "building"]
            totals = Counter(built + [item.get("building_id") for item in pending])
            empire_totals.update(totals)
            colony_totals[planet.get("colony_id")] = (totals, pending)
        result = []
        for planet in planets:
            planet_id, colony_id = planet.get("planet_id"), planet.get("colony_id")
            if type(colony_id) is not int or type(planet_id) is not int:
                continue
            if selected_colony is not None and colony_id != selected_colony:
                continue
            totals, pending = colony_totals[colony_id]
            for observed in planet.get("zones", []):
                zone_id, zone_key = observed["zone_id"], observed["type"]
                if selected_zone is not None and zone_id != selected_zone:
                    continue
                zone = self.zones.get(zone_key)
                if zone is None:
                    continue
                occupied = len(observed["buildings"])
                reserved = sum(_integer(item.get("zone_id")) in (None, zone_id) for item in pending)
                if occupied + reserved >= zone.capacity:
                    continue
                options = []
                for building in self.buildings:
                    if definition_keys is not None and building.key not in definition_keys:
                        continue
                    # Offer an unlock with a saved technology alternative only
                    # when that alternative is observed in the owner's save.
                    if (any(choices.isdisjoint(observed_techs) for choices in building.script_unlocks)
                            or any((origin == required) != positive for required, positive in building.origins)
                            or not zone.accepts(building)
                            or known is not None and not building.prerequisites <= known
                            or building.planet_limit is not None and totals[building.key] >= building.planet_limit
                            or building.empire_limit is not None and empire_totals[building.key] >= building.empire_limit):
                        continue
                    options.append({
                        "building_key": building.key, "source": building.source, "category": building.category,
                        "required_technologies": sorted(building.prerequisites),
                        "prerequisite_status": "satisfied_in_save" if known is not None or not building.prerequisites else "unknown",
                        "planet_limit": building.planet_limit, "empire_limit": building.empire_limit,
                        "planet_remaining": None if building.planet_limit is None else building.planet_limit - totals[building.key],
                        "empire_remaining": None if building.empire_limit is None else building.empire_limit - empire_totals[building.key],
                        "unchecked_conditions": list(building.unchecked_conditions),
                    })
                options.sort(key=lambda item: (item["prerequisite_status"] == "unknown", len(item["unchecked_conditions"]),
                                               len(item["required_technologies"]), item["building_key"]))
                if options:
                    result.append({
                        "colony_id": colony_id, "planet_id": planet_id, "zone_id": zone_id, "zone_key": zone_key,
                        "capacity": zone.capacity, "occupied": occupied, "queued_reservations": reserved,
                        "layout_source": zone.source, "candidate_count": len(options), "options": options[:limit_per_zone],
                    })
        return result
