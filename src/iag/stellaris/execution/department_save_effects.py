"""Save observations for pending 4.6 department actions."""
from decimal import Decimal

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import (
    active_colonization_order, country_actions, fleet_ships, marked_killed, market_counter, owned_colony_planet,
    owned_colony_construction_queue, owned_department_fleet, owned_queue_items, owned_ship_design_sources,
    planet_modifier_keys, saved_stockpile,
)
from iag.stellaris.state.extract_game_state import extract_game_state
from iag.stellaris.state.expansion_order_facts import measure_expansion, station_effect_facts
from iag.stellaris.state.fleet_profiles import COLONY_SHIP_CLASS, direct_bare_scalar, integer_scalar, optional_section, quoted_value
from iag.stellaris.state.state_index import WorldStateIndex
from .department_actions import WILLPOWER_ACTIONS
from .expansion_contracts import EXPANSION_ACTIONS
from .willpower_save_effects import measure_willpower_effect, willpower_transition
from .station_settlement import receipt_quote, settle_station_costs


SHIP_ACTIONS = {"build_ship": "ship", "build_colony_ship": "colony_ship"}
MARKET_ACTIONS = {"market_buy_resource": "bought", "market_sell_resource": "sold"}
STATION_ACTIONS = {"build_mining_station", "build_research_station"}


def _queue_ids(items, **fields):
    return None if items is None else [item["item_id"] for item in items
                                       if all(item.get(k) == v for k, v in fields.items())]


def _starbase(index, owner, starbase_id):
    raw = index.starbases().get(starbase_id)
    if raw and index.starbase_identities().get(starbase_id, {}).get("owner_country_id") == owner:
        return raw
    return None


def _building(index, owner, target, position):
    colony_id = target["colony_id"]
    if not owned_colony_planet(index, owner, colony_id):
        return None
    state = extract_game_state(index.text, owner=owner, state_index=index)
    colony = next((p for p in state["planets"] if p["colony_id"] == colony_id), None)
    if colony is None:
        return None
    for zone in colony.get("zones", []):
        if "zone_id" in target and zone["zone_id"] != target["zone_id"]:
            continue
        for building in zone.get("buildings", []):
            location = [zone["zone_id"], building["position"]]
            if location == position or (position is None and building["object_id"] == target["building_object_id"]):
                return {"position": location, "type": building["type"], "object_id": building["object_id"]}
    return None


