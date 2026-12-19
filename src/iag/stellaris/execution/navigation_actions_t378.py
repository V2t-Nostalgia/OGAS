"""Save-backed navigation observations, ordinary Native bindings and receipts."""
from __future__ import annotations
from .native_candidates import relation_unknown_fallback
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.fleet_profiles import (
    owned_fleet_ids, named_sections, optional_section, coordinate_profile, known_system_ids, integer_values,
)
from iag.stellaris.state.department_action_facts import owned_department_fleet, marked_killed
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .navigation_actions_t378_targets import COMMANDS, command_for, target_data, target_models
from .navigation_actions_t378_profile import QUEUE_MODES, STANCES, MIA_DEFAULT
from .navigation_actions_t378_followup import mission_key, mission_declared_match

ORDER_TOKENS = {
    "move_fleet_to_coordinate": "move_to_system_point_order",
    "orbit_planet": "orbit_planet_order",
    "follow_fleet": "follow_order",
    "assist_detection": "assist_detection_order",
    "explore_bypass": "explore_bypass_order",
    "use_bypass": "use_bypass_order",
    "lock_bypass": "lock_bypass_order",
    "active_reconnaissance": "active_reconnaissance_order",
    "land_armies": "land_armies_order",
}


def fields(raw):
    return parse_clausewitz(raw or "", preserve_anonymous=True)


def one(rows, key, default=None):
    values = [v for k, v in rows if k == key]
    if len(values) > 1:
        raise ValueError("duplicate saved navigation field:"+key)
    return values[0] if values else default


