"""Exact-planet branches of existing survey/station operations.

Omitted planet_id delegates to the existing system implementation, including
its original target dictionary, bindings, pricing and receipt.
"""
from __future__ import annotations

from typing import Annotated, Literal
from pydantic import ConfigDict, Field, model_validator
from iag.core.contracts import FrozenContract
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.department_action_facts import owned_department_fleet, marked_killed, record_id
from iag.stellaris.state.expansion_order_facts import (
    staffed_science_fleet, surveyed_by, surveyed_planet_ids,
    system_bodies,
)
from iag.stellaris.state.fleet_profiles import (
    direct_bare_scalar, integer_scalar, integer_values, optional_section, owned_fleet_ids,
)
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
STATIONS = {
    "build_mining_station": "shipclass_mining_station",
    "build_research_station": "shipclass_research_station",
    "build_observation_station": "shipclass_observation_station",
}
ACTIONS = frozenset((*STATIONS, "survey_system"))


class PlayerParameterBranchesTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    fleet_id: Ref
    system_id: Ref
    planet_id: Ref | None = None
    queue: Literal["replace", "first", "last"] | None = None

    @model_validator(mode="after")
    def queue_is_planet_branch(self):
        if self.planet_id is None and self.queue is not None:
            raise ValueError("Queue selection belongs to the exact planet branch")
        return self

    def model_dump(self, **kwargs):
        # Preserve the established omitted-target identity/fingerprint shape.
        kwargs.setdefault("exclude_none", True)
        return super().model_dump(**kwargs)


class PlayerParameterObservationTargetT378(PlayerParameterBranchesTargetT378):
    planet_id: Ref


def target_data(action, target):
    model = (PlayerParameterObservationTargetT378 if action == "build_observation_station"
             else PlayerParameterBranchesTargetT378)
    if action not in ACTIONS:
        raise ValueError("player_parameter_branch_action_unsupported")
    return model.model_validate(target).model_dump(mode="json")


def exact(target):
    return target.get("planet_id") is not None


def parameters(action):
    return (
        NativeRuntimeParameter(name="fleet_id", parameter_type="uint32", required=True,
                               minimum=0, maximum=0xFFFFFFFE, description="fleet_id"),
        NativeRuntimeParameter(name="system_id", parameter_type="uint32", required=True,
                               minimum=0, maximum=0xFFFFFFFE, description="system_id"),
        NativeRuntimeParameter(name="planet_id", parameter_type="uint32",
                               required=action == "build_observation_station",
                               minimum=0, maximum=0xFFFFFFFE, description="Optional exact planet holder"),
        NativeRuntimeParameter(name="queue", parameter_type="string", required=False,
                               maximum_length=16, description="Exact planet: replace, first or last"),
    )


def _occupied(index, planet, station_class, owner=None):
    tables = index.optional_numeric_map("fleet")
    allowed = (tables if owner is None else owned_fleet_ids(index.numeric_map("country").get(owner) or ""))
    result = []
    ships = index.optional_numeric_map("ships")
    for identity in allowed:
        raw = tables.get(identity)
        if (not raw or marked_killed(raw) or direct_bare_scalar(raw, "ship_class") != station_class
                or (owner is not None and not owned_department_fleet(index, owner, identity))):
            continue
        orbit = optional_section(optional_section(raw, "movement_manager"), "orbit")
        if integer_scalar(optional_section(orbit, "orbitable"), "planet") != planet:
            continue
        members = integer_values(raw, "ships")
        if members and all(ships.get(s) and not marked_killed(ships[s])
                           and integer_scalar(ships[s], "fleet") == identity for s in members):
            result.append({"fleet_id": identity, "ship_ids": sorted(members)})
    return sorted(result, key=lambda r: r["fleet_id"])


def active_station_order_targets(index, owner):
    """Retained T375 current/sub-order reservation rule, in this additive module."""
    result = set()

    def visit(rows):
        for key, value in rows:
            if not isinstance(value, list):
                continue
            if key == "build_orbital_station_order":
                holder = dict(dict(value).get("deposit_holder", ()))
                identity = holder.get("id")
                if holder.get("type") == "0" and (identity := record_id(identity)) is not None:
                    result.add(identity)
            visit(value)
    for fleet in owned_fleet_ids(index.numeric_map("country").get(owner) or ""):
        raw = owned_department_fleet(index, owner, fleet)
        if raw:
            visit(parse_clausewitz(optional_section(raw, "current_order")))
    return result