def measure_department_effect(action, target, owner, index, basis):
    raw = index.numeric_map("country").get(owner)
    if not raw:
        return None
    if action in EXPANSION_ACTIONS:
        if action in STATION_ACTIONS:
            return station_effect_facts(target, owner, index, EXPANSION_ACTIONS[action])
        measured = measure_expansion(action, target, owner, index, EXPANSION_ACTIONS[action])
        if action == "survey_system" and measured is not None:
            return {**measured, "country_id": owner, "target": dict(target)}
        return measured
    from .leader_actions import LEADER_ACTIONS
    if action in LEADER_ACTIONS:
        from iag.stellaris.state.leader_actions import measure
        return measure(action, target, owner, index)
    if action in WILLPOWER_ACTIONS:
        return measure_willpower_effect(action, target, owner, index, raw)
    if action == "select_event_option":
        from .event_save_effects import measure_event_choice

        return measure_event_choice(target, owner, index, raw, basis)
    if action == "enable_edict":
        edicts = country_actions(raw)["edicts"]
        return {"active": target["definition_key"] in edicts, "started": edicts.get(target["definition_key"])}
    if action == "activate_tradition":
        government = country_actions(raw)
        tree = basis.get("tradition_tree")
        return {"adopted": target["definition_key"] in government["traditions"], "tree": tree,
                "tree_open": tree in government["tradition_categories"] if tree else None}
    if action == "set_empire_policy":
        return country_actions(raw)["policies"].get(target["policy_group_key"])
    if action == "enact_planet_decision":
        colony = owned_colony_planet(index, owner, target["colony_id"])
        marker = basis.get("decision_modifier")
        alternatives = basis.get("decision_modifiers")
        if not colony or not (marker or alternatives):
            return None
        active = set(planet_modifier_keys(colony[1]))
        if alternatives:
            matched = sorted(active.intersection(alternatives))
            return {"planet_id": colony[0], "modifiers": matched, "active": bool(matched)}
        return {"planet_id": colony[0], "modifier": marker, "active": marker in active}
    if action in MARKET_ACTIONS:
        ordinal = basis.get("resource_counter_ordinal")
        if type(ordinal) is not int:
            return None
        direction = MARKET_ACTIONS[action]
        amount = market_counter(index, owner, direction, ordinal)
        if amount is None:
            return None
        observed = {"amount": amount}
        if currency := basis.get("market_currency"):
            resource = target["resource_key"]
            stock = saved_stockpile(raw)
            if basis.get("market_resource_key") != resource or stock is None:
                return None
            opposite = market_counter(index, owner, "sold" if direction == "bought" else "bought", ordinal)
            observed.update(resource_stock=str(stock.get(resource, 0)), currency=currency,
                            currency_stock=str(stock.get(currency, 0)), opposite_counter=opposite)
        return observed
    if action in SHIP_ACTIONS:
        base = _starbase(index, owner, target["shipyard_starbase_id"])
        if not base:
            return None
        queue_id = integer_scalar(base, "shipyard_build_queue")
        if "queue" in target and queue_id != target["queue"]:
            return None
        if "source_ship" in target and "before" not in basis:
            sources = owned_ship_design_sources(index, owner)
            if target["source_ship"] not in sources.get(target["design_id"], ()):
                return None
        matches = {"kind": SHIP_ACTIONS[action], "design_id": target["design_id"],
                   "destination_starbase_object": target["shipyard_starbase_id"],
                   **({"species_id": target["species_id"]} if action == "build_colony_ship" else {})}
        queued = _queue_ids(owned_queue_items(index, owner, queue_id), **matches)
        return {"queue_id": queue_id, "items": queued} if queued is not None else None
    if action == "colonize_with_existing_ship":
        raw_planet = index.planets().get(target["target_planet_id"])
        if not raw_planet:
            return None
        data = dict(parse_clausewitz(raw_planet))
        fleet_id = target["colony_ship_fleet_id"]
        fleet_record = index.optional_numeric_map("fleet").get(fleet_id)
        colony_ship_ids = (fleet_ships(index, owner, fleet_id)
                           if owned_department_fleet(index, owner, fleet_id)
                           and direct_bare_scalar(fleet_record, "ship_class") == COLONY_SHIP_CLASS else [])
        return {"country": integer_scalar(raw_planet, "owner"), "colony_id": integer_scalar(raw_planet, "colony"),
                "colonize_date": data.get("colonize_date"),
                "owned_fleet_ships": colony_ship_ids,
                "colony_order_target_planet_id": active_colonization_order(fleet_record) if colony_ship_ids else None}
    if action == "upgrade_starbase":
        base = _starbase(index, owner, target["starbase_id"])
        if not base:
            return None
        queue_id = integer_scalar(base, "build_queue")
        if "queue" in target and queue_id != target["queue"]:
            return None
        queued = _queue_ids(owned_queue_items(index, owner, queue_id), kind="starbase_upgrade",
                            starbase_object=target["starbase_id"], target_level=target["target_level"])
        if "queue" in target and queued is None:
            return None
        return {"level": quoted_value(base, "level"), "queue_id": queue_id, "items": queued}
    if action == "upgrade_building":
        colony = owned_colony_planet(index, owner, target["colony_id"])
        if not colony:
            return None
        queue_id = integer_scalar(colony[1], "build_queue")
        if "queue" in target and owned_colony_construction_queue(index, owner, target["colony_id"]) != target["queue"]:
            return None
        items = owned_queue_items(index, owner, queue_id)
        if items is not None and "zone_id" in target:
            items = [item for item in items if item.get("zone_id") in (target["zone_id"], None, 0xFFFFFFFF)]
        queued = _queue_ids(items, kind="upgrade_building", colony_id=target["colony_id"],
                            source_building_object_id=target["building_object_id"], building_id=target["target_building_id"])
        previous = basis.get("before") or {}
        position = (previous.get("building") or {}).get("position")
        return {"building": _building(index, owner, target, position), "queue_id": queue_id, "items": queued}
    source = fleet_ships(index, owner, target["fleet_id"])
    if action == "merge_fleets":
        if "other_fleet_id" in target:
            ships = index.optional_numeric_map("ships")
            fleets = {}
            for ident in (target["fleet_id"], target["other_fleet_id"]):
                members = fleet_ships(index, owner, ident)
                raw = index.optional_numeric_map("fleet").get(ident) or ""
                order = optional_section(optional_section(raw, "current_order"), "merge_fleet_order")
                fleets[str(ident)] = {
                    "ships": members,
                    "linked_ships": [ship for ship in members or []
                                     if (record := ships.get(ship)) and not marked_killed(record)
                                     and integer_scalar(record, "fleet") == ident],
                    "merge_order_target_id": integer_scalar(order, "target"),
                }
            populated = [int(ident) for ident, row in fleets.items() if row["ships"]]
            return {"fleets": fleets,
                    "surviving_fleet_id": populated[0] if len(populated) == 1 else None,
                    "consumed_fleet_ids": [int(ident) for ident, row in fleets.items() if row["ships"] == []]}
        # Existing receipts promised a directed merge. Keep that original
        # declaration when reading them; never confirm a reversed old request.
        destination_id = target["target_fleet_id"]
        source_raw = index.optional_numeric_map("fleet").get(target["fleet_id"]) or ""
        destination = fleet_ships(index, owner, destination_id)
        order = optional_section(optional_section(source_raw, "current_order"), "merge_fleet_order")
        ships = index.optional_numeric_map("ships")
        return {"source": source, "destination": destination, "merge_order_target_id": integer_scalar(order, "target"),
                "destination_linked_ships": [ship for ship in destination or [] if (raw_ship := ships.get(ship))
                                             and not marked_killed(raw_ship)
                                             and integer_scalar(raw_ship, "fleet") == destination_id]}
    previous = basis.get("before") or {}
    ship_table = index.optional_numeric_map("ships")
    survivors = [ship for ship in previous.get("source") or []
                 if (record := ship_table.get(ship)) and not marked_killed(record)] if ship_table else None
    return {"source": source, "survivors": survivors}


