"""Join the pinned player view with explicitly scoped save and installed-rule facts."""
from __future__ import annotations

import csv
from functools import lru_cache
from collections import defaultdict
from pathlib import Path

from iag.stellaris.game_knowledge import parse_clausewitz, ship_section_rules
from iag.stellaris.state import leader_actions
from iag.stellaris.state.fleet_profiles import optional_section
from iag.stellaris.state.planet_profiles import parse_numeric_map


def fields(raw):
    return dict(parse_clausewitz(raw, preserve_anonymous=True)) if raw else {}


def select(data, names):
    return {k: data[k] for k in names.split() if k in data}


def members(block):
    return [v for k, v in block if k == "__value__"] if isinstance(block, list) else []


def refs(block):
    return [int(v) for v in members(block) if isinstance(v, str) and v.isdecimal()]


def nested(index, outer, inner):
    raw = optional_section(index.optional_section(outer), inner)
    return parse_numeric_map(raw.strip()) if raw and raw.strip() else {}


RULE_FIELDS = {
    "deposits": "category is_for_colonizable is_blocker resources planet_modifier triggered_planet_modifier "
                "blocker_swap_types blocker_time clear_blocker_cost time cost potential prerequisite prerequisites "
                "planet_jobs district modifier triggered_planet_modifier on_cleared drop_weight",
    "relics": "activation_duration cooldown activation_cost passive_modifier triggered_country_modifier "
              "modifier country_modifier active_effect triggered_effect effect",
    "astral_actions": "resources cooldown duration modifier effect",
    "artifact_actions": "resources cooldown duration modifier effect",
    "armies": "health morale damage morale_damage army_upkeep_mult resources time build_time "
              "defensive is_pop_spawned prerequisites has_species",
    "ship_sizes": "class fleet_slot_size base_buildtime max_hitpoints section_slots required_component_set "
                  "size_multiplier prerequisites",
    "ascension_perks": "modifier possible potential",
    "strategic_resources": "market_amount market_price tradeable tradable",
}


@lru_cache(maxsize=24)
def definitions(root, family):
    if not root:
        return {}
    rows = {}
    for path in sorted((root / 'common' / family).glob("*.txt")):
        if path.name.startswith(("00_example", "000_documentation")):
            continue
        data = parse_clausewitz(path.read_text(encoding="utf-8-sig", errors="replace"), preserve_anonymous=True)
        for key, node in data:
            if not isinstance(node, list) or key.startswith("@"):
                continue
            details = defaultdict(list)
            for field, value in node:
                if field in RULE_FIELDS[family].split():
                    details[field].append(value)
            rows[key] = {"source": path.relative_to(root).as_posix(), "fields": dict(details)}
    return rows


@lru_cache(maxsize=4)
def weapon_stats(root):
    result = {}
    for path in sorted((root / "common/component_templates").glob("*weapon*.csv")):
        with path.open(encoding="utf-8-sig", errors="replace", newline="") as f:
            for row in csv.DictReader((l for l in f if not l.lstrip().startswith("#")), delimiter=";"):
                key = (row.get("key") or "").strip()
                if key:
                    result[key] = {k: v for k, v in row.items() if k and v and k != "key"}
    return result


@lru_cache(maxsize=4)
def base_rules(root):
    """Resolve only literal, file-local vanilla values. No country modifiers."""
    base = {"archetypes": {}}
    if not root:
        return base
    for path in sorted((root / "common/species_archetypes").glob("*.txt")):
        variables = {}
        for key, node in parse_clausewitz(path.read_text(encoding="utf-8-sig")):
            if key.startswith("@") and isinstance(node, str):
                variables[key] = node
            if not isinstance(node, list):
                continue
            limits = {}
            for field, value in node:
                if field in ("species_trait_points", "species_max_traits") and isinstance(value, str):
                    number = variables.get(value, value)
                    if number.isdecimal():
                        limits[field] = int(number)
            if limits:
                base["archetypes"][key] = limits
    for path in sorted((root / "common/defines").glob("*.txt")):
        for _, node in parse_clausewitz(path.read_text(encoding="utf-8-sig")):
            if isinstance(node, list):
                for key, value in node:
                    if key in {"GOVERNMENT_COOLDOWN_YEARS", "GOVERNMENT_CIVIC_POINTS_BASE"} and str(value).isdecimal():
                        base[key.lower()] = int(value)
    for path in sorted((root / "common/static_modifiers").glob("*.txt")):
        for key, node in parse_clausewitz(path.read_text(encoding="utf-8-sig")):
            if key == "empire_base" and isinstance(node, list):
                amount = dict(node).get("country_edict_fund_add")
                if str(amount).isdecimal():
                    base["empire_base_edict_fund"] = int(amount)
    return base


