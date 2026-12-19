"""Player science follow-up hooks: anomaly research, excavation, special projects (T-231.2).

Save-derived candidates, exact ownership baselines and attributable effects for
``research_anomaly``, ``excavate_archaeological_site`` and
``start_special_project``. Economy owns research and science ship projects.

Real-save evidence used (read-only inspection of the shared player-click
corpus, no edits):

- ``research_anomaly_order`` (return-to-base reference, fleet 1):
  ``planet`` / ``progress`` / ``can_reach`` / ``order_id`` / ``commissioner``
  inside ``fleet.current_order``. The target planet carries
  ``anomaly="STORMS_PREC_ONE"`` and ``surveyed_by=<full country id>``.
- ``excavate_archaeological_site_fleet_order`` (build-colony-ship reference):
  ``archaeological_site`` (sites index) / ``progress`` / ``can_reach`` /
  ``order_id`` / ``commissioner``, with a nested ``sub_order`` movement leg
  while travelling. Sites serialize in ``archaeological_sites.sites`` with
  ``location.type/id`` / ``excavator_fleet`` / ``last_excavator_country`` /
  ``clues`` / ``difficulty``; site locations resolve to Planet objects.
- Special projects have instance ``id``, type key and ``scope.type/id``.
  ``days_left`` is a timeout and does not establish active research. The T-231
  DPORTAL click pair puts project 2 at the head of the owned physics queue;
  the previous technology moves to its second position. That queue transition
  proves starting a country research project.

T-231 real click pairs also establish the single-planet anomaly and excavation
order shapes. Completion labels remain provisional; no completion event choice
is covered. The system-wide ``research_anomalies`` command cannot bind a single
planet. Excavation uses its exact-build recovered factory queue default, while
the ordinary click queue modes are recovered in T-242/R-13. Country project
IDs use the actor-scoped getter recovered in T-243/R-14.
"""
from __future__ import annotations

import re

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.save_reconciliation import _evidence
from iag.stellaris.state.fleet_profiles import (
    INVALID_OBJECT_ID,
    anonymous_sections,
    direct_bare_scalar,
    integer_scalar,
    integer_values,
    movement_profile,
    named_sections,
    optional_section,
    owned_fleet_ids,
    quoted_value,
    repeated_integer,
)
from iag.stellaris.state.planet_profiles import parse_numeric_map
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .player_fleet_actions import _fleet_orders, _owned_fleet, _ship_class

SCIENCE_ACTIONS = ("research_anomaly", "excavate_archaeological_site", "start_special_project")
SCIENCE_SHIP_CLASS = "shipclass_science_ship"


def validate_science_target(action, target):
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def _science_fleet(index, owner, fleet_id):
    """An owned science ship staffed by an owned scientist leader."""
    from iag.stellaris.state.expansion_order_facts import fleet_unavailable
    block = _owned_fleet(index, owner, fleet_id)
    if block is None or fleet_unavailable(index, block) or _ship_class(block) != SCIENCE_SHIP_CLASS:
        return None
    ship_ids = integer_values(block, "ships")
    if not ship_ids:
        return None
    ships = index.optional_numeric_map("ships")
    leaders = index.optional_numeric_map("leaders")
    staffed = False
    for ship_id in ship_ids:
        leader_id = integer_scalar(ships.get(ship_id) or "", "leader")
        if leader_id in (None, INVALID_OBJECT_ID):
            continue
        leader = leaders.get(leader_id) or ""
        if integer_scalar(leader, "country") == owner and quoted_value(leader, "class") == "scientist":
            staffed = True
            break
    if not staffed:
        return None
    return {"fleet_id": int(fleet_id), "block": block, "ship_ids": ship_ids,
            "orders": _fleet_orders(block), "movement": movement_profile(block)}


def _planets(index):
    return index.planets()


def _planet_system(index, planet_id):
    """Reverse lookup of a planet's star system through galactic_object rows."""
    matches = []
    for system_id, block in index.numeric_map("galactic_object").items():
        if block and planet_id in repeated_integer(block, "planet"):
            matches.append(system_id)
    return matches[0] if len(matches) == 1 else None