def capture_department_effect_basis(action, target, owner, index, **proof):
    before = measure_department_effect(action, target, owner, index, proof)
    if action == "survey_system" and before is not None:
        before["survey_required_targets"] = proof.get("survey_required_targets")
    return {**proof, "before": before}


def _new_queue_items(before, after, quantity=1):
    if before.get("queue_id") != after.get("queue_id") or before.get("items") is None or after.get("items") is None:
        return False
    return len(set(after["items"]) - set(before["items"])) >= quantity


def _merge_reversed(before, after):
    source, destination = before.get("source"), before.get("destination")
    if not source or not destination or after.get("destination") != []:
        return False
    wanted = set(source) | set(destination)
    return len(wanted) == len(source) + len(destination) and set(after.get("source") or []) == wanted


def department_transition(action, target, owner, before, after, basis, post_date):
    """Return positive attributable evidence, negative persistent evidence, or unknown."""
    from .leader_actions import LEADER_ACTIONS
    if action in LEADER_ACTIONS:
        from iag.stellaris.state.leader_actions import transition
        return transition(action, target, before, after)
    if action in WILLPOWER_ACTIONS:
        return willpower_transition(action, target, before, after, post_date)
    if action == "select_event_option":
        from .event_save_effects import event_choice_transition

        return event_choice_transition(target, before, after, basis)
    if action == "enable_edict" and not before["active"]:
        started = game_date_parts(after["started"])
        return (True if started and started >= post_date else None) if after["active"] else None
    if action == "set_empire_policy":
        choice = target["policy_option_key"]
        return (after["selected"] == choice) if before["selected"] != choice else None
    if action == "activate_tradition" and not before["adopted"]:
        if not after["adopted"]:
            return False
        if not basis.get("tradition_tree"):
            return True
        return True if not before["tree_open"] and after["tree_open"] else None
    if action == "enact_planet_decision" and not before["active"] and after["planet_id"] == before["planet_id"]:
        return True if after["active"] else None  # Instant/timed effects can disappear between saves.
    if action in MARKET_ACTIONS:
        units = basis.get("units_per_lot")
        if type(units) is not int or units <= 0 or after["amount"] - before["amount"] != units * target["lots"]:
            return None
        if basis.get("market_currency") and basis.get("same_game_day"):
            sign = 1 if action == "market_buy_resource" else -1
            stock_delta = Decimal(after["resource_stock"]) - Decimal(before["resource_stock"])
            trade_delta = Decimal(after["currency_stock"]) - Decimal(before["currency_stock"])
            if stock_delta != sign * units * target["lots"] or sign * trade_delta >= 0:
                return None
        return True
    if action in SHIP_ACTIONS:
        return True if _new_queue_items(before, after, target.get("quantity", 1)) else None
    if action == "colonize_with_existing_ship" and before["colony_id"] is None and before["owned_fleet_ships"]:
        planet = target["target_planet_id"]
        old_order, new_order = before.get("colony_order_target_planet_id"), after.get("colony_order_target_planet_id")
        if new_order == planet and old_order != planet and before["owned_fleet_ships"] == after["owned_fleet_ships"]:
            return True
        started = game_date_parts(after["colonize_date"])
        order_seen = basis.get("colonization_order_observed") or {}
        linked = old_order == planet or (
            order_seen.get("colony_order_target_planet_id") == planet
            and order_seen.get("owned_fleet_ships") == before["owned_fleet_ships"]
        )
        if (linked and after["country"] == owner and after["colony_id"] is not None
                and after["owned_fleet_ships"] == [] and started and started >= post_date):
            return True
    if action == "upgrade_starbase" and before["level"] != target["target_level"]:
        return True if after["level"] == target["target_level"] or _new_queue_items(before, after) else None
    if action == "upgrade_building" and before["building"] and before["building"]["type"] != target["target_building_id"]:
        finished = after["building"] and after["building"]["type"] == target["target_building_id"]
        return True if finished or _new_queue_items(before, after) else None
    if action == "merge_fleets" and "other_fleet_id" in target:
        participants = tuple(str(target[key]) for key in ("fleet_id", "other_fleet_id"))
        old = [before["fleets"][ident]["ships"] for ident in participants]
        if not all(old) or set(old[0]) & set(old[1]):
            return None
        want = set(old[0]) | set(old[1])
        survivor = after.get("surviving_fleet_id")
        if survivor in (target["fleet_id"], target["other_fleet_id"]):
            survivor_row = after["fleets"][str(survivor)]
            removed_id = next(int(ident) for ident in participants if int(ident) != survivor)
            removed = after["fleets"][str(removed_id)]
            if (removed["ships"] == []
                    and want == set(survivor_row["ships"]) == set(survivor_row["linked_ships"])
                    and removed["merge_order_target_id"] in (None, survivor)):
                return True
        return False if after == before else None
    if action == "merge_fleets" and before["source"] and before["destination"]:
        if _merge_reversed(before, after):
            return False
        want = set(before["source"]) | set(before["destination"])
        if (len(want) == len(before["source"]) + len(before["destination"])
                and after["source"] == [] and after["destination"] is not None
                and want == set(after["destination"]) == set(after.get("destination_linked_ships", []))
                and after.get("merge_order_target_id") in (None, target["target_fleet_id"])):
            return True
        return False if after == before else None
    if action == "disband_fleet" and before["source"]:
        if after["source"] == [] and after["survivors"] == []:
            return True
        return False if after["source"] == before["source"] else None
    return None