@lru_cache(maxsize=4)
def component_rules(root):
    if not root:
        return {}
    variables, result = {}, {}
    for path in sorted((root / "common/scripted_variables").glob("*.txt")):
        for key, value in parse_clausewitz(path.read_text(encoding="utf-8-sig", errors="replace")):
            if key.startswith("@") and isinstance(value, str):
                variables[key] = value

    def expand(value, local):
        if isinstance(value, list):
            return [(k, expand(v, local)) for k, v in value]
        return local.get(value, value)

    for path in sorted((root / "common/component_templates").glob("*.txt")):
        if path.name.startswith("000_documentation"):
            continue
        local = variables.copy()
        for kind, node in parse_clausewitz(path.read_text(encoding="utf-8-sig", errors="replace"),
                                           preserve_anonymous=True):
            if kind.startswith("@") and isinstance(node, str):
                local[kind] = node
                continue
            if not isinstance(node, list) or not kind.endswith("_template"):
                continue
            key = dict(node).get("key")
            if not isinstance(key, str):
                continue
            result[key] = [(k, expand(v, local)) for k, v in node
                           if k in ("modifier", "ship_modifier", "resources", "size", "power",
                                    "upgrades_to", "ship_size", "aura", "hostile_aura", "friendly_aura")]
    return result


def deposits(index, planet):
    table = index.optional_numeric_map("deposit")
    for identity in refs(planet.get("deposits")):
        saved = fields(table.get(identity))
        if saved.get("type") and saved.get("killed") != "yes":
            yield {"deposit_id": identity, **select(saved, "type swap_type")}


def systems(index, military, owner):
    from iag.stellaris.state.expansion_order_facts import surveyed_planet_ids
    surveyed = surveyed_planet_ids(index, owner)
    fleets = defaultdict(list)
    for fleet in military.get("fleets", []):
        fleets[fleet.get("movement", {}).get("current_system_id")].append(fleet["fleet_id"])
    navigation = military["player_action_observations"]["navigation"]
    bypasses = {x["bypass_id"]: x for x in navigation["bypasses"]}
    megas = defaultdict(list)
    for mid, raw in index.optional_numeric_map("megastructures").items():
        obj = fields(raw)
        sid = dict(obj.get("coordinate") or []).get("origin")
        if obj.get("owner") == str(owner) and obj.get("killed") != "yes" and str(sid).isdecimal():
            megas[int(sid)].append({"megastructure_id": mid, **select(obj, "type planet build_queue")})
    sites = defaultdict(list)
    for sid, raw in nested(index, "archaeological_sites", "sites").items():
        site = fields(raw)
        location = dict(site.get("location") or [])
        if location.get("type") == "2" and str(location.get("id")).isdigit():
            pid = int(location["id"])
            if pid in surveyed and site.get("killed") != "yes":
                sites[pid].append({"id": sid, **select(site, "type index clues difficulty days_left")})
    for system in military.get("systems", []):
        sid = system["system_id"]
        data = select(system, "system_id display_name star_class galactic_position hyperlane_neighbors survey_status owned_by_owner discovered_by_owner map_features")
        data["fleet_ids"] = fleets[sid]
        data["owned_megastructures"] = megas[sid]
        if "planet_ids" in system:
            data["bodies"] = []
            for pid in system["planet_ids"]:
                planet = fields(index.planets().get(pid))
                if pid not in surveyed and str(planet.get("owner")) != str(owner):
                    continue
                data["bodies"].append({"planet_id": pid, **select(planet, "planet_class planet_size"),
                                       "deposits": list(deposits(index, planet)), "sites": sites[pid]})
            obj = fields(index.numeric_map("galactic_object").get(sid))
            data["bypasses"] = [bypasses[i] for i in refs(obj.get("bypasses")) if i in bypasses]
        yield "system", sid, data