def ref(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and int(value) < 0xFFFFFFFF else None


def orders(raw):
    """Order serials, never ordinals; current and all repeated queued sections."""
    rows = []
    for location, section in (("current", "current_order"), ("queued", "order")):
        for block in named_sections(raw, section):
            for token, value in fields(block):
                if not token.endswith("_order") or not isinstance(value, list):
                    continue
                rows.append({"location": location, "token": token,
                             "order_id": ref(one(value, "order_id")), "fields": value})
    return rows


def fleets(index, owner):
    country = index.numeric_map("country").get(owner, "")
    return [f for f in owned_fleet_ids(country) if owned_department_fleet(index, owner, f)]


def record(index, section, identity):
    values = index.planets() if section == "planets" else index.optional_numeric_map(section)
    raw = values.get(identity)
    return raw if raw and not marked_killed(raw) else None


def visible_targets(index, owner, *, planet_limit=None):
    """Use existing authorized saved map/sensor visibility, not global host data."""
    return index._memo(
        ("navigation_targets", owner, planet_limit),
        lambda: _visible_targets(index, owner, planet_limit),
    )


def _visible_targets(index, owner, planet_limit):
    country = index.numeric_map("country").get(owner, "")
    systems = index.optional_numeric_map("galactic_object")
    known = known_system_ids(country, owner=owner, systems=systems)
    planets, colonies, bypasses = set(), set(), set()
    for identity, raw in (() if planet_limit == 0 else index.planets().items()):
        if not raw or marked_killed(raw):
            continue
        row = fields(raw)
        if ref(one(one(row, "coordinate", []), "origin")) in known:
            planets.add(identity)
            colony = ref(one(row, "colony"))
            if colony is not None:
                colonies.add(colony)
            if planet_limit is not None and len(planets) > planet_limit:
                break
    for identity in known:
        row = fields(systems.get(identity))
        for key in ("bypasses", "natural_wormholes"):
            bypasses.update(ref(v) for k, v in one(row, key, []) if k == "__value__" and ref(v) is not None)
    destinations = {}
    for identity in bypasses:
        raw = record(index, "bypasses", identity)
        if raw:
            row = fields(raw)
            linked = {ref(one(row, "linked_to"))} - {None}
            linked.update(ref(v) for k, v in one(row, "connections", []) if k == "__value__" and ref(v) is not None)
            destinations[identity] = sorted(i for i in linked if record(index, "bypasses", i))
    return {"systems": known, "planets": planets, "colonies": colonies, "bypasses": bypasses,
            "bypass_destinations": destinations,
            "fleets": set(fleets(index, owner)) | set(integer_values(country, "sensor_range_fleets"))}


def automation(index, owner, group):
    country = fields(index.numeric_map("country").get(owner))
    entries = one(country, "default_fleet_automation", [])
    matches = [v for k, v in entries if k == "__block__" and isinstance(v, list)
               and ref(one(v, "fleet_automation_group")) == group]
    if len(matches) > 1:
        raise ValueError("duplicate saved fleet automation group")
    if not matches:
        # Omission is preserved as unknown; no guessed default settings.
        return None
    keys = one(matches[0], "fleet_automation_keys")
    return None if not isinstance(keys, list) else sorted(v for k, v in keys if k == "__value__")


def observe(index, owner, selected=None, limit=64, *, all_fleets=False):
    """Bounded saved facts; project named fields, never raw save ASTs."""
    ids = fleets(index, owner)
    if selected is not None:
        ids = [f for f in ids if f == selected]
    from iag.stellaris.state.expansion_order_facts import disabled_ships
    rows = []
    for identity in (ids if all_fleets else ids[:limit]):
        raw = index.optional_numeric_map("fleet")[identity]
        body = fields(raw)
        projected_orders = []
        for order in orders(raw):
            body_fields = order["fields"]
            point = one(body_fields, "coordinate", [])
            holder = one(body_fields, "deposit_holder", [])
            refs = {key: ident for key in (
                "fleet", "target_fleet", "bypass", "destination", "colony", "target_planet",
                "planet", "archaeological_site", "special_project", "starbase", "system")
                if (ident := ref(one(body_fields, key))) is not None}
            if one(holder, "type") == "0":
                refs["planet"] = ref(one(holder, "id"))
            if "planet" in refs:
                planet = index.planets().get(refs["planet"])
                if planet:
                    refs["system"] = ref(one(one(fields(planet), "coordinate", []), "origin"))
            projected_orders.append({
                **{key: order[key] for key in ("location", "token", "order_id")},
                "references": refs,
                "station_class": one(body_fields, "class"),
                "progress": one(body_fields, "progress"),
                "can_reach": one(body_fields, "can_reach"),
                "in_progress": one(body_fields, "in_progress"),
                "resources": dict(one(body_fields, "resources", [])),
                "orbit_planet_id": ref(one(one(body_fields, "orbitable", []), "planet")),
                "coordinate": {"x": one(point, "x"), "y": one(point, "y"),
                               "system_id": ref(one(point, "origin"))} if point else None,
                "attack_when_in_range": one(body_fields, "attack_when_in_range"),
            })
        properties = one(body, "properties", [])
        mission = one(body, "mission")
        ships = integer_values(raw, "ships")
        disabled = disabled_ships(index, ships)
        offline = bool(ships and (len(disabled) == len(ships)
                                  or ref(one(body, "cached_disabled_ships")) == len(ships)))
        missing = one(properties, "mia") == "yes"
        movement = optional_section(raw, "movement_manager") or raw
        rows.append({
            "fleet_id": identity, "coordinate": None if missing else coordinate_profile(movement, "coordinate"),
            "mia": missing,
            "ship_class": one(body, "ship_class"), "orders": projected_orders,
            "disabled_ships": disabled, "disabled": offline,
            "idle": not missing and not offline and not projected_orders and
                    one(one(body, "movement_manager", []), "state") in {"move_idle", "move_orbit", "move_formation"},
            "fleet_stance": one(body, "fleet_stance"),
            "space_fauna_growth_stance": one(body, "space_fauna_growth_stance"),
            "mission_key": mission_key(mission),
            "mission_status": "saved_selected_key" if mission_key(mission) is not None else "saved_key_unresolved",
            "is_cloaked": one(properties, "is_cloaked"),
            "force_evasive_pathfinding": one(properties, "force_evasive_pathfinding"),
            "mia_from": coordinate_profile(raw, "mia_from"), "return_date": one(body, "return_date"),
        })
    visible = visible_targets(index, owner, planet_limit=limit)
    bypass_ids = [i for i in sorted(visible["bypasses"]) if record(index, "bypasses", i)]
    planet_rows = [(i, raw) for i, raw in index.planets().items() if i in visible["planets"]]
    bypasses = [{"bypass_id": i, "type": one(fields(record(index, "bypasses", i)), "type"),
                "linked_destination_ids": list(visible["bypass_destinations"].get(i, []))}
               for i in bypass_ids[:limit]]
    planets = [{"planet_id": i, "colony_id": ref(one(fields(raw), "colony")),
                "coordinate": coordinate_profile(raw, "coordinate")}
               for i, raw in planet_rows[:limit]]
    defaults = one(index.country_entries(owner), "default_fleet_automation")
    groups = None if defaults is None else [
        {"automation_group": ref(one(value, "fleet_automation_group")),
         "keys": [v for k, v in one(value, "fleet_automation_keys", []) if k == "__value__"]}
        for key, value in defaults if key == "__block__" and isinstance(value, list)]
    return {"schema": "saved_navigation_observation.v1", "fleets": rows,
            "bypasses": bypasses, "planets": planets,
            "default_fleet_automation": groups,
            "truncated": (not all_fleets and len(ids) > limit) or len(bypass_ids) > limit or len(planet_rows) > limit,
            "source": "synchronized_save", "country_id": owner,
            "execution_authorized": False}


def _target_scope(index, owner, keys):
    planets = "planet_id" in keys or "colony_id" in keys
    return visible_targets(index, owner, planet_limit=None if planets else 0)


def measure(action, target, owner, index, *, visibility=None):
    if action == "set_fleet_automation":
        if not index.numeric_map("country").get(owner):
            return None
        return {"keys": automation(index, owner, target["automation_group"])}
    raw = owned_department_fleet(index, owner, target["fleet_id"])
    if raw is None:
        return None
    visible = visibility
    if visible is None and target.keys() - {"fleet_id", "stance", "enabled", "order_id"}:
        visible = _target_scope(index, owner, target.keys())
    for key, scope in (("target_fleet_id", "fleets"), ("planet_id", "planets"),
                       ("colony_id", "colonies"), ("bypass_id", "bypasses"), ("system_id", "systems")):
        if key in target and target[key] not in visible[scope]:
            return None
    if "destination_bypass_id" in target and target["destination_bypass_id"] not in visible["bypass_destinations"].get(target["bypass_id"], []):
        return None
    for key, section in (("target_fleet_id", "fleet"), ("planet_id", "planets"),
                         ("colony_id", "colony"), ("bypass_id", "bypasses"),
                         ("destination_bypass_id", "bypasses"), ("system_id", "galactic_object")):
        if key in target and record(index, section, target[key]) is None:
            return None
    row = fields(raw)
    return {"orders": orders(raw), "fleet_stance": one(row, "fleet_stance"),
            "space_fauna_growth_stance": one(row, "space_fauna_growth_stance"),
            "properties": one(row, "properties", []), "mission": one(row, "mission"),
            "coordinate": coordinate_profile(raw, "coordinate"),
            "mia_from": one(row, "mia_from"), "return_date": one(row, "return_date")}


def parameters(action):
    """Only coordinate numbers and key lists extend the existing transport."""
    out = []
    for name, item in target_models()[action].model_json_schema()["properties"].items():
        required = name != "order_id"
        if name in ("x", "y"):
            kw = dict(type="number")
        elif name == "keys":
            kw = dict(type="definition_keys", maximum_items=16, maximum_length=160)
        elif item.get("type") == "boolean":
            kw = dict(type="boolean")
        elif name in ("queue", "stance", "mode", "mission"):
            kw = dict(type="string", maximum_length=160)
        else:
            kw = dict(type="int32" if name in ("order_id", "automation_group") else "uint32",
                      minimum=0, maximum=0x7FFFFFFF if name in ("order_id", "automation_group") else 0xFFFFFFFE)
        out.append(NativeRuntimeParameter(name=name, required=required, description=name, **kw))
    return tuple(out)


def candidates(action, saved, **query):
    owner, index = saved.visible["country_id"], saved.snapshot.index
    exact = target_data(action, query["target"]) if query.get("target") is not None else None
    values = {**(query.get("where") or {}), **(query.get("caller_values") or {})}
    if set(values) - set(target_models()[action].model_fields):
        raise ValueError("unknown navigation filter")
    domain, scanned = [], 0
    if saved.same_version:
        visible = _target_scope(index, owner, target_models()[action].model_fields)
    if exact is not None:
        domain = [exact]
    elif saved.same_version:
        model = target_models()[action]
        properties = model.model_json_schema()["properties"]
        options = {}
        domains = {"fleet_id": fleets(index, owner),
                   "target_fleet_id": sorted(visible["fleets"]),
                   "planet_id": sorted(visible["planets"]), "colony_id": sorted(visible["colonies"]),
                   "bypass_id": sorted(visible["bypasses"]),
                   "destination_bypass_id": sorted({i for ids in visible["bypass_destinations"].values() for i in ids})}
        for key, field in model.model_fields.items():
            if key in values:
                options[key] = [values[key]]
            elif key in domains:
                options[key] = domains[key]
            elif properties[key].get("enum"):
                options[key] = properties[key]["enum"]
            elif properties[key].get("type") == "boolean":
                options[key] = [False, True]
            elif not field.is_required():
                options[key] = [field.default]
            else:
                options[key] = []  # caller chooses settings, mission and coordinates
        domains = [[(0, (value,)) for value in choices] for choices in options.values()]
        while scanned < 256:
            page = relation_unknown_fallback(
                domains, templated_exhausted=True, assess=lambda bindings: None,
                candidate_limit=64, search_limit=64, search_offset=scanned,
            )
            domain.extend(target_data(action, dict(zip(options, vals))) for _, vals in page["tuples"])
            scanned += page["examined"]
            if not page["search_truncated"]:
                break
    retained = []
    if saved.same_version:
        for target in domain:
            before = measure(action, target, owner, index, visibility=visible)
            if before is None:
                continue
            if action == "cancel_fleet_orders":
                if target["order_id"] is not None and target["order_id"] not in [r["order_id"] for r in before["orders"]]:
                    continue
                if not before["orders"]:
                    continue
            retained.append({"parameters": target, "evidence": {"before": before,
                "price_status": "unknown", "eligibility": "current save objects; Native IsValid decides"}})
    limit = query.get("limit", 8)
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": retained[:limit], "scan_rows": len(domain),
            "scan_truncated": scanned >= 256, "truncated": len(retained) > limit or scanned >= 256,
            "navigation_state": observe(index, owner, (exact or values).get("fleet_id")) if saved.same_version else None}