def _order_date(evidence):
    field = "date" if evidence.get("source") == "live_read" else "save_date"
    return game_date_parts(evidence.get(field))


def _survey_stage(before, after, expected, prior, post_date, save_date):
    # Only the authorized BEFORE provider defines the complete required set.
    scope = before.get("survey_required_targets")
    if (not scope or not scope.get("snapshot_id") or not scope.get("game_version")
            or scope.get("eligibility_provider") != "SavedExpansionCandidates.targets"
            or scope.get("country_id") != before.get("country_id")
            or scope.get("country_id") != after.get("country_id")
            or scope.get("target") != expected or before.get("target") != expected
            or after.get("target") != expected or save_date < post_date):
        return None, []
    required = set(scope["planet_ids"])
    completed_before = {row["planet_id"] for row in before["completed"]}
    if not required or required & completed_before:
        return None, []
    if (prior.get("verified") is True and prior.get("effect_stage") == "order_recorded"
            and prior.get("expected") == expected and (observed := prior.get("observed"))
            and observed.get("before") == before):
        ordered = observed.get("ordered", [])
        old_after = observed.get("after") or {}
        linked = (old_after.get("country_id") == scope["country_id"]
                  and old_after.get("target") == expected and ordered
                  and all(row in old_after.get("orders", ())
                                and row not in before["orders"] and row["planet_id"] in required
                          for row in ordered))
        order_date = _order_date(prior)
        completed = {row["planet_id"] for row in after["completed"]}
        if linked and order_date and post_date <= order_date < save_date and required <= completed:
            return "survey_completed", ordered
        return None, []
    new = [row for row in after["orders"] if row not in before["orders"] and row["planet_id"] in required]
    return ("order_recorded", new) if new else (None, [])


