"""Scoped, save-backed targets for an automatic department review."""
from contextvars import ContextVar
from dataclasses import dataclass, field
import json
import threading
import time
import uuid

from .native_composition import DESKTOP_APPLICATIONS


PLANNING = ContextVar("automatic_planning", default=None)
REJECTION_REVIEW_DAYS = 1440


def target_key(action, target):
    return json.dumps([action, target], sort_keys=True, separators=(",", ":"))


def fleet_origin(observation, fleet_id):
    fleets = observation["domains"].get("military", {}).get("fleets", ())
    return next((row["movement"]["current_system_id"] for row in fleets if row["fleet_id"] == fleet_id), None)


def with_saved_fleet_routes(observation, routes):
    """Give the path query the same authorized topology used by saved offers."""
    domains = observation["domains"]
    if not routes or "military" not in domains:
        return observation
    source = domains["military"]
    systems = {row["system_id"]: dict(row) for row in source["systems"]}
    for route in routes:
        origin = route["system_id"]
        neighbors = route["hyperlane_neighbors"]
        system = systems.setdefault(origin, {"system_id": origin})
        system["hyperlane_neighbors"] = sorted(set(system.get("hyperlane_neighbors", ())) | set(neighbors))
        for neighbor in neighbors:
            systems.setdefault(neighbor, {"system_id": neighbor})
    military = {**source, "systems": list(systems.values())}
    return {**observation, "domains": {**domains, "military": military}}


def observable_slots(observation):
    domains = observation["domains"]
    research = domains.get("research", {})
    economy = domains.get("economy", {})
    military = domains.get("military", {})
    return {
        "start_research": {area: slot.get("slot_status") for area, slot in research.get("fields", {}).items()},
        "build_building": {planet["colony_id"]: planet["construction"]["queue_depth"]
                           for planet in economy.get("planets", ())
                           if planet.get("colony_id") is not None
                           and planet.get("construction", {}).get("queue_depth") is not None},
        "move_fleet": {fleet["fleet_id"]: (fleet["movement"]["state"] == "move_idle"
                                        and not fleet["has_current_order"],
                                        fleet["movement"].get("current_system_id"))
                       for fleet in military.get("fleets", ()) if fleet["ship_class"] == "shipclass_military"},
    }


def transitions(old, new):
    research = {area for area, status in new["start_research"].items()
                if status == "empty" and old["start_research"].get(area) == "selected"}
    colonies = {colony for colony, depth in new["build_building"].items()
                if depth == 0 and old["build_building"].get(colony, 0) > 0}
    fleets = {fleet for fleet, (idle, origin) in new["move_fleet"].items()
              if idle and origin is not None and fleet in old["move_fleet"]
              and old["move_fleet"][fleet] != (True, origin)}
    return {"start_research": research, "build_building": colonies, "move_fleet": fleets}


def affordable_construction(saved, rules, visible, country, colonies):
    from copy import deepcopy
    from iag.stellaris.execution.construction_cost import annotate_construction_cost, cost_context

    if saved is None or not saved.same_version:
        return set()
    context = cost_context(saved.snapshot.index, country, visible, rules.load_plan)
    if context is None:
        return set()
    domains = visible["domains"]
    covered = set()
    resources = frozenset(context["stock"])
    for zone in rules.saved_construction.candidates(domains.get("economy", {}), domains.get("research", {})):
        colony = zone["colony_id"]
        if colony not in colonies or colony in covered:
            continue
        for option in zone["options"]:
            row = deepcopy(rules.construction_definition(option["building_key"], resources, {}))
            annotate_construction_cost({"instances": [row]}, context)
            if row["cost_assessment"]["saved_stock_comparison"] == "covered":
                covered.add(colony)
                break
    return covered


