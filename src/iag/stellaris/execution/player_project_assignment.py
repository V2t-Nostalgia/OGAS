"""Player ship-assigned special project hooks: ``assign_special_project`` (T-231.12).

Save-derived candidates, exact ownership baselines and attributable effects for
assigning one owned fleet to one owner-local special project instance through
the flat ``collect_data_fleet_order_command``. This command is strictly
separate from the country research command ``research_project_command``
(T-242/R-13): no shared parameter multiplexing, no galactic_object binding — the engine
factory default ``0xffffffff`` selects a single local project (R-13), so
that field stays unbound. The click reference uses the system menu with one
eligible project; full save deltas qualify its resulting assignment.

Real-save evidence used (read-only inspection, no edits):

- ``r730-evidence/project/before.sav`` (2215.07): fleet 462, an AI-owned
  (country 16777220) ``shipclass_science_ship`` fleet, carries a CURRENT
  ``collect_data_fleet_order`` serialized as::

      collect_data_fleet_order={
        special_project=3
        sub_order={ move_to_system_point_order={ coordinate={...} can_reach=yes commissioner=4294967295 } }
        can_reach=yes
        order_id=20
        commissioner=4294967295
      }

  That country's project instance ``id=3`` is a debris-shaped row (no type key,
  ``carrier``/``coordinate`` sections) while the PLAYER country 0 in the same
  save carries its own local-id rows — the same number under two countries
  denotes different projects, so identity is always
  country + local id + type + scope, never the bare id.
- The player click pair assignproject/{before,after}.sav (2260.01.26)
  assigns constructor fleet2 to CARAVAN_HULK_PROJECT id12 through Sol's
  Research Projects menu, where this is the only eligible project. The new
  current collect_data_fleet_order has special_project=12 and order_id=97,
  replacing movement order96. Completion and event choices are not covered.

Vanilla definition facts (offline inspection of shared/game-data-4.5.4
``common/special_projects``, frozen 4.5.x reference only — the 4.6.0 runtime
has no definition index wired into this module): ship requirements vary per
project (``requirements = { shipclass_science_ship = 1 leader = scientist }``
for most science projects; ``triggered_requirement`` with ``is_ship_class =
shipclass_constructor OR is_arkship_fleet`` for CARAVAN_HULK_PROJECT; military
and transport classes for others). Because no runtime resolver exists, the
per-project ship requirement is reported as unresolved instead of guessed, no
project keys are hardcoded, and final feasibility stays with the current
Native ``IsValid`` quote filtering.
"""
from __future__ import annotations

import json

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.execution.save_reconciliation import _evidence
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    INVALID_OBJECT_ID,
    integer_scalar,
    integer_values,
    movement_profile,
    named_sections,
    owned_fleet_ids,
    optional_section,
    quoted_value,
)
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .player_fleet_actions import _fleet_orders, _owned_fleet, _ship_class
from .player_science_actions import _project_research_positions, _project_rows

ASSIGNMENT_ACTION = "assign_special_project"
ASSIGNMENT_ORDER_TOKEN = "collect_data_fleet_order"
ORDER_SHAPE_PROVENANCE = "4_6_0_player_click_constructor_project12_order97"


def validate_assignment_target(action, target):
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def _scientist_crewed(index, owner, fleet_block):
    """True when any member ship is led by an owned scientist-class leader.

    Class-agnostic version of the staffing check inside
    ``player_science_actions._science_fleet``: constructors and military ships
    normally serialize no leader, which is reported as plain evidence instead
    of disqualifying the fleet — engine validity decides eligibility.
    """
    ships = index.optional_numeric_map("ships")
    leaders = index.optional_numeric_map("leaders")
    for ship_id in integer_values(fleet_block, "ships"):
        leader_id = integer_scalar(ships.get(ship_id) or "", "leader")
        if leader_id in (None, INVALID_OBJECT_ID):
            continue
        leader = leaders.get(leader_id) or ""
        if integer_scalar(leader, "country") == owner and quoted_value(leader, "class") == "scientist":
            return True
    return False


def _is_station(fleet_block):
    """Station objects serialize ``properties.station=yes`` in the fleet map.

    Real-save corroboration (r730-evidence/project/before.sav): mining/research
    stations and the starbase all carry ``station=yes`` without ``mobile``,
    while science/constructor/military fleets carry ``mobile=yes`` without
    ``station``. A fleet object with neither flag is NOT a station verdict;
    it stays unclassified and native validation decides.
    """
    props = optional_section(fleet_block, "properties")
    if not props:
        return False
    return any(key == "station" and value == "yes"
               for key, value in parse_clausewitz(props) if isinstance(value, str))