def bindings(action, target, owner, index, catalog=None):
    target = target_data(action, target)
    if measure(action, target, owner, index) is None:
        raise ValueError("navigation_saved_source_or_target_absent")
    name = command_for(action, target)

    def b(field, kind, value=0, typ="", text=None, refs=()):
        return NativeProbeBinding(field=field, storage_kind=kind, reference_type=typ,
                                  value=value, **({"text_value": text} if text is not None else {}),
                                  **({"reference_ids": tuple(refs)} if refs else {}))

    rows = []
    if action in ("cancel_fleet_orders", "set_fleet_automation"):
        rows.append(b("country", "ref", owner, "CCountry"))
    if action == "set_fleet_automation":
        return tuple(rows + [b("fleet_automation_group", "i32", target["automation_group"]),
                             b("fleet_automation_keys", "native_text_value", text=",".join(target["keys"]))])
    if name in ("fleet_cancel_orders", "mia_command"):
        rows.append(b("fleets", "reference_array", typ="CFleet", refs=[target["fleet_id"]]))
    else:
        rows.append(b("fleet", "ref", target["fleet_id"], "CFleet"))
    if name == "mia_command":
        rows.append(b("mia_type", "i32", MIA_DEFAULT))
    if name == "fleet_cancel_order":
        rows.append(b("order", "i32", target["order_id"]))
    if action in ("set_fleet_stance", "set_space_fauna_growth_stance"):
        rows.append(b("stance", "i32", STANCES[name][target["stance"]]))
    if action == "switch_fleet_mission":
        rows.append(b("mission", "string", text=target["mission"]))
    if action == "set_force_evasive_pathfinding":
        rows.append(b("value", "bool", int(target["enabled"])))
    if action == "deactivate_cloaking":
        # Optional forced enum is absent on the ordinary factory/player path.
        rows.extend([b("forced", "i32", 0), b("forced_has_value", "bool", 0)])
    for key, field, typ in (("target_fleet_id", "target_fleet", "CFleet"),
                            ("bypass_id", "bypass", "CBypass"),
                            ("destination_bypass_id", "destination", "CBypass"),
                            ("colony_id", "colony", "CColony")):
        if key in target:
            rows.append(b(field, "ref", target[key], typ))
    if action == "active_reconnaissance":
        rows.append(b("planet", "ref", target["planet_id"], "CPlanet"))
    if action == "orbit_planet":
        rows.append(b("orbitable", "native_text_value", text=str(target["planet_id"])))
    if action == "move_fleet_to_coordinate":
        # Decimal display coordinates reach Native unchanged. Native scales.
        rows.append(b("target", "native_text_value",
                      text=f'{target["system_id"]},{target["x"]!r},{target["y"]!r}'))
    if "queue" in target:
        mode = target["queue"]
        if name in QUEUE_MODES:
            rows.append(b("queue_mode" if action == "active_reconnaissance" else "queue", "i32",
                          QUEUE_MODES[name]["clear" if mode == "replace" else mode]))
        else:
            rows.extend([b("queue", "bool", int(mode != "replace")),
                         b("queue_to_front", "bool", int(mode == "first"))])
    if action == "follow_fleet":
        rows.extend([b("attack", "bool", int(target["attack"])), b("cancelled", "bool", 0)])
    return tuple(rows)