def _expansion_stage(action, before, after, expected, prior, post_date, save_date):
    if action == "survey_system":
        return _survey_stage(before, after, expected, prior, post_date, save_date)
    completed_before = {row["planet_id"] for row in before["completed"]}
    if save_date < post_date:
        return None, []
    if (prior.get("verified") is True and prior.get("effect_stage") == "order_recorded"
            and prior.get("expected") == expected and (observed := prior.get("observed"))
            and observed.get("before") == before):
        order_date = _order_date(prior)
        targets = {row["planet_id"] for row in observed.get("ordered", ())} - completed_before
        completed = {row["planet_id"] for row in after["completed"]} - completed_before
        if order_date and post_date <= order_date < save_date and targets and targets <= completed:
            stage = {"survey_system": "survey_completed", "build_outpost": "outpost_built"}.get(action, "stations_built")
            return stage, observed["ordered"]
        return None, []
    new = [row for row in after["orders"] if row not in before["orders"]
           and row["planet_id"] not in completed_before]
    return ("order_recorded", new) if new else (None, [])


def _station_scope_error(action, target, owner, basis, post_date):
    scope = basis.get("station_scope") or {}
    if not scope:
        return "station_effect_scope_missing"
    if (scope.get("schema") != "station_effect_scope.v1"
            or scope.get("actor_country_id") != owner
            or any(scope.get(key) != value for key, value in target.items())
            or scope.get("station_class") != EXPANSION_ACTIONS[action].station_class
            or not scope.get("rule_load_fingerprint") or not scope.get("system_ownership")
            or not scope.get("snapshot_sha256") or scope["snapshot_sha256"] != basis.get("save_sha256")
            or game_date_parts(scope.get("game_date")) != (
                game_date_parts(basis["station_observed_on"]) if "station_observed_on" in basis else post_date)
            or not post_date or not game_date_parts(scope.get("game_date"))
            or game_date_parts(scope["game_date"]) > post_date):
        return "station_effect_scope_identity_mismatch"
    points = scope.get("eligible_planets") or []
    if (not points or any(type(p.get("planet_id")) is not int for p in points)
            or len({p["planet_id"] for p in points}) != len(points)
            or any(p.get("deposit_holder") != {"type": 0, "id": p["planet_id"]}
                   or not p.get("deposits") or not p.get("rule_sources")
                   or not any(d.get("station_class") == scope["station_class"] for d in p["deposits"])
                   or any(type(d.get("deposit_id")) is not int or not d.get("rule_key")
                          or d.get("deposit_holder") != p["deposit_holder"] for d in p["deposits"])
                   for p in points)):
        return "station_effect_scope_points_missing"
    return None