def _assignment_fleet(index, owner, fleet_id):
    """An owned fleet with its assignment-relevant facts; any ship class."""
    block = _owned_fleet(index, owner, fleet_id)
    if block is None:
        return None
    return {
        "fleet_id": int(fleet_id),
        "block": block,
        "ship_class": _ship_class(block),
        "station": _is_station(block),
        "ship_ids": integer_values(block, "ships"),
        "scientist_crewed": _scientist_crewed(index, owner, block),
        "orders": _fleet_orders(block),
        "movement": movement_profile(block),
    }


def _project_identity(index, owner, project_id):
    project = _project_rows(index, owner).get(int(project_id))
    if project is None:
        return None
    project = dict(project)
    if project["type"] is None:
        country = index.numeric_map("country").get(owner) or ""
        row = next(row for row in named_sections(country, "special_project")
                   if integer_scalar(row, "id") == int(project_id))
        # Debris has no scripted type/scope. Freeze its actual carrier and
        # coordinate target instead, so reusing a local ID cannot confirm it.
        project["dynamic_scope"] = json.dumps({
            "debris": integer_scalar(row, "debris"),
            "carrier": parse_clausewitz(optional_section(row, "carrier") or ""),
            "coordinate": parse_clausewitz(optional_section(row, "coordinate") or ""),
        }, sort_keys=True, separators=(",", ":"))
    return project


def measure(action, target, owner, index):
    """Exact save-side baseline for one fleet/project assignment target.

    ``project`` stays None (instead of dropping the whole measurement) when the
    instance row is absent, so completion-or-expiry absence remains observable
    in the after state; before-state validity is enforced by candidates and
    bindings instead.
    """
    if action != ASSIGNMENT_ACTION:
        return None
    fleet_id = int(target["fleet_id"])
    project_id = int(target["special_project_id"])
    fleet = _assignment_fleet(index, owner, fleet_id)
    if fleet is None:
        return None
    project = _project_identity(index, owner, project_id)
    return {
        "fleet_id": fleet_id,
        "ship_class": fleet["ship_class"],
        "scientist_crewed": fleet["scientist_crewed"],
        "orders": fleet["orders"],
        "movement": fleet["movement"],
        "project": dict(project) if project is not None else None,
        "research_queue_positions": _project_research_positions(index, owner).get(project_id, []),
    }


def candidates(action, saved, *, limit=16, target=None, lots=1):
    """saved_department_candidates.v1 hook for ship-assigned special projects.

    Emits owned mobile fleet x owner-local project pairs. Excluded: projects
    already assigned to any owned fleet (a duplicate assignment order never
    re-offers), and projects sitting in the owned technology research queues
    (those are country-research projects, a different command family). The
    per-project ship requirement cannot be resolved without a runtime
    definition index, so it is honestly reported unresolved and the current
    Native quote filtering remains the final feasibility gate.
    """
    if action != ASSIGNMENT_ACTION or type(limit) is not int or not 1 <= limit <= 16 \
            or type(lots) is not int or lots != 1:
        raise ValueError("Unsupported player project assignment candidate request")
    wanted = validate_assignment_target(action, target) if target is not None else None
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
    countries = index.numeric_map("country")
    country = countries.get(owner)
    if not country:
        return result()

    projects = _project_rows(index, owner)
    queue_positions = _project_research_positions(index, owner)

    assigned_projects = set()
    fleets = []
    for fleet_id in sorted(owned_fleet_ids(country)):
        fleet = _assignment_fleet(index, owner, fleet_id)
        if fleet is None:
            continue
        for order in fleet["orders"]:
            if order["token"] == ASSIGNMENT_ORDER_TOKEN and order["fields"].get("special_project", "").isdecimal():
                assigned_projects.add(int(order["fields"]["special_project"]))
        if fleet["station"]:
            continue  # Station object in the fleet map, not a mobile fleet.
        if fleet["ship_class"] == "shipclass_science_ship" and not fleet["scientist_crewed"]:
            continue
        fleets.append(fleet)

    def emit(candidate_target, evidence):
        rows.append({"parameters": candidate_target, "evidence": evidence})
        return len(rows) > limit

    for fleet in fleets:
        if any(order["token"] == ASSIGNMENT_ORDER_TOKEN for order in fleet["orders"]):
            continue  # One project assignment per fleet at a time.
        for project_id in sorted(projects):
            project = projects[project_id]
            if project_id in assigned_projects:
                continue
            if queue_positions.get(project_id):
                continue  # Country-research queue project: wrong command family.
            candidate_target = {"fleet_id": fleet["fleet_id"], "special_project_id": int(project_id)}
            if wanted is not None and candidate_target != wanted:
                continue
            proof = {
                "project_type": project["type"],
                "scope_type": project["scope_type"],
                "scope_id": project["scope_id"],
                "fleet_ship_class": fleet["ship_class"],
                "scientist_crewed": fleet["scientist_crewed"],
                "ship_requirement_classification": "unresolved_no_runtime_definition_index",
                "availability_basis": "absent_from_owned_assignment_orders_and_research_queues",
                "eligibility": "owned_save_target_requires_current_native_validation",
            }
            if emit(candidate_target, proof):
                return result(True)
    return result()