def basis(action, target, owner, saved, **proof):
    target = target_data(action, target)
    return {"action": action, "owner": owner, "target": target,
            "before_game_date": saved.visible["game_date"],
            "before": measure(action, target, owner, saved.snapshot.index)}


def order_match(action, target, row):
    if row["token"] != ORDER_TOKENS[action]:
        return False
    body = row["fields"]
    for key, saved in (("target_fleet_id", "fleet" if action == "follow_fleet" else "target_fleet"), ("bypass_id", "bypass"),
                       ("destination_bypass_id", "destination"), ("colony_id", "colony")):
        if key in target and ref(one(body, saved)) != target[key]:
            return False
    if action == "active_reconnaissance":
        return ref(one(body, "target_planet")) == target["planet_id"]
    if action == "orbit_planet":
        return ref(one(one(body, "orbitable", []), "planet")) == target["planet_id"]
    if action == "follow_fleet":
        return one(body, "attack_when_in_range", "no") == ("yes" if target["attack"] else "no")
    if action == "move_fleet_to_coordinate":
        from decimal import Decimal
        point = one(body, "coordinate", [])
        return (ref(one(point, "origin")) == target["system_id"]
                and all(one(point, k) is not None
                        and abs(Decimal(one(point, k))-Decimal(str(target[k]))) <= Decimal("0.000005")
                        for k in ("x", "y")))
    return True


