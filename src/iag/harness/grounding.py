"""Verify typed model output against the evidence pinned to one planning turn."""

from collections import Counter
from functools import cached_property

from pydantic import Field, StrictInt, ValidationError

from iag.harness.contracts import AgentRole, ObservationClaim, PlanNodeState, StrictModel
from iag.harness.tools import ROLE_DOMAINS
from iag.stellaris.game_knowledge import normalized_version


class ResearchAdvice(StrictModel):
    area: str
    technology_key: str
    selection: str


class BuildingAdvice(StrictModel):
    colony_id: StrictInt
    planet_id: StrictInt
    zone_id: StrictInt
    building_key: str


class HoldAdvice(StrictModel):
    fleet_id: StrictInt
    system_id: StrictInt


class MovementAdvice(StrictModel):
    fleet_id: StrictInt
    from_system_id: StrictInt
    to_system_id: StrictInt
    condition: str = Field(min_length=1, max_length=1000)


class ConditionalAdvice(StrictModel):
    condition: str = Field(min_length=1, max_length=1000)


ADVICE = {
    "recommend_research": (AgentRole.ECONOMY, ResearchAdvice),
    "recommend_building": (AgentRole.ECONOMY, BuildingAdvice),
    "recommend_hold": (AgentRole.MILITARY, HoldAdvice),
    "recommend_move": (AgentRole.MILITARY, MovementAdvice),
    "conditional_review": (None, ConditionalAdvice),
}
ADVICE_GUIDANCE = (
    "Use only these action types and exact arguments in this save-only plan. "
    "Economy: recommend_research {area,technology_key,selection} where selection is start or keep; "
    "recommend_building {colony_id,planet_id,zone_id,building_key} copied from saved_building_candidates. "
    "Military: recommend_hold {fleet_id,system_id}; recommend_move {fleet_id,from_system_id,to_system_id,condition} "
    "with a visible adjacent saved hyperlane and a condition requiring current passage verification. "
    "Any department: conditional_review {condition} for a direction or deferment when a concrete choice lacks evidence. "
    "Use task.references [{kind,value}] for any other mentioned concrete entities; use numeric IDs for objects "
    "and string keys for definitions. For a cited hyperlane, use kind=hyperlane and value=[from_system_id,to_system_id]. "
    "Leave action.target_id empty: the typed arguments identify the target. "
)
ECONOMY_ADVICE_GUIDANCE = (
    "Candidate prerequisite_status=satisfied_in_save means all listed prerequisite techs are already researched in this save. "
    "The research draw lists selectable techs; absence from that draw cannot disprove a completed prerequisite. "
    "For construction, copy the exact candidate and describe remaining current Native checks. "
    "For a deferment use a decision-changing unknown such as the current quote. "
    "A queued item's price describes that item; never apply it to a different building. "
    "free_jobs, free_workforce_raw and unfilled_workforce_capacity_raw are unfilled job capacity in the save. "
    "They do not measure available workers. new_job_staffing is null. Do not require positive job openings "
    "before adding capacity or claim which population category will fill future jobs. "
    "Use only the measured numbers necessary for this one decision. When citing empire-wide research output, "
    "use the saved research_total; individual fields can have different rates. "
    "Assert a technology effect only with a matching rule result. Otherwise justify research with observed slot state "
    "and strategic preference. Raw progress in different technologies does not establish relative completion. "
)
CLAIM_GUIDANCE = (
    "Facts about full employment, the geographical adjacency of another country, or agreement presence "
    "must be in claims [{kind,subject_id,value,source}] and consistent with the same facts in prose. "
    "Use only full_employment (colony ID), neighboring_country (contact country ID), or agreement_presence "
    "(contact country ID, or null for empire-wide coverage). Copy source and boolean or null from "
    "employment_evidence, contact_evidence or agreement_evidence. Null means unknown. "
    "Call a recorded contact a contact, even if it is the only one. Geographical neighboring status requires an observed edge and owner. "
    "Unknown agreement coverage stays unknown even when the contact or agreement list is empty. "
    "Zero free workforce is not full employment. "
    "When you supply no such claim, omit those assertions from the prose. "
    "Use current save or quote evidence for facts about this empire. A definition describes a conditional "
    "effect or base cost. Describe it that way unless the current observation or quote proves the realized "
    "effect or payable cost. Omit invented amounts, timings, and unidentified locations. If evidence is "
    "partial, say what it covers and leave unobserved conditions open. "
    "A budget-exhausted search can show that no returned offer matched, not that no legal choice exists. "
    "When the player names a site or scope, wait for a matching offer or ask before choosing another. "
)