def rejection_facts(observation, action, target, rules):
    domains = observation["domains"]
    research = domains.get("research", {})
    if action == "start_research":
        slot = research.get("fields", {}).get(target["area"], {})
        return [slot.get("slot_status"), (slot.get("current") or {}).get("technology_id"), slot.get("legal_candidate_ids", [])]
    if action == "move_fleet":
        return next(([fleet["movement"], fleet["has_current_order"]]
                     for fleet in domains.get("military", {}).get("fleets", ())
                     if fleet["fleet_id"] == target["fleet_id"]), None)
    from iag.stellaris.execution.windows_department import COMMANDS
    if action in COMMANDS:
        return {domain: domains.get(domain, {}) for domain in ("economy", "research", "military")}
    economy = domains.get("economy", {})
    planet = next((row for row in economy.get("planets", ()) if row.get("colony_id") == target["colony_id"]), {})
    zone_id = target.get("zone_id")
    zones = [row for row in planet.get("zones", ()) if zone_id is None or row["zone_id"] == zone_id]
    stock = economy.get("country", {}).get("stockpile", {})
    definition = rules.construction_definition(target["building_id"], frozenset(stock), {}) if rules else {}
    # A change in reserves matters when it crosses a declared cost threshold.
    costs = [definition.get("construction_cost") or {}]
    costs.extend(branch["base_cost"] or {} for branch in definition.get("conditional_cost_vectors", ()))
    reserves = [{key: stock[key] >= price for key, price in cost.items() if type(stock.get(key)) in (int, float)}
                for cost in costs]
    building = next((row for row in rules.saved_construction.buildings if row.key == target["building_id"]), None) if rules else None
    known = research.get("known_technology_levels", {})
    prerequisites = {key: known.get(key, 0) for key in sorted(building.prerequisites)} if building else {}
    related_queue = [row["item_id"] for row in planet.get("construction", {}).get("pending_items", ())
                     if (zone_id is not None and row.get("zone_id") == zone_id)
                     or row.get("building_id") == target["building_id"]]
    layouts = {zone["zone_id"]: [row["type"] for row in zone.get("buildings", ())] for zone in zones}
    layout = layouts.get(zone_id, []) if zone_id is not None else [[key, layouts[key]] for key in sorted(layouts)]
    return [prerequisites, related_queue, layout, reserves]



@dataclass
class PlanningBatch:
    id: str
    key: str
    session_id: str
    country: int
    observation: dict
    rules: object
    deadline: float
    native_identity: tuple
    fleet_routes: tuple
    rejections: dict = field(default_factory=dict)
    trigger_actions: frozenset | None = None
    triggers: dict = field(default_factory=dict)
    refill_for: tuple[str, str | None] | None = None
    discarded_research: str | None = None
    review: dict | None = None
    stopped: threading.Event = field(default_factory=threading.Event)
    offers: dict = field(default_factory=dict)
    plans: dict = field(default_factory=dict)
    futures: list = field(default_factory=list)
    revalidation_feedback: list = field(default_factory=list)
    department_candidates: object | None = None
    supersedes: str | None = None

    def open(self):
        return not self.stopped.is_set() and time.monotonic() < self.deadline


def automatic_review_instruction(batch, role, *, saved_targets=None):
    if batch.refill_for is not None:
        area, predecessor = batch.refill_for
        if predecessor is not None:
            situation = (f"The {area} slot is working on {predecessor}, which is expected to finish soon. "
                         "Choose its successor for after it finishes. The slot is expected to be occupied "
                         "during your review. Prefer a suitable technology marked always available in the save.")
        else:
            situation = f"The live {area} slot has just become empty. Choose its next project."
        return (f"{situation} First call economy_governance__inspect_saved_targets with action_type "
                "start_research. Use prepare_plan_task for one independent immediate task with an exact saved "
                "offer, or state why none is suitable. The platform holds the choice until the live slot "
                "is empty and verifies that it is still offered by the game before submitting.")

    instruction = (
        "Use only the pinned saved targets. Select currently useful immediate tasks, or state why you are "
        "waiting. Publish each independent task with prepare_plan_task as soon as you choose it. When "
        "research is due, decide and publish it before investigating construction. For military, quoted "
        "routes come from the same authorized saved map used by the path query. An edge can be known while "
        "facts about its destination are unknown. Use the map and your priorities to judge whether repositioning "
        "an idle fleet to an adjacent system is useful; the game rechecks the chosen route."
    )
    research_slots = sorted(batch.triggers.get("start_research", ()))
    if role.value == "economy":
        instruction += (
            " For construction, choose only from the pinned construction offers. These cover saved layout "
            "and known prerequisites, while live quotes establish affordability and current conditions."
        )
    if role.value == "economy" and research_slots:
        instruction += (" Newly empty fields in this review: " + ", ".join(research_slots) +
                        ". First query economy_governance__inspect_saved_targets with action_type "
                        "start_research. Select a suitable exact offer or state the reason to wait.")
    if role.value == "economy" and saved_targets is not None:
        leads = saved_targets.shortage_queries()
        if leads:
            instruction += (" Saved candidates for current resource deficits. Compare their current cost and upkeep "
                            "with other uses of the funds. Inspect exact offers before preparing a task: "
                            + json.dumps(leads, separators=(",", ":")))
    return instruction