def declared_match(action, target, before, after):
    if after is None or before is None:
        return None
    if action in ORDER_TOKENS:
        old = {r["order_id"] for r in before["orders"] if r["order_id"] is not None}
        return True if any(r["order_id"] is not None and r["order_id"] not in old
                           and order_match(action, target, r) for r in after["orders"]) else None
    if action == "cancel_fleet_orders":
        selected = {target["order_id"]} if target["order_id"] is not None else {
            r["order_id"] for r in before["orders"] if r["order_id"] is not None}
        return True if selected and not selected.intersection(r["order_id"] for r in after["orders"]) else None
    if action == "fleet_mia":
        origin = ref(one(after["mia_from"] or [], "origin"))
        return True if origin is not None and (after["mia_from"], after["return_date"]) != (
            before["mia_from"], before["return_date"]) else None
    if action in ("set_fleet_stance", "set_space_fauna_growth_stance"):
        key = "fleet_stance" if action == "set_fleet_stance" else "space_fauna_growth_stance"
        return True if after[key] == (None if target["stance"] == "default" else target["stance"]) else None
    if action in ("activate_cloaking", "deactivate_cloaking", "set_force_evasive_pathfinding"):
        key = "force_evasive_pathfinding" if action == "set_force_evasive_pathfinding" else "is_cloaked"
        desired = target["enabled"] if "enabled" in target else action == "activate_cloaking"
        return True if (one(after["properties"], key, "no") == "yes") == desired else None
    if action == "set_fleet_automation":
        return True if after["keys"] is not None and set(after["keys"]) == set(target["keys"]) else None
    if action == "switch_fleet_mission":
        return mission_declared_match(target, after)
    return None


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_data(action, target)
    proof = posted.get("department_effect_basis") or {}
    bound = (proof.get("action") == action and proof.get("owner") == owner
             and proof.get("target") == target and baseline_date_matches(proof, posted, owner)
             and proof.get("before") is not None)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    after, verdict = None, None
    if bound and all(dates) and dates[1] >= dates[0]:
        after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        verdict = declared_match(action, target, proof["before"], after)
    return _evidence(save, posted, target, {"after": after, "exact_target_binding": bound},
                     verdict, "navigation_declared_effect_observed" if verdict else "navigation_effect_unconfirmed")


def quote_data(validation, action=None):
    fixed = validation.native_cost
    return {"price": None if fixed is None else {k: v/100000 for k, v in fixed.items()},
            "price_native_fixed": fixed, "price_scale": 100000,
            "price_status": "unknown" if fixed is None else validation.native_cost_source,
            "time": None, "time_unit": "days", "time_status": "unknown"}