def records(query, snapshot, view, root):
    owner = view["country_id"]
    index = snapshot.index
    economy = view["domains"].get("economy", {})
    military = view["domains"].get("military", {})
    family = military.get("player_action_observations", {})
    gov = economy.get("governance_observations", {})
    country = fields(index.numeric_map("country")[owner])
    planets = {c["colony_id"]: c for c in economy.get("planets", [])}
    key = query.key
    kinds = query.kinds.split()
    if key in {"government", "leader_assignments"}:
        yield "council", owner, {"ethics": members(dict(country.get("ethos") or []).get("ethics")),
                                 **select(country, "ruler government_date next_election"),
                                 **select(dict(country.get("government") or []), "unlocked_civic_council_slots picked_council_types")}
        for role in ("economy", "military"):
            for group, items in leader_actions.posts(index, owner, role).items():
                if isinstance(items, list) and (key == "leader_assignments" or group == "council_positions"):
                    for item in items:
                        yield group, next(iter(item.values())), item
    if key == "situation_log":
        for identity, raw in nested(index, "situations", "situations").items():
            row = fields(raw)
            if row.get("country") == str(owner) and row.get("killed") != "yes":
                yield "situation", identity, select(row, "type stage progress last_month_progress approach stage_durations")
    if key == "traditions":
        yield "ascension", owner, {"perks": members(country.get("ascension_perks")),
                                   **select(country, "ascension_perk_slots last_picked_tradition")}
    if key == "civics":
        yield "reform", owner, {**select(country, "government_date last_government_reform civic_points"),
                                "base_rules": select(base_rules(root), "government_cooldown_years government_civic_points_base")}
    if key in {"species", "species_modification_info", "megastructure", "buildable_megastructures"}:
        from iag.stellaris.state.species_mega_observations_t378 import species_mega_observations
        from iag.stellaris.state.species_mega_observations_t378_catalog import installed_catalog
        source = economy.get("species_mega_observations") or species_mega_observations(
            index, owner, snapshot_id=view["snapshot_id"], game_date=view["game_date"],
            catalog=installed_catalog(root) if root else None)
    else:
        source = gov
    if key == "buildable_megastructures":
        for fleet in military.get("fleets", []):
            if fleet.get("ship_class") == "shipclass_constructor":
                yield "constructor", fleet["fleet_id"], select(fleet, "display_name movement civilian_availability")
    for item in source.get("records", []) if kinds else ():
        kind = item["kind"]
        if kind not in kinds and not (key == "species" and kind.startswith("right_")):
            continue
        if str(item["country_id"]) != str(owner) or source.get("snapshot_id") != view["snapshot_id"]:
            raise ValueError("domain_record_identity_changed")
        details = dict(item["details"])
        if kind == "species_archetype_definition":
            details["base_rules"] = base_rules(root)["archetypes"].get(item["identity"])
        if kind == "edict_state":
            details["base_rules"] = select(base_rules(root), "empire_base_edict_fund")
        if kind == "leader":
            details["location"] = leader_actions.location(index.numeric_map("leaders").get(int(item["identity"])) or "")
        if kind == "sector":
            sector = fields(index.optional_numeric_map("sectors").get(int(item["identity"])))
            details.update(select(sector, "type local_capital"))
            details["system_ids"] = refs(sector.get("systems"))
            details["colonies"] = [colony_summary(planets[x["colony_id"]]) for x in details["member_colonies"]
                                   if x["colony_id"] in planets]
        yield kind, item["identity"], {**details, "provenance": item["provenance"]}
    if key == "system":
        yield from systems(index, military, owner)
    if key in {"outliner", "sectors"}:
        if key == "outliner":
            for item in gov.get("records", []):
                if item["kind"] == "sector":
                    yield "sector", item["identity"], item["details"]
            for fleet in military.get("fleets", []):
                yield "fleet", fleet["fleet_id"], select(fleet, "display_name ship_class ship_count military_power operational_state civilian_role")
        for colony in planets.values():
            yield "colony", colony["colony_id"], colony_summary(colony)
    if key in {"outliner", "armies", "planet_armies"}:
        army = family["armies"]
        for item in army["armies"]:
            yield "army", item["army_id"], item
        if key == "planet_armies":
            for item in army["planet_army_settings"]:
                yield "deployment", item["colony_id"], item
    if key == "construction_queues":
        for colony in planets.values():
            yield "construction", colony["colony_id"], select(colony, "planet_id build_queue_id construction")
    if key == "fleet_orders":
        for fleet in family["navigation"]["fleets"]:
            yield "fleet_order", fleet["fleet_id"], fleet
        yield "automation", owner, {"defaults": family["navigation"]["default_fleet_automation"]}
    if key == "planetary_features":
        rules = definitions(root, "deposits")
        for cid, colony in planets.items():
            pid = colony["planet_id"]
            planet = fields(index.planets().get(pid))
            for row in deposits(index, planet):
                yield "feature", row["deposit_id"], {"planet_id": pid, "colony_id": cid, **row,
                                                     "definition": rules.get(row["type"])}
    if key == "market":
        yield "market", owner, {**economy["market"], **select(country, "market_fee market_access")}
        market = parse_clausewitz(index.optional_section("market"), preserve_anonymous=True)
        for order in monthly_orders(market, owner):
            yield "monthly_trade", order.get("id"), order
    if key == "discoveries":
        yield "discoveries", owner, {"relics": members(country.get("relics")),
                                     **select(country, "active_relic last_activated_relic astral_actions_usage_states_array artifact_actions")}
    if key == "ship_designs":
        sections = ship_section_rules(root) if root else {}
        for design in family["ship_designs"]["designs"]:
            layout = {}
            for stage in design["growth_stages"]:
                for entry in stage["sections"]:
                    template = entry["template"]
                    rule = sections.get(template)
                    if rule:
                        layout[template] = select(rule, "component_slots small_utility_slots medium_utility_slots "
                                                      "large_utility_slots aux_utility_slots")
            yield "ship_design", design["design_id"], {**design, "slot_layouts": layout}
    if key == "component_details":
        stats = weapon_stats(root) if root else {}
        for item in family["ship_designs"]["components"]:
            yield "component", item["component_id"], {
                **select(item, "component_set kind size component_type power tags prerequisites technology_prerequisites_met upgrade_path source"),
                "stat_basis": "installed_base_rules", "weapon_stats": stats.get(item["component_id"]),
                "component_rules": component_rules(root).get(item["component_id"])}
    if key == "ship_design_catalog" and root:
        groups = defaultdict(list)
        for item in family["ship_designs"]["components"]:
            groups[item["component_set"] or item["component_id"]].append(select(item, "component_id kind size"))
        for identity, variants in groups.items():
            yield "component_set", identity, {"variants": variants}
        for identity, row in ship_section_rules(root).items():
            yield "section", identity, row
    for section in {"market": ["strategic_resources"], "discoveries": ["relics", "artifact_actions", "astral_actions"],
                    "planet_armies": ["armies"], "ship_design_catalog": ["ship_sizes"],
                    "traditions": ["ascension_perks"]}.get(key, []):
        for identity, row in definitions(root, section).items():
            if section != "strategic_resources" or "market_amount" in row["fields"]:
                yield section + "_definition", identity, row


def monthly_orders(entries, owner):
    for key, block in entries:
        if not isinstance(block, list):
            continue
        item = dict(block)
        trade = item.get("trade_data")
        if isinstance(trade, list) and dict(trade).get("country") == str(owner) and "amount" in item:
            yield {**select(item, "id amount price"), **select(dict(trade), "trade_type resource")}
        else:
            yield from monthly_orders(block, owner)


def colony_summary(row):
    return {**select(row, "planet_id colony_id name_key planet_class planet_size"),
            **select(row["metrics"], "designation stability crime num_pops_raw amenities free_housing_raw resource_profit")}
