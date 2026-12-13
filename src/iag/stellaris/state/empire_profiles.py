"""Empire-owned leader, market, and ideology facts from the pinned save."""

from __future__ import annotations

from collections.abc import Mapping

from iag.stellaris.game_knowledge import NUMERIC_RE, parse_clausewitz
from iag.stellaris.state.fleet_profiles import current_ship_size_evidence, direct_bare_scalar
from iag.stellaris.state.saved_names import leader_name
from iag.stellaris.state.state_index import WorldStateIndex

INVALID_REFERENCE = str(0xFFFFFFFF)


def _reference(value: object) -> int | None:
    if isinstance(value, str) and value.isdecimal() and value != INVALID_REFERENCE:
        return int(value)
    return None


def saved_counter(block: str, key: str) -> int | None:
    value = direct_bare_scalar(block, key)
    return int(value) if value is not None and value.isdecimal() else None


def _location(value: object) -> dict | None:
    if not isinstance(value, list):
        return None
    location = dict(value)
    kind = location.get("type")
    if not isinstance(kind, str):
        return None
    assignment = location.get("assignment")
    return {"type": kind, "object_id": _reference(location.get("id")),
            "assignment": assignment if isinstance(assignment, str) else None}


def leader_roster(
    index: WorldStateIndex, owner: int, localization: Mapping[str, str]
) -> dict:
    """Join only the country's recorded owned leaders to the leader table."""
    country = index.numeric_map("country").get(owner) or ""
    refs = index.country_profile_fields(owner).get("owned_leaders")
    source = f"country/{owner}/owned_leaders + leaders/<id>"
    rows = []
    if not isinstance(refs, list):
        return {"quality": "unknown", "source": source, "ruler_id": None, "leaders": rows}
    leaders = index.optional_numeric_map("leaders")
    requested = dict.fromkeys(_reference(value) for key, value in refs if key == "__value__")
    for leader_id in requested:
        record = leaders.get(leader_id)
        if not record:
            continue
        entries = parse_clausewitz(record)
        data = dict(entries)
        if _reference(data.get("country")) != owner:
            continue
        rows.append({
            "leader_id": leader_id,
            **leader_name(record, leader_id, localization),
            "class": data.get("class"),
            "tier": data.get("tier"),
            "level": _reference(data.get("level")),
            "bonus_skill_level": _reference(data.get("bonus_skill_level")),
            "age": _reference(data.get("age")),
            "traits": [value for key, value in entries if key == "traits" and isinstance(value, str)],
            "location": _location(data.get("location")),
            "council_location": _location(data.get("council_location")),
        })
    ruler = _reference(direct_bare_scalar(country, "ruler"))
    return {"quality": "observed" if len(rows) == len(refs) else "partial",
            "source": source, "ruler_id": ruler if any(r["leader_id"] == ruler for r in rows) else None,
            "leaders": rows}


def _resource_map(value: object) -> dict[str, float] | None:
    if not isinstance(value, list):
        return None
    values = {}
    for key, raw in value:
        if key == "__value__" or key in values or not isinstance(raw, str) or not NUMERIC_RE.fullmatch(raw):
            return None
        values[key] = float(raw)
    return values


def market_profile(index: WorldStateIndex, owner: int) -> dict:
    """Own-country market evidence. Prices and trade availability are live facts."""
    market = dict(parse_clausewitz(index.optional_section("market")))
    fluctuations = market.get("internal_market_fluctuations")
    own_rows = []
    if isinstance(fluctuations, list):
        country = None
        for key, value in fluctuations:
            if key == "country":
                country = _reference(value)
            elif key == "resources" and country == owner:
                own_rows.append(_resource_map(value))
    country = index.country_profile_fields(owner)
    budget = country.get("budget")
    monthly = dict(budget).get("current_month") if isinstance(budget, list) else None
    balance = dict(monthly).get("balance") if isinstance(monthly, list) else None
    market_balance = dict(balance).get("monthly_trades") if isinstance(balance, list) else None
    return {
        "internal_fluctuations": own_rows[0] if len(own_rows) == 1 else None,
        "monthly_trade_budget_balance": _resource_map(market_balance),
        "trade_conversions": _resource_map(country.get("trade_conversions")),
        "sources": {
            "internal_fluctuations": f"market/internal_market_fluctuations/country={owner}/resources",
            "monthly_trade_budget_balance": f"country/{owner}/budget/current_month/balance/monthly_trades",
            "trade_conversions": f"country/{owner}/trade_conversions",
        },
    }