@dataclass
class SavedTargets:
    batch: PlanningBatch
    actions: frozenset
    department_candidates: object | None = None
    quote_query: object | None = None
    department: str | None = None

    def shortage_queries(self):
        """At most one exact query per family, drawn from this review's authorized save."""
        from iag.rules.economic_discovery import (
            PRODUCTION, district_investment_funded, established_districts, shortage_resources,
        )

        if self.department_candidates is None or self.batch.trigger_actions is not None:
            return []
        economy = self.batch.observation["domains"].get("economy", {})
        leads = {}
        for resource in shortage_resources(economy):
            edict, district = PRODUCTION[resource]
            for action, key in (("enable_edict", edict), ("build_district", district)):
                if action in leads or action not in self.actions:
                    continue
                if action == "build_district" and not district_investment_funded(economy):
                    continue
                options = ({"definition_key": key},) if action == "enable_edict" else (
                    {"definition_key": key, "where": {"colony_id": colony}}
                    for colony in established_districts(economy, district))
                for criteria in options:
                    if any(target_key(action, target) not in self.batch.rejections
                           for target in self.targets(action, **criteria)):
                        leads[action] = {"action_type": action, **criteria}
                        break
        return list(leads.values())

    def catalog(self):
        for app, domain, allowed in DESKTOP_APPLICATIONS:
            domain = self.department if domain == "general" and self.department else domain
            actions = sorted(self.actions.intersection(allowed))
            if not actions:
                continue
            yield {
                "name": f"{app}__inspect_saved_targets", "domain": domain,
                "application_id": app, "read_only": True,
                "tags": ["native_capability_discovery"],
                "description": "List exact targets in the pinned save and rules. Select one or more using "
                               "their instance_id in a plan. These are proposed targets. The game will "
                               "check each again before posting.",
                "parameters": {"type": "object", "additionalProperties": False, "required": ["action_type"],
                               "properties": {"action_type": {"type": "string", "enum": actions},
                                              "definition_key": {"type": "string", "minLength": 1, "maxLength": 160},
                                              "where": {"type": "object", "description":
                                                  "Partial equality on the action's semantic target fields, applied before scanning."},
                                              "resource_key": {"type": "string", "minLength": 1, "maxLength": 160,
                                                  "description": "Restrict construction/removal to rule-declared resource production purpose."},
                                              **({"target": {"type": "object", "description":
                                                  "Optional exact semantic target, using the parameters of a listed offer; "
                                                  "the game validates the entire target, including a requested market lot count."}}
                                                 if self.quote_query is not None else {})}},
            }
            for action in actions:
                yield {"name": action, "domain": domain, "application_id": app, "read_only": False,
                       "tags": ["native_session_post"],
                       "description": "Use the exact saved target handle. Native verification precedes dispatch.",
                       "parameters": {"type": "object", "additionalProperties": False, "required": ["instance_id"],
                                      "properties": {"instance_id": {"type": "string", "pattern": "^[a-f0-9]{32}$"}}}}

    def read(self, name, arguments):
        action = arguments["action_type"]
        tool = next((row for row in self.catalog() if row["name"] == name), None)
        if tool is None or action not in tool["parameters"]["properties"]["action_type"]["enum"]:
            raise ValueError("Target query is outside the authorized department")
        rows, quote_reports = [], []
        from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
        from iag.stellaris.execution.action_registry import builtin_action_registry
        pending_lane = PRODUCT_ACTIONS[action].route in {"windows_player_events", "windows_managed_pending"}
        semantic = PRODUCT_ACTIONS[action].semantic_candidate_filters
        if not semantic and any(key in arguments for key in ("where", "resource_key")):
            raise ValueError("Semantic filters are unavailable for this action")
        pending_offers = None
        if self.quote_query is not None and ("target" in arguments or pending_lane):
            requested = (builtin_action_registry().get(action).validate_target(arguments["target"]).model_dump(mode="json")
                         if "target" in arguments else None)
            report = self.quote_query(action, requested)
            quote_reports.append(report)
            pending_offers = {target_key(action, offer["parameters"]): offer for offer in report["instances"]}
            targets = [offer["parameters"] for offer in report["instances"]]
        else:
            targets = self.targets(action, **{key: arguments[key] for key in
                ("definition_key", "where", "resource_key") if key in arguments})
        checked = []
        for target in targets:
            checked.append(target)
            if target_key(action, target) in self.batch.rejections:
                continue
            if not self._matches_trigger(action, target):
                continue
            current_quote = None
            if self.quote_query is not None:
                if pending_offers is not None:
                    current_quote = pending_offers[target_key(action, target)]
                else:
                    report = self.quote_query(action, target)
                    quote_reports.append(report)
                    current_quote = next((offer for offer in report["instances"] if offer["parameters"] == target), None)
                if current_quote is None:
                    continue
            handle = uuid.uuid4().hex
            self.batch.offers[handle] = (action, target)
            row = {"instance_id": handle, "action_type": action,
                         "application_id": tool["application_id"], "parameters": target,
                         **({"observed_origin_system_id": fleet_origin(self.batch.observation, target["fleet_id"]),
                             "route_evidence": "adjacent_hyperlane_in_authorized_save",
                             "fleet_name": next((fleet.get("display_name_hint") or fleet.get("name_key")
                                                 for fleet in self.batch.observation["domains"]
                                                 .get("military", {}).get("fleets", ())
                                                 if fleet["fleet_id"] == target["fleet_id"]), None)}
                            if action == "move_fleet" else {})}
            if action == "start_research" and self.batch.refill_for and self.batch.refill_for[1]:
                slot = self.batch.observation["domains"]["research"]["fields"][target["area"]]
                row["always_available_in_save"] = target["technology_id"] in slot.get("always_available", ())
            if current_quote is not None:
                row["current_quote"] = {key: current_quote[key] for key in
                                        ("parameter_sources", "native_validation", "evidence_tier")}
                if "pending_proposal" in current_quote:
                    row["pending_proposal"] = current_quote["pending_proposal"]
            rows.append(row)
            if semantic and len(rows) >= 8:
                break
        return {"schema": "automatic_saved_targets.v1", "status": "saved_targets", "instances": rows,
                "coverage": {"validation_budget": 64 if semantic else len(targets),
                             "candidate_count": len(targets), "checked_targets": checked,
                             "checked_colonies": sorted({t["colony_id"] for t in checked if "colony_id" in t}),
                             "unexamined_reason": "offer_limit" if len(checked) < len(targets) else
                                 "bounded_candidate_scan" if semantic and len(targets) >= 64 else None},
                "prior_game_rejections": [entry for entry in self.batch.rejections.values()
                                          if entry["action_type"] == action],
                "prior_platform_failures": [entry for entry in self.batch.revalidation_feedback
                    if entry["action_type"]==action and entry["kind"].startswith("platform_")],
                "resource_shortfalls": [entry for entry in self.batch.revalidation_feedback
                    if entry["action_type"]==action and entry["kind"]=="resource_shortfall"],
                "native_quote_reports": [{key: report[key] for key in
                    ("status", "reason", "rejected", "coverage") if key in report} for report in quote_reports],
                "reason": None if rows else "no_executable_target" if self.quote_query else "no_observed_target"}

    def _matches_trigger(self, action, target):
        if self.batch.trigger_actions is None:
            return True
        field = {"start_research": "area", "build_building": "colony_id", "move_fleet": "fleet_id"}.get(action)
        identity = target[field] if field else target_key(action, target)
        return identity in self.batch.triggers.get(action, ())

    def targets(self, action, *, definition_key=None, where=None, resource_key=None):
        from iag.stellaris.execution.windows_department import COMMANDS
        if action in COMMANDS:
            saved = self.department_candidates
            if (saved is None or saved.visible["snapshot_id"] != self.batch.observation["snapshot_id"]
                    or saved.visible["game_date"] != self.batch.observation["game_date"]):
                raise ValueError("Department review requires its pinned saved candidates")
            from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, hook
            semantic = PRODUCT_ACTIONS[action].semantic_candidate_filters
            rows = hook(PRODUCT_ACTIONS[action].candidate_source)(action, saved,
                limit=64 if semantic else 16, definition_key=definition_key,
                **({"where": where, "resource_key": resource_key} if semantic else {}))
            return [row["parameters"] for row in rows["candidates"]]
        if definition_key is not None and action != "build_building":
            raise ValueError("Definition filter is outside this action")
        domains = self.batch.observation["domains"]
        research = domains.get("research", {})
        if action == "start_research":
            if self.batch.refill_for is not None:
                area, predecessor = self.batch.refill_for
                slot = research.get("fields", {}).get(area, {})
                legal = slot.get("legal_candidate_ids", ())
                if predecessor is not None:
                    stable = (technology for technology in slot.get("always_available", ()) if technology in legal)
                    legal = dict.fromkeys((*stable, *legal))
                return [{"area": area, "technology_id": technology, "expected_current_technology_id": None}
                        for technology in legal
                        if technology not in {predecessor, self.batch.discarded_research}][:4]
            return [{"area": area, "technology_id": technology, "expected_current_technology_id": None}
                    for area, slot in research.get("fields", {}).items() if slot.get("slot_status") == "empty"
                    for technology in slot.get("legal_candidate_ids", [])[:4]]
        if action == "build_building":
            from iag.stellaris.execution.action_registry import builtin_action_registry
            from iag.stellaris.execution.candidate_filters import validate_where, validate_resource_key, definition_produces
            where = validate_where(builtin_action_registry().get(action), where) or {}
            resource_key = validate_resource_key(resource_key)
            keys = {definition_key} if definition_key is not None else None
            if "building_id" in where:
                keys = {where["building_id"]} if keys is None else keys.intersection({where["building_id"]})
            if resource_key is not None:
                index = self.batch.rules.saved_department_actions.index
                producing = {b.key for b in self.batch.rules.saved_construction.buildings
                             if resource_key in definition_produces(index, "buildings", b.key,
                                                                   resource_key=resource_key)}
                keys = producing if keys is None else keys.intersection(producing)
            pairs = dict.fromkeys(
                (zone["colony_id"], option["building_key"], zone["zone_id"])
                for zone in self.batch.rules.saved_construction.candidates(domains.get("economy", {}), research,
                    definition_keys=keys, selected_colony=where.get("colony_id"), selected_zone=where.get("zone_id"))
                if self._matches_trigger(action, zone)
                for option in zone["options"]
                if definition_key is None or option["building_key"] == definition_key
            )
            from itertools import zip_longest
            groups = {}
            for colony, building, zone in pairs:
                groups.setdefault(colony, []).append({"colony_id": colony, "building_id": building, "zone_id": zone})
            return [row for group in zip_longest(*groups.values()) for row in group if row is not None][:64]
        military = domains.get("military", {})
        systems = {row["system_id"]: row for row in self.batch.fleet_routes}
        return [{"fleet_id": row["fleet_id"], "destination_system_id": destination}
                for row in military.get("fleets", []) if row["ship_class"] == "shipclass_military"
                and row["movement"]["state"] == "move_idle" and not row["has_current_order"]
                and self._matches_trigger(action, row)
                for destination in systems.get(row["movement"]["current_system_id"], {}).get("hyperlane_neighbors", [])
                ][:16]

    def prepare(self, action):
        handle = action.arguments.get("instance_id")
        candidate = self.batch.offers.get(handle)
        if candidate is None or candidate[0] != action.action_type or action.action_type not in self.actions:
            raise ValueError("Expected a target issued by this saved review")
        arguments = {"automatic_batch": self.batch.id, "automatic_target": candidate[1]}
        if self.batch.refill_for is not None:
            arguments["automatic_research_refill"] = True
        if action.action_type == "move_fleet":
            arguments["automatic_move_basis"] = {
                "origin_system_id": fleet_origin(self.batch.observation, candidate[1]["fleet_id"]),
                "save_sha256": self.batch.observation["snapshot_id"],
                "observed_game_date": self.batch.observation["game_date"],
            }
        return action.model_copy(update={"arguments": arguments})