def _station_points_match(scope, facts):
    # More than one country may have a station here. Follow the specific base
    # that licensed this order, including its generation-bearing station ship.
    owner = scope["actor_country_id"]
    if owner not in facts.get("system_owner_country_ids", ()):
        return False
    if "actor_starbases" in facts or facts["system_owner_country_ids"] != [owner]:
        bases = [r for r in scope.get("system_ownership", ())
                 if r.get("owner_country_id") == owner and r.get("system_id") == scope["system_id"]
                 and r.get("ownership_status") == "resolved"]
        if not bases or not any([r["starbase_index"], r["station_ship_id"]] in facts.get("actor_starbases", ())
                                for r in bases):
            return False
    for point in scope["eligible_planets"]:
        wanted = [{key: deposit[key] for key in ("deposit_id", "rule_key", "deposit_holder")}
                  for deposit in point["deposits"]]
        if facts.get("planet_deposits", {}).get(str(point["planet_id"])) != wanted:
            return False
    return True


def _station_stage(before, after, expected, prior, post_date, save_date, scope):
    """A complete frozen order set, then new hulls after that same order witness."""
    wanted = {point["planet_id"] for point in scope["eligible_planets"]}
    # Earlier receipts froze the base in station_scope, without duplicating it in before.
    baseline = before
    if "actor_starbases" not in before and len(before.get("system_owner_country_ids") or ()) > 1:
        baseline = {**before, "actor_starbases": [[r.get("starbase_index"), r.get("station_ship_id")]
                  for r in scope["system_ownership"] if r.get("owner_country_id") == scope["actor_country_id"]]}
    if (any(before.get(key) is None for key in ("orders", "completed", "existing_owned_ship_ids", "existing_owned_fleet_ids"))
            or save_date < post_date or not _station_points_match(scope, baseline)
            or not _station_points_match(scope, after)
            or wanted & {row["planet_id"] for row in before["completed"]}):
        return None, [], "station_effect_before_or_point_evidence_incomplete"
    new = [row for row in after["orders"] if row not in before["orders"]]

    def complete_orders(rows):
        return (len(rows) == len(wanted) and {r["planet_id"] for r in rows} == wanted
                and len({r["order_id"] for r in rows}) == len(rows))

    observed = prior.get("observed") or {}
    if prior.get("effect_stage") == "order_recorded" and (
            prior.get("expected") != expected or observed.get("before") != before
            or observed.get("station_scope") != scope):
        return None, [], "station_effect_order_chain_incomplete"
    if (prior.get("verified") is True and prior.get("effect_stage") == "order_recorded"
            and prior.get("expected") == expected and observed.get("before") == before
            and observed.get("station_scope") == scope):
        ordered = observed.get("ordered", [])
        order_after = observed.get("after") or {}
        order_date = _order_date(prior)
        order_new = [r for r in order_after.get("orders", []) if r not in before["orders"]]
        if (not complete_orders(ordered) or order_new != ordered or not order_date
                or order_after.get("existing_owned_ship_ids") is None
                or not _station_points_match(scope, order_after)
                or not post_date <= order_date < save_date):
            return None, [], "station_effect_order_chain_incomplete"
        existing_ships = set(before["existing_owned_ship_ids"]) | set(order_after.get("existing_owned_ship_ids", []))
        existing_fleets = set(before["existing_owned_fleet_ids"])
        completed = [r for r in after["completed"] if r["planet_id"] in wanted]
        if (len(completed) == len(wanted) and {r["planet_id"] for r in completed} == wanted
                and len({r["object_id"] for r in completed}) == len(wanted)
                and all(r.get("ship_ids") and set(r["ship_ids"]).isdisjoint(existing_ships)
                        and r["object_id"] not in existing_fleets
                        and r.get("owner_country_id") == scope["actor_country_id"]
                        and r.get("controller_country_id") in (None, scope["actor_country_id"])
                        and r.get("ship_class") == scope["station_class"]
                        and r.get("orbit_planet_id") == r["planet_id"] for r in completed)
                and len([ship for r in completed for ship in r["ship_ids"]])
                    == len({ship for r in completed for ship in r["ship_ids"]})):
            return "stations_built", ordered, "department_effect_observed"
        return None, [], "station_effect_new_hulls_incomplete"
    if complete_orders(new):
        return "order_recorded", new, "department_effect_observed"
    return None, [], "station_effect_order_set_incomplete"