def point_evidence(action, saved, target):
    index, owner = saved.snapshot.index, saved.actor
    fleet_id, system, planet = (target[k] for k in ("fleet_id", "system_id", "planet_id"))
    raw = owned_department_fleet(index, owner, fleet_id)
    fleet = next((r for r in saved.fleets if r["fleet_id"] == fleet_id), None)
    scopes = saved.expansion_orders
    system_row = scopes.systems.get(system)
    body = index.planets().get(planet)
    if (not raw or not fleet or system_row is None or not body or marked_killed(body)
            or planet not in system_bodies(index, system)):
        return None
    expected_class = "shipclass_science_ship" if action == "survey_system" else "shipclass_constructor"
    if direct_bare_scalar(raw, "ship_class") != expected_class:
        return None
    if action == "survey_system":
        if not staffed_science_fleet(index, owner, fleet) or scopes.has_surveyed(planet, body):
            return None
        return {"required_planet_ids": [planet], "current_native_validation_required": True,
                "target_scope": "exact_planet"}
    if (system_row.get("owned_by_owner") is not True
            or not scopes.has_surveyed(planet, body)
            or planet in active_station_order_targets(index, owner)
            or integer_scalar(body, "shipclass_orbital_station") not in (None, 0xFFFFFFFF)):
        return None
    station = STATIONS[action]
    if action == "build_observation_station":
        target_owner = integer_scalar(body, "owner")
        country = index.numeric_map("country").get(target_owner) or ""
        if dict(parse_clausewitz(country)).get("type") != "primitive":
            return None
        point = {"planet_id": planet, "primitive_country_id": target_owner}
    else:
        selection = scopes.targets(action, station, system_row)
        point = next((p for p in (selection or {}).get("eligible_planets", ())
                      if p["planet_id"] == planet), None)
        if point is None:
            return None
    return {"eligible_planets": [point], "target_deposit_count": 1,
            "target_scope": "exact_planet", "station_class": station,
            "deposit_holder": {"type": "planet", "id": planet},
            "total_cost": None, "total_cost_status": "unknown",
            "current_native_validation_required": True}


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None,
               where=None, resource_key=None):
    from .candidate_filters import SCAN_ROW_CAP, validate_where
    from types import SimpleNamespace
    model = (PlayerParameterObservationTargetT378 if action == "build_observation_station"
             else PlayerParameterBranchesTargetT378)
    if action not in ACTIONS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("exact_planet_candidate_request_unsupported")
    where = validate_where(SimpleNamespace(target_model=model), where)
    where = dict(where or {})
    if target is not None:
        target = target_data(action, target)
    if (action != "build_observation_station" and not exact(target or where)
            and "queue" not in where):
        # The legacy reader returns the exact existing omitted-target shape.
        if resource_key is not None:
            raise ValueError("system_expansion_resource_filter_unsupported")
        from iag.rules.saved_department_actions import LIMIT
        return saved.query(action, limit=min(limit, LIMIT), target=target, lots=lots,
                           definition_key=definition_key)
    if lots != 1 or definition_key is not None or resource_key is not None:
        raise ValueError("exact_planet_candidate_request_unsupported")
    rows = []
    if saved.same_version:
        if target:
            probes = [target]
        else:
            probes = (
                target_data(action, {"fleet_id": f["fleet_id"], "system_id": system,
                                     "planet_id": planet,
                                     **({"queue": where["queue"]} if "queue" in where else {})})
                for f in saved.fleets
                if f.get("ship_class") == ("shipclass_science_ship" if action == "survey_system"
                                           else "shipclass_constructor")
                for system in sorted(saved.expansion_orders.systems)
                if action == "survey_system" or saved.expansion_orders.systems[system].get("owned_by_owner") is True
                for planet in system_bodies(saved.snapshot.index, system)
                if all(v == {"fleet_id": f["fleet_id"], "system_id": system,
                             "planet_id": planet}.get(k) for k, v in where.items() if k != "queue")
            )
        for probe in probes:
            if any(probe.get(k) != v for k, v in where.items()):
                continue
            evidence = point_evidence(action, saved, probe)
            if evidence is not None:
                rows.append({"parameters": probe, "evidence": evidence})
                if len(rows) > limit:
                    break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    target = target_data(action, target)
    from .department_actions import windows_expansion_bindings
    if not exact(target):
        return windows_expansion_bindings(action, target, catalog.station_classes if catalog else {})
    planet, fleet = target["planet_id"], target["fleet_id"]
    if not owned_department_fleet(index, owner, fleet) or planet not in system_bodies(index, target["system_id"]):
        raise ValueError("exact_planet_owned_source_or_system_relationship_missing")
    queue = target.get("queue", "replace")
    result = [
        NativeProbeBinding(field="fleet", storage_kind="ref", reference_type="CFleet", value=fleet),
        NativeProbeBinding(field="queue", storage_kind="bool", reference_type="", value=int(queue != "replace")),
        NativeProbeBinding(field="queue_to_front", storage_kind="bool", reference_type="", value=int(queue == "first")),
    ]
    if action in STATIONS:
        value = (catalog.station_classes if catalog else {}).get(STATIONS[action])
        if type(value) is not int or not 0 <= value < 256:
            raise ValueError("Selected SDK does not resolve the requested station class")
        result.append(NativeProbeBinding(field="class", storage_kind="u8", reference_type="", value=value))
    # The special binding is last in both the request and Native evidence.
    # Populate the factory-owned holder while retaining galactic_object's null
    # factory default exactly as the player producer.
    result.append(NativeProbeBinding(field="deposit_holder", storage_kind="ref",
                                    reference_type="CPlanet", value=planet))
    return tuple(result)