def _surveyed_by_owner(planet_block, owner):
    """surveyed_by serializes the surveying country's full reference (T-231.2
    observation: 0 for the player, 16777219+ for other empires — never a bitset).
    Multi-empire survey serialization is unobserved in the corpus and treated
    as a coverage gap instead of guessed."""
    value = integer_scalar(planet_block, "surveyed_by")
    return value == owner


def _sites(index):
    """Parse archaeological_sites.sites as a numeric map of site objects."""
    section = index.optional_section("archaeological_sites")
    if not section:
        return {}
    inner = optional_section(section, "sites")
    if not inner:
        return {}
    return parse_numeric_map(inner.strip())


def _project_rows(index, owner):
    """Special project rows with exact scope type/id parsed at line level."""
    country = index.numeric_map("country").get(owner)
    if not country:
        return {}
    projects = {}
    for row in named_sections(country, "special_project"):
        project_id = integer_scalar(row, "id")
        if project_id is None:
            continue
        scope = optional_section(row, "scope")
        scope_type = direct_bare_scalar(scope, "type")
        identity = direct_bare_scalar(scope, "id")
        scope_id = int(identity) if identity and identity.isdecimal() else None
        projects[project_id] = {
            "status": direct_bare_scalar(row, "status"),
            "id": project_id,
            "type": quoted_value(row, "special_project"),
            "days_left": integer_scalar(row, "days_left"),
            "scope_type": scope_type,
            "scope_id": scope_id,
        }
        if scope_type == "ship":
            origin = optional_section(scope, "from")
            if direct_bare_scalar(origin, "type") == "planet":
                projects[project_id]["origin_planet_id"] = integer_scalar(origin, "id")
    return projects


def project_fleet(index, owner, project):
    """Resolve an owned ship event without publishing another country's scope."""
    if project["scope_type"] != "ship" or project["scope_id"] is None:
        return {}
    from iag.stellaris.state.expansion_order_facts import disabled_ships
    fleets = index.optional_numeric_map("fleet")
    ship = project["scope_id"]
    for fid in owned_fleet_ids(index.numeric_map("country")[owner]):
        raw = fleets.get(fid)
        if raw and ship in integer_values(raw, "ships"):
            return {"fleet_id": fid, "ship_id": ship, "disabled": ship in disabled_ships(index, [ship]),
                    "origin_planet_id": project.get("origin_planet_id"),
                    "system_id": movement_profile(raw).get("current_system_id")}
    return {}


def _project_research_positions(index, owner):
    country = index.numeric_map("country").get(owner) or ""
    tech = optional_section(country, "tech_status")
    positions = {}
    for area in ("physics", "society", "engineering"):
        for position, item in enumerate(anonymous_sections(optional_section(tech, area + "_queue"))):
            project_id = integer_scalar(item, "special_project")
            if project_id is not None:
                positions.setdefault(project_id, []).append({"area": area, "position": position})
    return positions


def measure(action, target, owner, index):
    """Exact save-side baseline; None when facts are unverifiable."""
    if action == "start_special_project":
        project = _project_rows(index, owner).get(int(target["special_project_id"]))
        if project is None:
            return None
        return {"project": dict(project),
                "research_queue_positions": _project_research_positions(index, owner).get(project["id"], [])}
    fleet_id = int(target["fleet_id"])
    fleet = _science_fleet(index, owner, fleet_id)
    if fleet is None:
        return None
    base = {
        "fleet_id": fleet_id,
        "orders": fleet["orders"],
        "movement": fleet["movement"],
    }
    if action == "research_anomaly":
        planet_id = int(target["planet_id"])
        planet = _planets(index).get(planet_id)
        if not planet:
            return None
        base["anomaly_key"] = quoted_value(planet, "anomaly")
        base["planet_surveyed_by_owner"] = _surveyed_by_owner(planet, owner)
        base["system_id"] = _planet_system(index, planet_id)
        return base
    site_id = int(target["archaeological_site_id"])
    site = _sites(index).get(site_id)
    if not site:
        return None
    location = optional_section(site, "location")
    location_id = integer_scalar(location, "id")
    planet = _planets(index).get(location_id) if location_id is not None else None
    base["site"] = {
        "type": quoted_value(site, "type"),
        "clues": integer_scalar(site, "clues"),
        "excavator_fleet": integer_scalar(site, "excavator_fleet"),
        "last_excavator_country": integer_scalar(site, "last_excavator_country"),
        "days_left": integer_scalar(site, "days_left"),
        "location_id": location_id,
        "location_surveyed_by_owner": _surveyed_by_owner(planet, owner) if planet else None,
    }
    return base