def ideology_eligibility(index: WorldStateIndex, owner: int) -> dict | None:
    """The country counter records eligible pops, even before any ideology is adopted."""
    block = index.numeric_map("country").get(owner) or ""
    count = saved_counter(block, "num_potential_followers")
    if count is None:
        return None
    return {
        "potential_followers_raw": count,
        "coverage": "eligibility_only",
        "source": f"country/{owner}/num_potential_followers",
    }


def _rows(value):
    return [dict(row) for key, row in value or [] if key == "__block__"]


def _ids(value):
    return [ref for key, raw in value or [] if key == "__value__" and (ref := _reference(raw)) is not None]


def _number(value):
    return float(value) if isinstance(value, str) and NUMERIC_RE.fullmatch(value) else None


def _entries(value):
    return dict(value) if isinstance(value, list) else {}


def _reach(row, owner, visible_systems):
    def own_reach(records):
        for record in _rows(records):
            emitter = _entries(record.get("emitter"))
            system = _reference(record.get("system"))
            amount = _number(record.get("reach"))
            if emitter.get("owner") == str(owner) and amount is not None:
                if system is None or system in visible_systems:
                    yield {"scope": emitter.get("scope"), "emitter_id": _reference(emitter.get("id")),
                           "system_id": system, "reach": amount}

    reach = {
        "own_emitters": list(own_reach(row["emitters"])) if "emitters" in row else None,
        "visible_systems_from_own_emitters": list(own_reach(row["systems_within_reach"])) if "systems_within_reach" in row else None,
        "visible_affected_system_ids": [key for key in _ids(row["affected_systems"]) if key in visible_systems]
        if "affected_systems" in row else None,
    }
    own_systems = reach["visible_systems_from_own_emitters"]
    reach["counts"] = {
        "own_emitters": len(reach["own_emitters"]) if reach["own_emitters"] is not None else None,
        "distinct_visible_systems_from_own_emitters": len({row["system_id"] for row in own_systems})
        if own_systems is not None else None,
        "all_visible_affected_systems": len(set(reach["visible_affected_system_ids"]))
        if reach["visible_affected_system_ids"] is not None else None,
    }
    return reach


def _local_ideologies(index: WorldStateIndex, owner: int, module: dict, instances: list,
                      visible_systems, owned_leaders) -> list[dict]:
    """Join only adopted, detected, or locally represented ideologies."""
    owner_key = str(owner)
    detected = {value for key, value in module.get("detected_ideologies", []) if key == "__value__"}
    adopted = _reference(module.get("adopted_ideology"))
    factions = index.optional_numeric_map("pop_factions")
    result = []
    for key, raw in instances:
        ideology_id = _reference(key)
        if ideology_id is None or not isinstance(raw, list):
            continue
        row = dict(raw)
        affected = dict(row.get("affected_empires", []))
        adopted_here = adopted == ideology_id
        if not (adopted_here or key in detected or owner_key in affected):
            continue
        faction_id = _reference(dict(affected.get(owner_key, [])).get("faction"))
        faction = dict(parse_clausewitz(factions.get(faction_id) or ""))
        local_faction = faction.get("country") == owner_key and faction.get("ideology") == key
        result.append({
            "ideology_id": ideology_id,
            "type": row.get("type"),
            "adopted_here": adopted_here,
            "founded_here": row.get("origin") == owner_key,
            "local_custodian": row.get("custodian") == owner_key,
            "faction_id": faction_id if local_faction else None,
            "last_month_followers_raw": _reference(faction.get("last_month_pops")) if local_faction else None,
            "reach": _reach(row, owner, visible_systems),
            "own_advocate_leader_ids": [leader_id for leader_id in _ids(row.get("advocates"))
                                        if leader_id in owned_leaders],
        })
    return result


def cultural_envoy_ships(index: WorldStateIndex, military: Mapping) -> dict | None:
    fleets = military.get("fleets")
    if fleets is None:
        return None
    source = "owned fleets/ships -> ship_design/growth_stages/ship_size"
    size = "cultural_envoy_ship"
    envoys = []
    for fleet in fleets:
        if size not in fleet["ship_size_evidence"]["sizes"]:
            continue
        ships = index.optional_numeric_map("ships")
        designs = index.optional_numeric_map("ship_design")
        for ship_id in fleet["ship_ids"]:
            if size in current_ship_size_evidence([ship_id], ships, designs)["sizes"]:
                envoys.append({"ship_id": ship_id, "fleet_id": fleet["fleet_id"], "ship_size": size})
    complete = all(fleet["ship_size_evidence"]["complete"] for fleet in fleets if fleet["ship_ids"])
    return {"quality": "observed" if complete else "partial", "ships": envoys, "source": source}