def _point_orders(raw, token, planet, station):
    result = []

    def visit(rows):
        for key, value in rows:
            if not isinstance(value, list):
                continue
            if key == token:
                row = dict(value)
                holder = dict(row.get("deposit_holder", []))
                serial = row.get("order_id")
                if (holder == {"type": "0", "id": str(planet)}
                        and row.get("class") == station and isinstance(serial, str) and serial.isdecimal()):
                    result.append({"planet_id": planet, "order_id": int(serial)})
            visit(value)
    for key, value in parse_clausewitz(raw):
        if key in ("current_order", "order") and isinstance(value, list):
            visit(value)
    return result


def measure(action, target, owner, index):
    raw = owned_department_fleet(index, owner, target["fleet_id"])
    planet = target["planet_id"]
    body = index.planets().get(planet)
    if not raw or not body or marked_killed(body) or planet not in system_bodies(index, target["system_id"]):
        return None
    station = STATIONS.get(action)
    token = "survey_planet_order" if station is None else "build_orbital_station_order"
    completed = (planet in surveyed_planet_ids(index, owner) or surveyed_by(body, owner)
                 if station is None else _occupied(index, planet, station, owner))
    return {"planet_id": planet, "orders": _point_orders(raw, token, planet, station), "completed": completed}


def basis(action, target, owner, saved, **proof):
    target = target_data(action, target)
    if not exact(target):
        from .product_hooks import department_basis
        return department_basis(action, target, owner, saved, **proof)
    if point_evidence(action, saved, target) is None:
        raise ValueError("exact_planet_effect_basis_not_current")
    return {**proof, "schema": "ogas.exact_planet_effect.t378.v1", "owner": owner,
            "target": target, "save_sha256": saved.visible["snapshot_id"],
            "before": measure(action, target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    target = target_data(action, target)
    if not exact(target):
        from .department_save_effects import read_department_effect
        return read_department_effect(action, target, owner, save, posted)
    from .save_reconciliation import _evidence
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified, stage = None, None
    if (proof.get("target") == target and proof.get("owner") == owner and before is not None
            and after is not None and all(dates) and dates[1] >= dates[0]):
        previous_orders = {r["order_id"] for r in before["orders"]}
        if any(r["order_id"] not in previous_orders for r in after["orders"]):
            verified, stage = True, "order_recorded"
        if action == "survey_system" and not before["completed"] and after["completed"]:
            verified, stage = True, "survey_completed"
        elif action in STATIONS:
            previous = {r["fleet_id"] for r in before["completed"]}
            if any(r["fleet_id"] not in previous for r in after["completed"]):
                verified, stage = True, "station_built"
    evidence = _evidence(save, posted, target, {"before": before, "after": after}, verified,
                         "exact_planet_effect_observed" if verified else "exact_planet_effect_unconfirmed")
    if stage:
        evidence["effect_stage"] = stage
    return evidence


def quote_data(validation):
    total = validation.native_cost_check
    if total is None:
        return {"price": None, "price_native_fixed": None, "price_scale": 100000,
                "price_status": "unknown", "price_target_count": 1,
                "price_basis": "exact_current_engine_total_unavailable"}
    return {"price": {key: value / 100000 for key, value in total.items()},
            "price_native_fixed": total, "price_scale": 100000, "price_target_count": 1,
            "price_status": "current_engine_total",
            "price_basis": "exact_populated_command_current_engine_total"}


def identity_tool(action, target, tool):
    """Old system requests retain their old two-parameter tool fingerprint."""
    result = tool.model_dump(mode="json")
    if action in ACTIONS and not exact(target):
        result["parameters"] = [p for p in result["parameters"] if p["name"] in ("fleet_id", "system_id")]
    if action == "prioritize_job" and "enabled" not in target:
        result["parameters"] = [p for p in result["parameters"] if p["name"] in ("colony_id", "job_type")]
    return result