def read_department_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence

    basis = dict(posted.get("department_effect_basis") or {})
    before = basis.get("before")
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    after = measure_department_effect(action, target, owner, index, basis) if before is not None else None
    expected = dict(target)
    observed = {"before": before, "after": after}
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if (action == "survey_system" and before and post_date and save_date and save_date > post_date
            and before.get("target") == expected and before.get("country_id") == owner
            and after is None and "gamestate" in save):
        from iag.stellaris.state.fleet_profiles import owned_fleet_ids
        country = index.numeric_map("country").get(owner)
        if country and target["fleet_id"] not in owned_fleet_ids(country) and not index.numeric_map("fleet").get(target["fleet_id"]):
            return _evidence(save, posted, expected, observed, False, "survey_fleet_lost")
    if before is None or after is None or not post_date or not save_date:
        return _evidence(save, posted, expected, observed, None, "department_effect_evidence_incomplete")
    basis["same_game_day"] = post_date == save_date
    prior = posted.get("previous_save_effect") or {}
    if action in STATION_ACTIONS:
        reason = _station_scope_error(action, target, owner, basis, post_date)
        scope = basis.get("station_scope")
        stage, ordered = None, []
        if reason is None:
            stage, ordered, reason = _station_stage(before, after, expected, prior, post_date, save_date, scope)
        evidence = _evidence(save, posted, expected,
                             {**observed, "station_scope": scope, "ordered": ordered},
                             True if stage else None, reason)
        if stage:
            evidence["effect_stage"] = stage
        if stage == "order_recorded":
            evidence["cost_settlement"] = {
                **settle_station_costs(scope, ordered, before, after,
                    receipt_quote(posted, basis, scope),
                    same_game_day=game_date_parts(scope["game_date"]) == post_date == save_date),
                "basis_save_sha256": basis.get("save_sha256"),
                "save_sha256": save["sha256"], "save_date": save["date"],
            }
        elif stage == "stations_built" and prior.get("cost_settlement") is not None:
            # Carry the original cost window, never debit the total again on completion.
            evidence["cost_settlement"] = prior["cost_settlement"]
        else:
            evidence["cost_settlement"] = {"schema": "ogas.station_cost_settlement.v1",
                "status": "unknown", "reason": "station_order_payment_window_unavailable"}
        return evidence
    if action in EXPANSION_ACTIONS:
        stage, ordered = _expansion_stage(action, before, after, expected, prior, post_date, save_date)
        evidence = _evidence(save, posted, expected, {**observed, "ordered": ordered}, True if stage else None,
                             "department_effect_observed" if stage else "department_effect_remains_unconfirmed")
        if stage:
            evidence["effect_stage"] = stage
        return evidence
    if prior.get("effect_stage") == "order_recorded" and prior.get("expected") == expected:
        basis["colonization_order_observed"] = prior["observed"]["after"]
    verdict = department_transition(action, target, owner, before, after, basis, post_date)
    # Both fleets' ships are already together in the wrong recipient. Unlike
    # an unchanged same-day save this is a positive observation of the opposite effect.
    if action == "merge_fleets" and save_date >= post_date and _merge_reversed(before, after):
        return _evidence(save, posted, expected, observed, False, "fleet_merge_reversed")
    if verdict is False and save_date <= post_date:
        verdict = None
    reason = {True: "department_effect_observed", False: "later_save_refutes_department_effect",
              None: "department_effect_remains_unconfirmed"}[verdict]
    evidence = _evidence(save, posted, expected, observed, verdict, reason)
    if verdict is True and action == "merge_fleets" and "other_fleet_id" in target:
        evidence["surviving_fleet_id"] = after["surviving_fleet_id"]
        evidence["consumed_fleet_ids"] = after["consumed_fleet_ids"]
    if action == "select_event_option" and verdict is None:
        from .event_save_effects import event_choice_transition
        from .save_consumption import consumption_provenance, consumed
        if (consumption_provenance(save, posted) and
                event_choice_transition(target, before, after, basis, require_visible_effect=False) is True):
            return consumed(evidence, event=True)
    if verdict is True and action == "colonize_with_existing_ship":
        evidence["effect_stage"] = "colony_established" if after["colony_id"] is not None else "order_recorded"
    return evidence