FAMILIES = {"technology": "technology", "building": "buildings", "district": "districts", "zone": "zones"}
ARGUMENT_REFERENCES = {
    "technology_id": "technology", "technology_key": "technology",
    "building_id": "building", "building_key": "building", "target_building_id": "building",
    "district_type": "district", "district_key": "district", "district_id": "district_id",
    "zone_type": "zone", "zone_key": "zone", "zone_id": "zone_id",
    "colony_id": "colony", "source_colony_id": "colony", "target_colony_id": "colony",
    "planet_id": "planet", "target_planet_id": "planet",
    "fleet_id": "fleet", "source_fleet_id": "fleet", "target_fleet_id": "fleet", "other_fleet_id": "fleet",
    "system_id": "system", "from_system_id": "system", "to_system_id": "system",
    "start_system_id": "system", "endpoint_system_id": "system", "destination_system_id": "system",
    "origin_system_id": "system", "source_system_id": "system", "target_system_id": "system",
    "hyperlane": "hyperlane",
}


class TurnGrounding:
    def __init__(self, observation, role, rules_provider, *, read_only):
        self.observation = observation
        self.role = role
        self.rules_provider = rules_provider
        self.read_only = read_only
        domains = observation.state.get("domains", {})
        self.domains = domains if role == AgentRole.SUPREME else {
            domain: value for domain, value in domains.items() if domain in ROLE_DOMAINS[role]
        }
        self.economy = self.domains.get("economy", {})
        self.research = self.domains.get("research", {})
        military = self.domains.get("military", {})
        planets = self.economy.get("planets", [])
        self.colonies = {p["colony_id"]: p for p in [*planets, *military.get("owned_colony_links", [])]
                         if type(p.get("colony_id")) is int}
        self.planets = {p["planet_id"] for p in planets if type(p.get("planet_id")) is int}
        self.fleets = {f["fleet_id"]: f for f in military.get("fleets", []) if type(f.get("fleet_id")) is int}
        self.systems = {s["system_id"]: s for s in military.get("systems", [])}
        for system in self.systems.values():
            self.planets.update(system.get("planet_ids", []))
            # This historical military field contains planet references.
            self.planets.update(system.get("owned_planet_ids", []))
        self.zones = {z["zone_id"]: (p, z) for p in planets for z in p.get("zones", [])}
        self.districts = {d["district_id"]: (p, d) for p in planets for d in p.get("districts", [])}
        self.identities = {"colony": self.colonies, "planet": self.planets, "fleet": self.fleets,
                           "system": self.systems, "zone_id": self.zones, "district_id": self.districts}
        technology_refs = set(self.research.get("known_technologies", []))
        for field in self.research.get("fields", {}).values():
            technology_refs.update(field.get("legal_candidate_ids") or [])
            if current := field.get("current"):
                technology_refs.add(current["technology_id"])
        self.keys = {
            "technology": technology_refs,
            "building": {b["type"] for _, z in self.zones.values() for b in z["buildings"]} |
                        {p.get("building_id") for col in planets
                         for p in col.get("construction", {}).get("pending_items", [])},
            "district": {d["type"] for _, d in self.districts.values()},
            "zone": {z["type"] for _, z in self.zones.values()},
        }
        self.checked_keys = {}

    @cached_property
    def rules(self):
        rules = self.rules_provider(self.observation)
        if rules is None:
            return None
        saved = normalized_version(self.observation.state.get("game_version"))
        installed = normalized_version(rules.package.game_version)
        return rules if saved and saved == installed else None

    @cached_property
    def construction(self):
        rows = []
        if self.read_only and self.role == AgentRole.ECONOMY and self.rules and self.rules.package.status == "ready":
            rows = self.rules.saved_construction.candidates(self.economy, self.research)
        return {
            "source": "frozen save occupancy and effective version-matched rules",
            "semantics": "Static candidates for consideration; remaining scripted conditions, costs and current Native buildability unverified. Use fresh Native offers whenever available.",
            "zones": rows,
        }

    def _reference_error(self, kind, value):
        if kind == "hyperlane":
            if (not isinstance(value, (list, tuple)) or len(value) != 2
                    or any(type(system) is not int for system in value)
                    or value[0] not in self.systems or value[1] not in self.systems[value[0]].get("hyperlane_neighbors", [])):
                return f"hyperlane {value!r} is absent from this role's observed graph"
        elif kind in self.identities:
            if type(value) is not int or value not in self.identities[kind]:
                return f"{kind} {value!r} is not an observed ID of that kind in this role"
        elif kind in FAMILIES:
            if not isinstance(value, str) or not value:
                return f"{kind} requires an exact definition key"
            if value not in self.keys[kind]:
                item = (kind, value)
                if item not in self.checked_keys:
                    self.checked_keys[item] = bool(self.rules and self.rules.lookup(value, family=FAMILIES[kind]))
                if not self.checked_keys[item]:
                    return f"{kind} {value!r} was absent from this observation and its matching rules"
        return None

    def _claim_error(self, claim):
        kind, subject = claim.kind, str(claim.subject_id)
        diplomacy = self.domains.get("diplomacy", {})
        contact = diplomacy.get("contact_evidence", {}).get(subject, {})
        field = "value"
        if kind == "full_employment":
            record = self.economy.get("employment_evidence", {}).get(subject)
            field = kind
        elif kind == "neighboring_country":
            record = contact.get("adjacency")
        elif claim.subject_id is None:
            record = diplomacy.get("agreement_evidence")
        else:
            record = contact.get("agreement")
        if not record:
            return f"{kind} subject {subject} has no corresponding observation in this role"
        if record["source"] != claim.source or record[field] is not claim.value:
            return f"{kind} subject {subject} must use value {record[field]!r} from {record['source']}"
        return None

    def claim_errors(self, rows):
        if not isinstance(rows, list):
            return {0: ["claims must be an array"]}
        issues = {}
        for i, row in enumerate(rows):
            try:
                claim = ObservationClaim.model_validate(row)
            except ValidationError as error:
                issues[i] = [f"{'.'.join(map(str, e['loc']))}: {e['msg']}"
                             for e in error.errors(include_input=False, include_url=False)]
            else:
                if error := self._claim_error(claim):
                    issues[i] = [error]
        return issues

    def _inspect_task(self, task, reserved, selected):
        action = task["action"]
        name = action["action_type"]
        args = action.get("arguments", {})
        issues = []
        if self.read_only:
            definition = ADVICE.get(name)
            if definition is None or definition[0] not in (None, self.role):
                return [f"action_type {name!r} is not an allowed save-only proposal for {self.role.value}"]
            try:
                definition[1].model_validate(args)
            except ValidationError as error:
                return [f"action.arguments.{'.'.join(map(str, e['loc']))}: {e['msg']}"
                        for e in error.errors(include_input=False, include_url=False)]
            if action.get("target_id"):
                issues.append("action.target_id must be empty for typed save-only proposals")
        for ref in task.get("references", []):
            if error := self._reference_error(ref["kind"], ref["value"]):
                issues.append(f"references: {error}")
        for field, kind in ARGUMENT_REFERENCES.items():
            if field in args and args[field] is not None:
                if error := self._reference_error(kind, args[field]):
                    issues.append(f"action.arguments.{field}: {error}")
        for index, errors in self.claim_errors(task.get("claims", [])).items():
            issues.extend(f"claims[{index}]: {error}" for error in errors)

        colony_id = args.get("colony_id")
        colony = self.colonies.get(colony_id) if type(colony_id) is int else None
        if colony is not None and "planet_id" in args and colony["planet_id"] != args["planet_id"]:
            issues.append(f"colony {args['colony_id']} belongs to planet {colony['planet_id']}")
        for object_key, records in (("zone_id", self.zones), ("district_id", self.districts)):
            object_id = args.get(object_key)
            if type(object_id) is int and object_id in records:
                owner, _ = records[object_id]
                if (colony is not None and owner.get("colony_id") != args["colony_id"]
                        or "planet_id" in args and owner.get("planet_id") != args["planet_id"]):
                    issues.append(f"{object_key} {args[object_key]} belongs to planet {owner['planet_id']}")

        if not self.read_only or issues:
            return issues
        if name == "recommend_research":
            area, technology, selection = args["area"], args["technology_key"], args["selection"]
            field = self.research.get("fields", {}).get(area, {})
            current = (field.get("current") or {}).get("technology_id")
            if selection == "keep" and current == technology:
                return []
            if (selection == "start" and technology in (field.get("legal_candidate_ids") or [])
                    and field.get("slot_status") == "empty"):
                return []
            return [f"{area}: keep the observed current selection or start an exact listed candidate in an empty slot; "
                    f"current={current!r}, options={field.get('legal_candidate_ids')}"]
        if name in {"recommend_hold", "recommend_move"}:
            fleet = self.fleets[args["fleet_id"]]
            origin = args.get("from_system_id", args.get("system_id"))
            if fleet.get("movement", {}).get("current_system_id") != origin:
                return [f"fleet {args['fleet_id']} is not observed in system {origin}"]
            if name == "recommend_move":
                target = args["to_system_id"]
                if not fleet.get("player_controllable") or fleet.get("stationary_installation"):
                    return [f"fleet {args['fleet_id']} is not an observed controlled mobile fleet"]
                if target not in self.systems[origin].get("hyperlane_neighbors", []):
                    return [f"{origin} → {target} is not an observed hyperlane"]
        if name == "recommend_building":
            zone = next((row for row in self.construction["zones"] if all(row[key] == args[key]
                         for key in ("colony_id", "planet_id", "zone_id"))), None)
            option = next((item for item in zone["options"] if item["building_key"] == args["building_key"]), None) if zone else None
            if option is None:
                return ["choose an exact (colony_id, planet_id, zone_id, building_key) from saved_building_candidates "
                        "or return a conditional_review with the missing prerequisite"]
            if zone["occupied"] + zone["queued_reservations"] + reserved[zone["zone_id"]] >= zone["capacity"]:
                return [f"zone {zone['zone_id']} has no open capacity after prior tasks"]
            key = (zone["colony_id"], option["building_key"])
            empire_key = (None, option["building_key"])
            for counter_key, field in ((key, "planet_remaining"), (empire_key, "empire_remaining")):
                if option[field] is not None and selected[counter_key] >= option[field]:
                    return [f"{field} exhausted for {option['building_key']} by earlier tasks"]
            selected.update((key, empire_key))
            reserved[zone["zone_id"]] += 1
        return []

    def task_errors(self, document):
        reserved, selected = Counter(), Counter()
        return {i: issues for i, task in enumerate(document.get("tasks", []))
                if (issues := self._inspect_task(task, reserved, selected))}


def mark_ungrounded_tasks(document, errors):
    tasks = document["tasks"]
    rejected = {tasks[i]["node_id"] for i in errors}
    while True:
        dependent = {
            i: [f"dependency {node} is ungrounded" for node in task.get("depends_on", []) if node in rejected]
            for i, task in enumerate(tasks) if task["node_id"] not in rejected
        }
        dependent = {i: issues for i, issues in dependent.items() if issues}
        if not dependent:
            break
        rejected.update(tasks[i]["node_id"] for i in dependent)
        errors.update(dependent)
    for i, issues in errors.items():
        tasks[i].update(state=PlanNodeState.UNGROUNDED.value, grounding_errors=issues)