def bindings(action, target, owner, index, catalog=None):
    """Exact flat-command bindings for ``collect_data_fleet_order_command``.

    Layout proven by the recovered exact-build SDK catalog (kFields186):
    ``fleet`` ref CFleet, ``galactic_object`` ref CGalacticObject, ``id`` u32,
    ``queue`` i32. The galactic_object field is deliberately NOT bound: the
    engine factory default ``0xffffffff`` is exactly the single-project
    sentinel the real UI writes (T-242/R-13), so binding anything else would
    select the wrong command mode, and binding the sentinel explicitly would
    duplicate the factory default without new information. The queue mode must
    come from the exact-build runtime catalog's
    ``player_order_queue_defaults["project"]``; an absent catalog entry refuses
    construction instead of substituting a constant.
    """
    validated = validate_assignment_target(action, target)
    fleet_id = int(validated["fleet_id"])
    project_id = int(validated["special_project_id"])
    fleet = _assignment_fleet(index, owner, fleet_id)
    if fleet is None:
        raise ValueError("Fleet is absent from the owned fleets")
    if fleet["ship_class"] == "shipclass_science_ship" and not fleet["scientist_crewed"]:
        raise ValueError("Science project assignment requires an owned scientist")
    if _project_identity(index, owner, project_id) is None:
        raise ValueError("Project is absent from the owned country's project instances")
    queue = getattr(catalog, "player_order_queue_defaults", {}).get("project")
    if type(queue) is not int:
        raise ValueError("Project click queue mode is absent from the exact-build runtime catalog")
    return (
        NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet_id),
        NativeProbeBinding(field="id", storage_kind="u32", reference_type="", value=project_id),
        NativeProbeBinding(field="queue", storage_kind="i32", reference_type="", value=queue),
    )


def basis(action, target, owner, saved, **proof):
    return {"before": measure(action, target, owner, saved.snapshot.index)}


def _new_orders(before, after):
    before_ids = {row["order_id"] for row in before["orders"] if row["order_id"] is not None}
    return [row for row in after["orders"]
            if row["order_id"] is not None and row["order_id"] not in before_ids]


def _assignment_transition(target, before, after):
    """New owned collect_data order for exactly this project, or nothing.

    Confirmation requires ALL of: a NEW order on the target fleet (order_id
    absent from the baseline, so a preexisting order never re-confirms), the
    order's serialized ``special_project`` equaling the requested owner-local
    id, and the project instance identity (type key and scope type/id) being
    unchanged between the two saves — a type/scope swap under the same local
    id never attributes. Old queued orders, foreign fleets, same-numbered
    foreign projects and completion/cancellation never confirm. ``days_left``
    is a timeout and is never read as start evidence.
    """
    project_id = int(target["special_project_id"])
    project_before = before.get("project") or {}
    project_after = after.get("project")
    if project_after is None:
        return None, None, {
            "project_absent": True,
            "absence_evidence": "completion_or_cancellation_or_expiry_indistinguishable_unconfirmed"}
    same_identity = all(project_before.get(key) == project_after.get(key)
                        for key in ("id", "type", "scope_type", "scope_id", "dynamic_scope"))
    if not same_identity or project_before.get("id") != project_id:
        return None, None, {"project_identity_changed": True}
    new_orders = [row for row in _new_orders(before, after) if row["token"] == ASSIGNMENT_ORDER_TOKEN]
    matching = [row for row in new_orders
                if row["fields"].get("special_project", "").isdecimal()
                and int(row["fields"]["special_project"]) == project_id]
    if matching:
        return True, "order_recorded", {
            "new_order_ids": [row["order_id"] for row in matching],
            "order_token_status": ORDER_SHAPE_PROVENANCE}
    return None, None, {}


def read_effect(action, target, owner, save, posted):
    """effect_reader hook: a new exact assignment order, nothing looser."""
    validated = validate_assignment_target(action, target)
    before = (posted.get("department_effect_basis") or {}).get("before")
    after = measure(action, validated, owner, WorldStateIndex(save["gamestate"])) if before is not None else None
    post_date, save_date = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage, detail = None, None, {}
    if before is not None and after is not None and post_date and save_date and save_date >= post_date:
        verdict, stage, detail = _assignment_transition(validated, before, after)
        # A later date alone cannot distinguish consumed/completed orders from cancellation.
        # Preserve the transition's explicit three-valued result.
    reason = {True: "department_effect_observed", False: "later_save_refutes_department_effect",
              None: "department_effect_remains_unconfirmed"}[verdict]
    evidence = _evidence(save, posted, validated, {"before": before, "after": after, **detail}, verdict, reason)
    if stage:
        evidence["effect_stage"] = stage
    return evidence