def project_rules(saved, project):
    rules = getattr(saved, "rules", None)
    return getattr(rules, "project_requirements", {}).get(project["type"], {})


def candidates(action, saved, *, limit=16, target=None, lots=1):
    """saved_department_candidates.v1 hook for the science follow-up family."""
    if action not in SCIENCE_ACTIONS or type(limit) is not int or not 1 <= limit <= 16 \
            or type(lots) is not int or lots != 1:
        raise ValueError("Unsupported player science candidate request")
    wanted = validate_science_target(action, target) if target is not None else None
    rows = []

    def result(truncated=False):
        return {"schema": "saved_department_candidates.v1", "action_type": action,
                "status": "observed" if saved.same_version else "rules_version_mismatch",
                "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
                "authority": "saved_candidate_requires_current_native_validation",
                "candidates": rows[:limit], "truncated": truncated}

    if not saved.same_version:
        return result()
    index = saved.snapshot.index
    owner = saved.actor

    def emit(candidate_target, evidence):
        rows.append({"parameters": candidate_target, "evidence": evidence})
        return len(rows) > limit

    if action == "start_special_project":
        projects = _project_rows(index, owner)
        for project_id in sorted(projects):
            project = projects[project_id]
            candidate_target = {"special_project_id": int(project_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            rule = project_rules(saved, project)
            if project.get("status") == "completed":
                continue
            if rule.get("event_scope") == "ship_event" or any(
                    key.startswith("shipclass_") for key in rule.get("requirements", {})):
                continue
            if project["type"] is None:
                continue
            if _project_research_positions(index, owner).get(project_id):
                continue  # Already present in an owned technology research queue.
            proof = {
                "project_type": project["type"],
                "scope_type": project["scope_type"],
                "scope_id": project["scope_id"],
                "availability_basis": "absent_from_owned_technology_research_queues",
                "eligibility": "owned_save_target_requires_current_native_validation",
            }
            if emit(candidate_target, proof):
                return result(True)
        return result()

    countries = index.numeric_map("country")
    country = countries.get(owner)
    if not country:
        return result()
    anomaly_assigned_planets = set()
    excavate_assigned_sites = set()
    for fleet_id in owned_fleet_ids(country):
        block = _owned_fleet(index, owner, fleet_id)
        if block is None:
            continue
        for order in _fleet_orders(block):
            if order["token"] == "research_anomaly_order" and order["fields"].get("planet", "").isdecimal():
                anomaly_assigned_planets.add(int(order["fields"]["planet"]))
            if order["token"] == "excavate_archaeological_site_fleet_order" \
                    and order["fields"].get("archaeological_site", "").isdecimal():
                excavate_assigned_sites.add(int(order["fields"]["archaeological_site"]))

    science_fleets = []
    for fleet_id in sorted(owned_fleet_ids(country)):
        fleet = _science_fleet(index, owner, fleet_id)
        if fleet is not None:
            science_fleets.append(fleet)

    if action == "research_anomaly":
        targets = []
        for planet_id, planet in sorted(_planets(index).items()):
            if not planet or not quoted_value(planet, "anomaly"):
                continue
            if not _surveyed_by_owner(planet, owner):
                continue
            if planet_id in anomaly_assigned_planets:
                continue  # Already being researched; no duplicate assignment.
            targets.append(planet_id)
        for fleet in science_fleets:
            if any(order["token"] == "research_anomaly_order" for order in fleet["orders"]):
                continue
            for planet_id in targets:
                candidate_target = {"fleet_id": fleet["fleet_id"], "planet_id": int(planet_id)}
                if wanted is not None and candidate_target != wanted:
                    continue
                system_id = _planet_system(index, planet_id)
                proof = {
                    "anomaly_key": quoted_value(_planets(index)[planet_id], "anomaly"),
                    "system_id": system_id,
                    "eligibility": "owned_save_target_requires_current_native_validation",
                }
                if emit(candidate_target, proof):
                    return result(True)
        return result()

    # excavate_archaeological_site
    sites = _sites(index)
    visible_sites = []
    for site_id, site in sorted(sites.items()):
        if not site:
            continue
        location = optional_section(site, "location")
        location_id = integer_scalar(location, "id")
        planet = _planets(index).get(location_id) if location_id is not None else None
        if not planet or not _surveyed_by_owner(planet, owner):
            continue  # Unverified visibility for non-planet locations: excluded as coverage gap.
        if site_id in excavate_assigned_sites:
            continue
        excavator = integer_scalar(site, "excavator_fleet")
        if excavator not in (None, INVALID_OBJECT_ID) and excavator in owned_fleet_ids(country):
            continue  # Already excavated by an owned fleet.
        visible_sites.append(site_id)
    for fleet in science_fleets:
        if any(order["token"] == "excavate_archaeological_site_fleet_order" for order in fleet["orders"]):
            continue
        for site_id in visible_sites:
            candidate_target = {"fleet_id": fleet["fleet_id"], "archaeological_site_id": int(site_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            site = sites[site_id]
            proof = {
                "site_type": quoted_value(site, "type"),
                "difficulty": integer_scalar(site, "difficulty"),
                "clues": integer_scalar(site, "clues"),
                "eligibility": "owned_save_target_requires_current_native_validation",
            }
            if emit(candidate_target, proof):
                return result(True)
    return result()


def bindings(action, target, owner, index, catalog=None):
    """Native bindings only for SDK-proven command fields.

    Single anomalies bind research_anomaly_order, never the system-wide
    research_anomalies command. Queue modes are the exact build's recovered
    ordinary click values. Country project IDs are checked by the Native
    country-scoped getter before constructing the command.
    """
    validated = validate_science_target(action, target)
    if action == "start_special_project":
        project_id = int(validated["special_project_id"])
        if project_id not in _project_rows(index, owner):
            raise ValueError("Project is absent from the owned country's project instances")
        return (
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field="special_project", storage_kind="u32", reference_type="", value=project_id),
        )
    fleet_id = int(validated["fleet_id"])
    if _science_fleet(index, owner, fleet_id) is None:
        raise ValueError("Fleet is absent from the owned staffed science ships")
    if action == "research_anomaly":
        planet_id = int(validated["planet_id"])
        planet = _planets(index).get(planet_id)
        if not planet or not quoted_value(planet, "anomaly"):
            raise ValueError("Planet carries no recorded anomaly")
        system_id = _planet_system(index, planet_id)
        if system_id is None:
            raise ValueError("Planet system is unresolved")
        queue = getattr(catalog, "player_order_queue_defaults", {}).get("anomaly")
        if type(queue) is not int:
            raise ValueError("Anomaly click queue mode is absent from the exact-build runtime catalog")
        return (
            NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet_id),
            NativeProbeBinding(field="planet", storage_kind="ref", reference_type="CPlanet", value=planet_id),
            NativeProbeBinding(field="queue", storage_kind="i32", reference_type="", value=queue),
        )
    site_id = int(validated["archaeological_site_id"])
    if site_id not in _sites(index):
        raise ValueError("Archaeological site is absent from the save")
    queue_default = getattr(catalog, "excavate_queue_default", None)
    if type(queue_default) is not int:
        raise ValueError("Excavation queue default is absent from the exact-build runtime catalog")
    return (
        NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet_id),
        NativeProbeBinding(field="archaeological_site", storage_kind="ref", reference_type="CArchaeologicalSite",
                           value=site_id),
        NativeProbeBinding(field="queue", storage_kind="i32", reference_type="", value=queue_default),
    )


def basis(action, target, owner, saved, **proof):
    return {"before": measure(action, target, owner, saved.snapshot.index)}


def _new_orders(before, after):
    before_ids = {row["order_id"] for row in before["orders"] if row["order_id"] is not None}
    return [row for row in after["orders"]
            if row["order_id"] is not None and row["order_id"] not in before_ids]


def _anomaly_transition(target, before, after):
    planet_id = int(target["planet_id"])
    new_orders = [row for row in _new_orders(before, after) if row["token"] == "research_anomaly_order"]
    matching = [row for row in new_orders
                if row["fields"].get("planet", "").isdecimal() and int(row["fields"]["planet"]) == planet_id]
    if matching:
        return True, "order_recorded", {"new_order_ids": [row["order_id"] for row in matching]}
    # The target may have been researched by another fleet.
    if before.get("anomaly_key") and not after.get("anomaly_key"):
        return None, "target_resolved", {"anomaly_key": before["anomaly_key"]}
    return None, None, {}


def _excavate_transition(target, before, after):
    site_id = int(target["archaeological_site_id"])
    new_orders = [row for row in _new_orders(before, after)
                  if row["token"] == "excavate_archaeological_site_fleet_order"]
    matching = [row for row in new_orders
                if row["fields"].get("archaeological_site", "").isdecimal()
                and int(row["fields"]["archaeological_site"]) == site_id]
    if matching:
        return True, "order_recorded", {
            "new_order_ids": [row["order_id"] for row in matching],
            "order_token_status": "4_6_real_player_click_pair_t231_excavate"}
    site_before = before.get("site") or {}
    site_after = after.get("site") or {}
    if site_after.get("type") is None and site_before.get("type") is not None:
        return True, "excavation_completed", {
            "completion_evidence": "site_object_removed_provisional_not_click_verified"}
    before_clues = site_before.get("clues")
    after_clues = site_after.get("clues")
    if (before_clues is not None and after_clues is not None and after_clues > before_clues
            and site_after.get("excavator_fleet") == int(target["fleet_id"])):
        return None, "excavation_partial", {"clues_before": before_clues, "clues_after": after_clues}
    return None, None, {}


def _project_transition(target, before, after):
    project_before = before.get("project") or {}
    project_after = after.get("project") or {}
    same_project = all(project_before.get(key) == project_after.get(key)
                       for key in ("id", "type", "scope_type", "scope_id"))
    active = [p for p in after.get("research_queue_positions", []) if p["position"] == 0]
    if (project_before.get("id") == target["special_project_id"] and same_project
            and not before.get("research_queue_positions") and active):
        return True, "project_started", {
            "start_evidence": "owned_project_added_at_technology_queue_head_real_click_t231",
            "project_type": project_before.get("type"), "research_queue_positions": active}
    if project_before.get("type") is not None and project_after.get("type") is None:
        return None, None, {
            "project_absent": True,
            "absence_evidence": "completion_or_cancellation_indistinguishable_unconfirmed"}
    return None, None, {}


TRANSITIONS = {
    "research_anomaly": _anomaly_transition,
    "excavate_archaeological_site": _excavate_transition,
    "start_special_project": _project_transition,
}


def read_effect(action, target, owner, save, posted):
    """effect_reader hook: new assigned orders distinguished from completed work."""
    validated = validate_science_target(action, target)
    before = (posted.get("department_effect_basis") or {}).get("before")
    after = measure(action, validated, owner, save.get("index") or WorldStateIndex(save["gamestate"])) if before is not None else None
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage, detail = None, None, {}
    if before is not None and after is not None and post_date and save_date and save_date >= post_date:
        verdict, stage, detail = TRANSITIONS[action](validated, before, after)
        # A later date alone cannot distinguish consumed/completed orders from cancellation.
        # Preserve the transition's explicit three-valued result.
    reason = {True: "department_effect_observed", False: "later_save_refutes_department_effect",
              None: "department_effect_remains_unconfirmed"}[verdict]
    evidence = _evidence(save, posted, validated, {"before": before, "after": after, **detail}, verdict, reason)
    if stage:
        evidence["effect_stage"] = stage
    return evidence