def _tenet_rows(index, ideology, module):
    tenet_table = index.optional_numeric_map("tenets")
    cooldowns = {_reference(row.get("tenet")): row.get("cooldown") for row in _rows(ideology.get("tenet_info"))}

    def tenet(tenet_id):
        row = dict(parse_clausewitz(tenet_table.get(tenet_id) or ""))
        return {"tenet_id": tenet_id, "type": row.get("type"), "tier": _reference(row.get("tier"))}

    selected = [dict(tenet(key), cooldown_date=cooldowns.get(key)) for key in _ids(module.get("active_tenets"))]
    pending = _rows(ideology.get("pending_tenets"))
    available = [tenet(key) for row in pending for key in _ids(row.get("tenets"))]
    return selected, (available if "pending_tenets" in ideology and
                      all(set(row) <= {"tenets", "tenets_rerolls_count"} for row in pending) else None), [
        count for row in pending if (count := _reference(row.get("tenets_rerolls_count"))) is not None
    ]


def owned_galactic_halls(index, owner):
    manager = index.optional_section("megastructures")
    halls = []
    for hall_id, raw in index.optional_numeric_map("megastructures").items():
        if not raw or direct_bare_scalar(raw, "owner") != str(owner):
            continue
        row = dict(parse_clausewitz(raw, preserve_anonymous=True))
        key = row.get("type")
        if not isinstance(key, str) or not key.startswith("galactic_halls_"):
            continue
        coords = _entries(row.get("coordinate"))
        modules = row.get("modules", [])
        halls.append({"megastructure_id": hall_id, "type": key, "planet_id": _reference(row.get("planet")),
                      "system_id": _reference(coords.get("origin")),
                      "construction_progress": _number(row.get("construction_progress")),
                      "modules": [{"ordinal": ordinal, "type": module.get("type"),
                                   "is_active": {"yes": True, "no": False}.get(module.get("is_active")),
                                   "construction_date": module.get("construction_date")}
                                  for ordinal, module in enumerate(_rows(modules))]
                      if isinstance(modules, list) else None})
    return halls if manager else None


def owned_arkship_halls(index, owner, *, include_without_hall=False):
    if not index.optional_section("starbase_mgr"):
        return None
    result = []
    for key, evidence in index.starbase_identities().items():
        if evidence["owner_country_id"] != owner:
            continue
        raw = index.starbases()[key]
        base = dict(parse_clausewitz(raw or ""))
        if not str(base.get("level", "")).startswith("starbase_level_military_arkship_"):
            continue
        slots = [{"slot_index": _reference(slot), "type": module} for slot, module in base.get("modules", [])
                 if _reference(slot) is not None and isinstance(module, str)]
        hall_slots = [slot["slot_index"] for slot in slots if slot["type"] == "arkship_galactic_hall"]
        if hall_slots or include_without_hall:
            result.append({"starbase_id": key, "station_ship_id": evidence["station_ship_id"],
                           "station_fleet_id": evidence["station_fleet_id"], "type": base.get("type"),
                           "module_slots": slots, "hall_slot_indices": hall_slots})
    return result


def _willpower_finances(country, stockpile):
    root = dict(country)
    budget = _entries(root.get("budget"))
    progression = root.get("crisis_progression") or []
    path = _entries(progression).get("path")
    months = {}
    for period in ("current_month", "last_month"):
        month = _entries(budget.get(period))
        months[period] = {
            ledger: {category: amount for category, entries in month.get(ledger, [])
                     if (amount := _number(_entries(entries).get("willpower"))) is not None} or None
            for ledger in ("income", "expenses", "balance")
        }
    return {"stockpile": stockpile.get("willpower"), "budget": months, "crisis_path": path,
            "objective_progress": [{"objective": row.get("objective"), "progress": _number(row.get("progress"))}
                                   for key, value in progression if key == "objective" and (row := _entries(value))]
            if path == "force_of_will_path" else None}


def apply_advocate_rules(willpower, rules):
    for leader in willpower["advocate_roster"]:
        class_rule = rules["classes"].get(leader["class"])
        ruler_rule = rules["ruler"] if leader["is_ruler"] else None
        leader["class_advocate_rule"] = class_rule
        leader["ruler_advocate_rule"] = ruler_rule
        if any(rule and rule["allows"] is False for rule in (class_rule, ruler_rule)):
            leader["eligible_for_new_assignment"] = False


def willpower_observation(index: WorldStateIndex, owner: int, stockpile: Mapping, *, visible_systems=(), roster=None) -> dict:
    """Read local adoption and the latest saved measurements, scoped to one country."""
    def block(entries, key):
        value = dict(entries).get(key) if isinstance(entries, list) else None
        return value if isinstance(value, list) else None

    country = parse_clausewitz(index.numeric_map("country")[owner] or "", preserve_anonymous=True)
    module = block(block(country, "modules"), "standard_ideology_module")
    module_values = dict(module or [])
    manager = index.optional_section("ideologies")
    instances = block(parse_clausewitz(manager, preserve_anonymous=True), "ideologies") if manager else None
    roster = leader_roster(index, owner, {}) if roster is None else roster
    leaders = {row["leader_id"]: row for row in roster["leaders"]}
    local = _local_ideologies(index, owner, module_values, instances, set(visible_systems), leaders) if instances is not None else None
    active = next((item for item in local or [] if item["adopted_here"]), None)
    no_adoption = instances == [] or (module is not None and _reference(module_values.get("adopted_ideology")) is None)
    strength = module_values.get("value")
    monthly_momenta = module_values.get("past_monthly_strength_momenta", [])
    momentum = monthly_momenta[-1][1] if monthly_momenta else None
    active_record = _entries(dict(instances or []).get(str(active["ideology_id"]))) if active else {}
    tenets, pending, rerolls = _tenet_rows(index, active_record if active and active["local_custodian"] else {}, module_values)
    own_advocates = {leader_id for row in local or [] for leader_id in row["own_advocate_leader_ids"]}
    finances = _willpower_finances(country, stockpile)
    civics = _entries(dict(country).get("government")).get("civics")
    return {
        "galaxy_enabled": {"yes": True, "no": False}.get(
            direct_bare_scalar(index.optional_section("galaxy"), "ideologies_enabled")
        ),
        "own_module_status": "observed" if module else "empty" if module == [] else "unknown",
        "active_ideology_status": "observed" if active else "none" if no_adoption else "unknown",
        "active_ideology": active,
        "local_ideologies": local,
        "ideological_strength_points": _number(strength) if active else None,
        "last_month_ideological_momentum": _number(momentum) if active else None,
        "actual_followers_raw": active["last_month_followers_raw"] if active else None,
        "active_tenets": tenets if active or no_adoption else None,
        "selectable_tenets": pending,
        "saved_tenet_reroll_counts": rerolls if pending is not None else None,
        "galactic_halls": owned_galactic_halls(index, owner),
        "arkship_halls": owned_arkship_halls(index, owner),
        "willpower_stockpile": finances["stockpile"],
        "willpower_finances": finances,
        "saved_civic_keys": [value for key, value in civics if key == "__value__"] if isinstance(civics, list) else None,
        "advocate_roster": [{"leader_id": key, "class": row["class"], "assignment": row["location"],
                             "listed_as_advocate": key in own_advocates, "is_ruler": key == roster["ruler_id"],
                             "eligible_for_new_assignment": None}
                            for key, row in leaders.items()],
        "sources": {
            "own_module": f"country/{owner}/modules/standard_ideology_module",
            "active_ideology": "ideologies/ideologies",
            "ideological_strength_points": f"country/{owner}/modules/standard_ideology_module/value",
            "last_month_ideological_momentum": f"country/{owner}/modules/standard_ideology_module/past_monthly_strength_momenta (last recorded month)",
            "actual_followers_raw": f"ideologies/ideologies/<id>/affected_empires/{owner}/faction -> pop_factions/<id>/last_month_pops",
            "active_tenets": f"country/{owner}/modules/standard_ideology_module/active_tenets -> tenets; ideologies/ideologies/<id>/tenet_info",
            "selectable_tenets": "ideologies/ideologies/<id>/pending_tenets (local custodian)",
            "reach": "ideologies/ideologies/<id>/{emitters,systems_within_reach,affected_systems}; scoped to own emitters and visible systems",
            "advocate_roster": "owned_leaders + leaders/<id>/location + ideologies/ideologies/<id>/advocates",
            "galactic_halls": "megastructures",
            "arkship_halls": "starbase_mgr/starbases -> owned station fleet and modules",
            "willpower_stockpile": "/domains/economy/country/stockpile/willpower",
            "willpower_finances": f"country/{owner}/budget + crisis_progression",
            "saved_civic_keys": f"country/{owner}/government/civics",
        },
    }
