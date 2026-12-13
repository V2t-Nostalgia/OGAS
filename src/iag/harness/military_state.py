"""Authorized military strategic projection and pinned read-only state bindings.

No save traversal, live Native access, execution or scientific Python runtime.
Query operators are shared with the existing economic state query engine.
"""

from __future__ import annotations

import json
import threading
from collections import deque
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from pydantic import Field

from iag.harness.contracts import AgentRole, ToolDefinition
from iag.harness.economic_query import (
    EconomicStateQueryProvider,
    Query,
    QueryModel,
    Window,
)
from iag.harness.query_output import MILITARY_CATALOG, MILITARY_QUERY
from iag.harness.semantic_presentation import SemanticPresentation

QUERY = MILITARY_QUERY
DESCRIBE = MILITARY_CATALOG
PATH = "fleet_operations__inspect_known_hyperlane_paths"
COMPUTE = "fleet_operations__run_scientific_python"
EXCLUDED_CLASSES = frozenset({"shipclass_mining_station", "shipclass_research_station"})
RuntimeVariable = Literal[
    "$GALAXY_SYSTEMS",
    "$GALAXY_GRAPH",
    "$MILITARY_FLEETS",
    "$STRATEGIC_ASSETS",
    "$MILITARY_CONTACTS",
    "$MILITARY_OPERATIONS",
    "$MILITARY_LOGISTICS",
]
VARIABLES = dict(
    zip(
        RuntimeVariable.__args__,
        (
            "military.systems",
            "military.connections",
            "military.fleets",
            "military.assets",
            "military.contacts",
            "military.operations",
            "military.logistics",
        ),
        strict=True,
    )
)

RUNTIME_PROTOCOL = (
    "Runtime environment reference contract (fixed names, never interpolated): "
    "$GALAXY_SYSTEMS contains all authorized known systems, positions, ownership and geography; "
    "$GALAXY_GRAPH contains their recorded connections, direction and known passage evidence; "
    "$MILITARY_FLEETS contains authorized mobile forces and operational details; "
    "$STRATEGIC_ASSETS contains typed starbases, shipyards and logistics details; "
    "$MILITARY_CONTACTS contains authorized military contacts; "
    "$MILITARY_OPERATIONS contains recorded execution and effect feedback. "
    "$MILITARY_LOGISTICS contains saved resource stockpiles, fleet templates, owned full design blueprints, "
    "source-backed component definitions, own armies and planet army settings. Filter kind and select "
    "details: ship_design, ship_component, army, planet_army_settings, fleet_navigation, "
    "visible_bypass, orbit_target, default_fleet_automation or family_observation_status. "
    "Component technology evidence is not current Native eligibility. "
    "These are symbolic read-only OGAS references, not environment variables on the host, Python "
    "globals, string templates or embedded data. The Runtime resolves them against the binding "
    "in the current runtime_state manifest. Pass that binding and a variable name to "
    "fleet_operations__query_runtime_state with select/where/order_by/aggregate/window; "
    "fleet_operations__describe_state_variables describes fields for a variable. "
    "The names and tool schemas stay fixed when state changes; the binding changes instead. "
    "A query cannot select another country, world, snapshot, role or live time. Stale or foreign "
    "bindings are rejected, not silently rebound. All HIMA participants in one cycle use the same "
    "binding but reason independently. Missing evidence remains unknown. Mining/research station "
    "records are outside this workspace, including through indirect queries. Native navigation "
    "and action checks are separately sourced evidence; this saved-state environment does not "
    "establish current Native validity. No query can submit an action."
)

STRATEGIC_POLICY = (
    "Military strategic assessment: inherit empire-level outcomes; choose operations independently. "
    "Prioritize strategic geography, available combat forces, substantial defenses, shipyards, "
    "Juggernaut capabilities when evidenced, and logistics. Ordinary outposts normally express "
    "system ownership, not independent attack objectives; geographic importance may justify an exception. "
    "Mining and research stations are native-managed infrastructure, excluded from this military workspace. "
    "The complete authorized known map is retained, including isolated systems. Derived hyperlane "
    "articulation points are geographic hints, not guaranteed FTL chokepoints. Unknown ownership, "
    "controller, passage or hostile power remains unknown. Known topology is not current fleet passage "
    "permission. An existing movement destination does not establish its ownership. Use readiness "
    "summary counts before making fleet-wide claims; a durability deficit does not itself require docking. "
    "Use native navigation for fleet-specific access and travel-time estimates; compare "
    "automatic routes and deliberate active FTL without inventing cooldown, risk or combat effects. "
    "Before describing a gateway, onward route or multi-hop reconnaissance rationale, call "
    "fleet_operations__inspect_known_hyperlane_paths. Batch pairs alongside your Native queries. "
    "Use its path and direct neighbors exactly. Without that query, limit the reason to the proposed "
    "move and observed fleet/offer facts. A known route and an idle science ship give no exploration permission. "
    "Keep the player-facing reason to verified facts that materially explain your choice. "
    "A short route rationale can quote the checked sequence instead of retelling the graph. "
    "For a claimed step toward a frontier system, compare the checked paths from both the current "
    "system and the proposed destination. A leaf can only send the fleet back along its sole edge. "
    "Unobserved sensor coverage and response speed are unknown. "
    "Query fixed military.* variables from the pinned binding when operational detail is needed. "
    "The binding is a tool-resolved read-only reference, not an OS variable or implicit Python object. "
    "Monty may compose these queries and compute; it cannot refresh or mutate this state. "
    "All HIMA participants share facts, not peer analysis. Dispatch is not verified arrival. "
    + RUNTIME_PROTOCOL
)


def rows(value):
    return [r for r in value if isinstance(r, dict)] if isinstance(value, list) else []


def obj(value):
    return value if isinstance(value, dict) else {}


def infrastructure(value):
    evidence = obj(value.get("ship_size_evidence"))
    ship_class = value.get("ship_class")
    return (isinstance(ship_class, str) and ship_class in EXCLUDED_CLASSES) or (
        evidence.get("complete") is True
        and bool(evidence.get("sizes"))
        and set(evidence["sizes"]) <= {"mining_station", "research_station"}
    )


def pick(value, keys):
    return {k: deepcopy(value.get(k)) for k in keys}


def table(records, columns):
    return {"columns": columns, "rows": [[r.get(k) for k in columns] for r in records]}


def articulation_points(nodes, edges):
    """Iterative Tarjan over the known undirected hyperlane graph only."""
    adjacency = {node: set() for node in nodes}
    for a, b in edges:
        adjacency[a].add(b)
        adjacency[b].add(a)
    order, low, parents, children, result = {}, {}, {}, {}, set()
    for root in sorted(nodes):
        if root in order:
            continue
        order[root] = low[root] = len(order)
        children[root] = 0
        stack = [(root, iter(sorted(adjacency[root])))]
        while stack:
            node, neighbors = stack[-1]
            adjacent = next(neighbors, None)
            if adjacent is None:
                stack.pop()
                parent = parents.get(node)
                if parent is not None:
                    low[parent] = min(low[parent], low[node])
                    if parent in parents and low[node] >= order[parent]:
                        result.add(parent)
                elif children[node] > 1:
                    result.add(node)
            elif adjacent not in order:
                parents[adjacent] = node
                children[node] += 1
                children[adjacent] = 0
                order[adjacent] = low[adjacent] = len(order)
                stack.append((adjacent, iter(sorted(adjacency[adjacent]))))
            elif adjacent != parents.get(node):
                low[node] = min(low[node], order[adjacent])
    return result


def military_tables(domain, country_id, feedback=None):
    """Project only the already-authorized observation, never the raw save index."""
    known = {r["system_id"]: r for r in rows(domain.get("systems")) if "system_id" in r}
    directed = {
        (s, t)
        for s, r in known.items()
        for t in r.get("hyperlane_neighbors", [])
        if t in known
    }
    symmetric = {tuple(sorted((s, t))) for s, t in directed if (t, s) in directed}
    articulation = articulation_points(known, symmetric)
    connections = [
        {
            "source": s,
            "target": t,
            "kind": "hyperlane",
            "direction": "both",
            "passage": None,
            "estimated_days": None,
            "conditions": None,
        }
        for s, t in sorted(symmetric)
    ]
    connections += [
        {
            "source": s,
            "target": t,
            "kind": "hyperlane",
            "direction": "forward",
            "passage": None,
            "estimated_days": None,
            "conditions": None,
        }
        for s, t in sorted(directed)
        if (t, s) not in directed
    ]
    # Special edges must already be authorized evidence; never infer cliques from names.
    for edge in rows(domain.get("connections")):
        if edge.get("source") in known and edge.get("target") in known:
            connections.append(
                pick(
                    edge,
                    (
                        "source",
                        "target",
                        "kind",
                        "direction",
                        "passage",
                        "estimated_days",
                        "conditions",
                    ),
                )
            )
    systems = []
    for key, r in sorted(known.items()):
        owned = r.get("owned_by_owner")
        systems.append(
            {
                "system_id": key,
                "name": r.get("display_name") or r.get("display_name_hint") or r.get("name_key"),
                "name_key": r.get("name_key"),
                "x": obj(r.get("galactic_position")).get("x"),
                "y": obj(r.get("galactic_position")).get("y"),
                "ownership": r.get("ownership_status")
                or ("owned" if owned is True else "unknown"),
                "owner_country_id": str(r["owner_country_id"])
                if r.get("owner_country_id") is not None
                else str(country_id)
                if owned is True
                else None,
                "controller_country_id": str(r["controller_country_id"])
                if r.get("controller_country_id") is not None
                else None,
                "relation": r.get("relation"),
                "passage": r.get("passage"),
                "owned_planet_ids": deepcopy(r.get("owned_colony_ids", [])),
                "geography": "known_hyperlane_articulation"
                if key in articulation
                else None,
            }
        )
    fleets = [deepcopy(r) for r in rows(domain.get("fleets")) if not infrastructure(r)]
    fleet_map = {r.get("fleet_id"): r for r in fleets}
    bases = rows(domain.get("owned_starbases"))
    station_fleets = {
        r.get("station_fleet_id")
        for r in bases
        if r.get("station_fleet_id") is not None
    }
    yards = {r.get("starbase_index"): r for r in rows(domain.get("shipyards"))}
    combat = [
        r.get("military_power")
        for r in fleets
        if r.get("ship_class") == "shipclass_military"
        and r.get("fleet_id") not in station_fleets
        and isinstance(r.get("military_power"), (float, int))
    ]
    threshold = max(combat) * 0.1 if combat else None
    assets = []
    for base in bases:
        fleet = fleet_map.get(base.get("station_fleet_id"), {})
        yard = yards.get(base.get("starbase_index"), {})
        power = fleet.get("military_power")
        reasons = []
        if base.get("level") and base["level"] != "starbase_level_outpost":
            reasons.append("upgraded_starbase")
        if yard.get("shipyard_count", 0) > 0:
            reasons.append("verified_shipyard_modules")
        if base.get("system_id") in articulation:
            reasons.append("known_hyperlane_articulation")
        if (
            threshold is not None
            and isinstance(power, (float, int))
            and power >= threshold
        ):
            reasons.append("power_at_least_tenth_of_strongest_mobile_combat_fleet")
        assets.append(
            {
                **deepcopy(base),
                "fleet_id": base.get("station_fleet_id"),
                "military_power": power,
                "shipyard_count": yard.get("shipyard_count"),
                "queue_length": yard.get("queue_length"),
                "queue": deepcopy(yard),
                "importance": reasons,
            }
        )
    # Older authorized snapshots may lack typed station associations. Preserve
    # their evidenced shipyards and station forces without inventing a Ship/Fleet join.
    mapped = {r.get("starbase_index") for r in assets}
    for key, yard in yards.items():
        if key not in mapped:
            assets.append(
                {
                    **deepcopy(yard),
                    "importance": ["verified_shipyard_modules"],
                    "fleet_id": None,
                }
            )
    mobile = [
        r
        for r in fleets
        if r.get("fleet_id") not in station_fleets
        and r.get("ship_class") != "shipclass_starbase"
    ]
    if not bases:
        for fleet in fleets:
            if fleet.get("ship_class") == "shipclass_starbase":
                assets.append(
                    {
                        "fleet_id": fleet.get("fleet_id"),
                        "system_id": obj(fleet.get("movement")).get(
                            "current_system_id"
                        ),
                        "military_power": fleet.get("military_power"),
                        "importance": ["station_identity_detail_unavailable"],
                    }
                )
    # Juggernauts are kept with the mobile forces. Capabilities only come from
    # recorded class/design fields, never a display-name substring.
    for fleet in mobile:
        fleet["system_id"] = obj(fleet.get("movement")).get("current_system_id")
        fleet["name"] = fleet.get("display_name") or fleet.get("display_name_hint") or fleet.get("name_key")
        fleet["hull_sizes"] = deepcopy(
            obj(fleet.get("ship_size_evidence")).get("sizes")
        )
        fleet["hull_sizes_complete"] = obj(fleet.get("ship_size_evidence")).get(
            "complete"
        )
    contacts = [
        deepcopy(r)
        for k in ("hostile_targets", "blocked_hostile_targets")
        for r in rows(domain.get(k))
        if not infrastructure(r)
    ]
    excluded_ids = {
        r.get("fleet_id") for r in rows(domain.get("fleets")) if infrastructure(r)
    }
    logistics = [
        {
            "kind": "stockpile",
            "resource": resource,
            "amount": amount,
            "fleet_id": None,
            "details": None,
        }
        for resource, amount in obj(domain.get("country_stockpile")).items()
    ]
    logistics += [
        {
            "kind": "fleet_template",
            "resource": None,
            "amount": None,
            "fleet_id": r.get("fleet_id"),
            "details": deepcopy(r),
        }
        for r in rows(domain.get("fleet_templates"))
        if r.get("fleet_id") not in excluded_ids
    ]
    if isinstance(domain.get("player_ship_design_ids"), list):
        logistics.append(
            {
                "kind": "design_catalog",
                "resource": None,
                "amount": None,
                "fleet_id": None,
                "details": {"design_ids": deepcopy(domain["player_ship_design_ids"])},
            }
        )
    families = obj(domain.get("player_action_observations"))
    design_facts, army_facts = obj(families.get("ship_designs")), obj(families.get("armies"))
    navigation = obj(families.get("navigation"))
    for kind, records in (
        ("ship_design", design_facts.get("designs")),
        ("ship_component", design_facts.get("components")),
        ("army", army_facts.get("armies")),
        ("planet_army_settings", army_facts.get("planet_army_settings")),
        ("fleet_navigation", navigation.get("fleets")),
        ("visible_bypass", navigation.get("bypasses")),
        ("orbit_target", navigation.get("planets")),
        ("default_fleet_automation", navigation.get("default_fleet_automation")),
    ):
        logistics.extend({"kind": kind, "resource": None, "amount": None,
                          "fleet_id": None, "details": deepcopy(record)}
                         for record in rows(records))
    if families:
        logistics.append({"kind": "family_observation_status", "resource": None,
                          "amount": None, "fleet_id": None, "details": {
                              "ship_designs": design_facts.get("status"),
                              "components": design_facts.get("component_catalog_status"),
                              "armies": army_facts.get("status"),
                              "navigation": navigation.get("source"),
                              "navigation_truncated": navigation.get("truncated"),
                          }})
    return {
        "military.systems": systems,
        "military.connections": connections,
        "military.fleets": mobile,
        "military.assets": assets,
        "military.contacts": contacts,
        "military.operations": [
            {**deepcopy(r), "fleet_id": obj(r.get("arrival")).get("fleet_id")}
            for r in rows(obj(feedback).get("actions"))
        ],
        "military.logistics": logistics,
    }, threshold


def _fleet_sources(domain):
    """Share identical field dates across fleets without losing a single attribution."""
    by_source = {}
    for ident, fields in domain.get("fact_sources", {}).items():
        signature = tuple(
            (field, proof.get("source"), proof.get("game_date"))
            for field, proof in sorted(fields.items())
        )
        by_source.setdefault(signature, []).append(ident)
    individual, shared = {}, []
    for signature, ids in by_source.items():
        fields = {field: {"source": source, "game_date": date} for field, source, date in signature}
        if len(ids) == 1:
            individual[ids[0]] = fields
        else:
            shared.append({"fleet_ids": ids, "fields": fields})
    return {"fleet_fields": individual, **({"fleet_field_groups": shared} if shared else {})}


def strategic_view(domain, country_id, feedback=None):
    tables, threshold = military_tables(domain, country_id, feedback)
    return {
        "schema": "military_strategic_view.v1",
        **({"observation_sources": {
            "runtime_status": domain["runtime_observation"].get("status"),
            "runtime_reason": domain["runtime_observation"].get("reason"),
            "runtime_game_date": domain["runtime_observation"].get("frame", {}).get("game_date"),
            "saved_game_date": domain["runtime_observation"].get("saved_source", {}).get("game_date"),
            **_fleet_sources(domain),
        }} if "runtime_observation" in domain else {}),
        **{key: deepcopy(domain[key]) for key in ("leader_roster", "owned_colony_links", "galactic_halls", "arkship_halls", "cultural_envoys") if key in domain},
        "systems": table(
            tables["military.systems"],
            [
                "system_id",
                "name",
                "x",
                "y",
                "ownership",
                "owner_country_id",
                "controller_country_id",
                "relation",
                "passage",
                "owned_planet_ids",
                "geography",
                "name_key",
            ],
        ),
        "connections": table(
            tables["military.connections"],
            [
                "source",
                "target",
                "kind",
                "direction",
                "passage",
                "estimated_days",
                "conditions",
            ],
        ),
        "forces": table(
            tables["military.fleets"],
            [
                "fleet_id",
                "name",
                "ship_class",
                "hull_sizes",
                "hull_sizes_complete",
                "system_id",
                "ship_count",
                "military_power",
                "player_controllable",
                "mobile",
                "needs_repair",
                "in_combat_with",
                "movement",
                "name_key",
            ],
        ),
        "strategic_assets": table(
            [r for r in tables["military.assets"] if r.get("importance")],
            [
                "starbase_index",
                "fleet_id",
                "system_id",
                "level",
                "military_power",
                "shipyard_count",
                "queue_length",
                "importance",
            ],
        ),
        "contacts": table(
            tables["military.contacts"],
            [
                "fleet_id",
                "owner_country_id",
                "system_id",
                "ship_class",
                "ship_count",
                "military_power",
                "current_sensor_contact",
                "active_war_target",
                "target_visibility",
            ],
        ),
        "active_war_opponent_country_ids": deepcopy(
            domain.get("active_war_opponent_country_ids")
        ),
        "active_war_ids": deepcopy(domain.get("active_war_ids")),
        "resource_stockpiles": deepcopy(domain.get("country_stockpile")),
        "readiness": {
            "mobile_fleets": len(tables["military.fleets"]),
            "durability_deficit_fleet_ids": [
                r["fleet_id"]
                for r in tables["military.fleets"]
                if r.get("needs_repair") is True
            ],
            "durability_unrecorded_fleet_ids": [
                r["fleet_id"]
                for r in tables["military.fleets"]
                if r.get("needs_repair") is None
            ],
            "engaged_fleet_ids": [
                r["fleet_id"]
                for r in tables["military.fleets"]
                if r.get("in_combat_with")
            ],
            "combat_unrecorded_fleet_ids": [
                r["fleet_id"]
                for r in tables["military.fleets"]
                if r.get("in_combat_with") is None
            ],
        },
        "attack_target_summary": deepcopy(domain.get("attack_target_summary")),
        "coverage": {
            "known_systems": len(tables["military.systems"]),
            "map_truncated": False,
            "special_connections": "only explicitly supplied authorized edges; full special topology not established",
            "station_associations": "typed"
            if "owned_starbases" in domain
            else "unavailable_in_observation",
        },
        "definitions": {
            "null": "unknown or unrecorded, never zero/neutral/free passage",
            "position": "saved galactic coordinate units; not travel time",
            "power": "saved military power; not predicted battle outcome",
            "ownership": "current recorded asset ownership; controller and diplomatic relation are separate",
            "geography": "derived from the complete authorized known reciprocal hyperlane graph, not the full FTL graph",
            "asset_power_threshold": threshold,
            "asset_power_threshold_basis": "presentation heuristic: 0.1 times strongest recorded mobile combat power; not a game rule",
            "shipyard_count": "recorded installed shipyard modules; not throughput or repair rate",
            "needs_repair": "Existing extractor flag: at least one observed hull/armor/shield layer has mean below 100 percent. Includes depleted shields; does not prove a docking requirement. Query durability_summary for the layers.",
            "resource_stockpiles": "Saved resource-unit inventory at snapshot date, not monthly flow or committed budget",
        },
    }


def _excluded_id(value, excluded_ids):
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        value = int(value)
    return type(value) is int and value in excluded_ids


def sanitize(value, country_id, excluded_ids=frozenset(), allowed_domains=None):
    """Prevent raw military state/installation records re-entering handoffs."""
    if isinstance(value, list):
        return [
            sanitize(r, country_id, excluded_ids, allowed_domains)
            for r in value
            if not (
                isinstance(r, dict)
                and (
                    infrastructure(r)
                    or _excluded_id(r.get("fleet_id"), excluded_ids)
                    or _excluded_id(
                        obj(r.get("parameters")).get("fleet_id"), excluded_ids
                    )
                )
            )
        ]
    if isinstance(value, str):
        return sanitize_text(value, country_id, allowed_domains, excluded_ids)
    if not isinstance(value, dict):
        return value
    if infrastructure(value) or _excluded_id(value.get("fleet_id"), excluded_ids):
        return {"omitted": "native_managed_infrastructure"}
    if value.get("schema") == "iag.stellaris_fleet_state.v1" or (
        isinstance(value.get("fleets"), list) and isinstance(value.get("systems"), list)
    ):
        return strategic_view(value, country_id)
    return {
        k: sanitize(
            {name: data for name, data in v.items() if name in allowed_domains}
            if k == "domains" and isinstance(v, dict) and allowed_domains is not None
            else v,
            country_id,
            excluded_ids,
            allowed_domains,
        )
        for k, v in value.items()
        if k not in {"native_availability", "callable_capabilities"}
    }


def sanitize_text(text, country_id, allowed_domains=None, excluded_ids=frozenset()):
    """Sanitize embedded JSON in historical summaries and evidence handoffs."""
    decoder = json.JSONDecoder()
    output, start = [], 0
    while start < len(text):
        next_object = min(
            (p for p in (text.find("{", start), text.find("[", start)) if p >= 0),
            default=-1,
        )
        if next_object < 0:
            output.append(text[start:])
            break
        output.append(text[start:next_object])
        try:
            data, end = decoder.raw_decode(text, next_object)
        except ValueError:
            output.append(text[next_object])
            start = next_object + 1
            continue
        output.append(
            json.dumps(
                sanitize(data, country_id, excluded_ids, allowed_domains),
                ensure_ascii=False,
                separators=(",", ":"),
            )
        )
        start = end
    return "".join(output)


class MilitaryBinding:
    """One HIMA cycle's pinned facts; participants cannot write this workspace."""

    def __init__(self, observation, feedback=None, store=None):
        self.evidence_lock = threading.Lock()
        self.observation = observation.model_copy(deep=True)
        self.raw = deepcopy(obj(obj(observation.state.get("domains")).get("military")))
        self.tables, _ = military_tables(self.raw, observation.country_id, feedback)
        self.feedback_present = isinstance(feedback, dict) and isinstance(
            feedback.get("actions"), list
        )
        self.feedback_complete = (
            self.feedback_present and feedback.get("older_intents_omitted") is False
        )
        self.view = strategic_view(self.raw, observation.country_id, feedback)
        self.scope = {
            "session_id": observation.session_id,
            "country_id": observation.country_id,
            "role": "military",
            "snapshot_id": observation.snapshot_id,
            "world_id": observation.world_id,
            "timeline": observation.timeline,
            "session_epoch": observation.session_epoch,
            "source_revision": observation.source_revision,
            "rules_revision": observation.rules_revision,
            "visibility": deepcopy(observation.visibility),
            "projection": "military_strategic_view.v1",
        }
        self.presentation = SemanticPresentation(
            scope=self.scope, actions=set(), store=store
        )
        self.ref = f"S{self.presentation.serial}"
        self.evidence_ref = self.presentation._record(
            {"scope": self.scope, "state": self.raw, "operations": feedback},
            {
                "binding": self.ref,
                "as_of": observation.game_date,
                "kind": "authorized_military_snapshot",
            },
            kind="runtime_state",
        )
        self.presentation._persist()
        self.excluded_ids = {
            r["fleet_id"]
            for collection in ("fleets", "hostile_targets", "blocked_hostile_targets")
            for r in rows(self.raw.get(collection))
            if infrastructure(r) and type(r.get("fleet_id")) is int
        }

    def manifest(self):
        return {
            "binding": self.ref,
            "as_of": self.observation.game_date,
            "variables": list(VARIABLES),
            "consistency": "Pinned authorized observation, shared facts and independent HIMA analysis. No live refresh.",
            "query": QUERY,
            "describe": DESCRIBE,
            "native_evidence": "separate live/frozen query evidence, not this save binding",
            **({"observation_sources": deepcopy(self.view["observation_sources"])}
               if "observation_sources" in self.view else {}),
        }

    def resolve_computation(self, reference):
        prefix = f"{self.ref}/computation/"
        if not reference.startswith(prefix) or not reference[len(prefix):].isdigit():
            raise ValueError("Computation reference belongs to another binding")
        ref = f"E{self.presentation.serial}.{reference[len(prefix):]}"
        if self.presentation.records.get(ref, {}).get("kind") != "scientific_computation":
            raise ValueError("Computation reference unavailable")
        return self.presentation.resolve(ref, scope=self.scope)


class MilitaryQuery(Query):
    dataset: RuntimeVariable = Field(alias="variable")


class RuntimeQuery(QueryModel):
    binding: str
    queries: list[MilitaryQuery] = Field(min_length=1, max_length=4)


class RuntimeDescribe(QueryModel):
    binding: str
    variable: RuntimeVariable
    search: str = Field(default="", max_length=100)
    window: Window = Field(default_factory=Window)


class HyperlanePair(QueryModel):
    source_system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    target_system_id: int = Field(ge=0, lt=0xFFFFFFFF)


class HyperlaneRequest(QueryModel):
    binding: str
    pairs: list[HyperlanePair] = Field(min_length=1, max_length=8)


def known_hyperlane_paths(tables, pairs):
    adjacency = {row["system_id"]: [] for row in tables["military.systems"]}
    for edge in tables["military.connections"]:
        if edge["kind"] != "hyperlane":
            continue
        source, target = edge["source"], edge["target"]
        adjacency[source].append(target)
        if edge["direction"] == "both":
            adjacency[target].append(source)
    for neighbors in adjacency.values():
        neighbors.sort()

    result = []
    for pair in pairs:
        origin, destination = pair.source_system_id, pair.target_system_id
        entry = {**pair.model_dump(), "direct_neighbors": adjacency.get(origin), "path": None}
        if origin not in adjacency or destination not in adjacency:
            result.append({**entry, "status": "endpoint_unknown"})
            continue
        previous = {origin: None}
        pending = deque([origin])
        while pending and destination not in previous:
            system = pending.popleft()
            for neighbor in adjacency[system]:
                if neighbor not in previous:
                    previous[neighbor] = system
                    pending.append(neighbor)
        path = []
        if destination in previous:
            system = destination
            while system is not None:
                path.append(system)
                system = previous[system]
        result.append({**entry, "status": "observed_path" if path else "no_path_in_known_graph",
                       "path": path[::-1] if path else None})
    return result


class ScientificRequest(QueryModel):
    binding: str
    variables: list[RuntimeVariable] = Field(min_length=1, max_length=7)
    code: str = Field(min_length=1, max_length=20000)


@dataclass(frozen=True)
class MilitaryVariable:
    definition: str
    unit: str
    kind: str
    path: tuple[str, ...]

    divisor: int = 1

    def metadata(self):
        return {
            "definition": self.definition,
            "unit": self.unit,
            "type": self.kind,
            "time_basis": "pinned snapshot game_date",
            "quality": "observed or explicitly labeled derived; null is unknown",
            "source": "/".join(self.path),
            "permission": "fleet_operations/military",
        }


# Finite field contracts, not arbitrary access to JSON paths or host objects.
FIELDS = {
    "military.systems": {
        "system_id": ("number", "identifier"),
        "name": ("string", "display_hint"),
        "name_key": ("string", "saved_name_key"),
        "x": ("number", "galactic_coordinate"),
        "y": ("number", "galactic_coordinate"),
        "ownership": ("string", "ownership_status"),
        "owner_country_id": ("string", "country_identifier"),
        "controller_country_id": ("string", "country_identifier"),
        "relation": ("string", "diplomatic_relation"),
        "passage": ("object", "passage_evidence"),
        "owned_planet_ids": ("array", "planet_identifiers"),
        "geography": ("string", "derived_topology"),
    },
    "military.connections": {
        "source": ("number", "system_identifier"),
        "target": ("number", "system_identifier"),
        "kind": ("string", "movement_mode"),
        "direction": ("string", "edge_direction"),
        "passage": ("object", "passage_evidence"),
        "estimated_days": ("number", "game_days"),
        "conditions": ("object", "recorded_conditions"),
    },
    "military.fleets": {
        "fleet_id": ("number", "identifier"),
        "name": ("string", "display_hint"),
        "name_key": ("string", "saved_name_key"),
        "ship_class": ("string", "class_identifier"),
        "hull_sizes": ("array", "observed_current_design_sizes"),
        "hull_sizes_complete": ("bool", "all_member_ship_designs_resolved"),
        "system_id": ("number", "system_identifier"),
        "military_power": ("number", "saved_military_power"),
        "ship_count": ("number", "ships"),
        "movement": ("object", "recorded_movement"),
        "fleet_composition": ("array", "recorded_design_counts"),
        "durability_summary": ("object", "per_ship_percent"),
        "in_combat_with": ("array", "combat_references"),
        "ship_ids": ("array", "ship_identifiers"),
        "mobile": ("bool", "recorded_boolean"),
        "player_controllable": ("bool", "recorded_boolean"),
        "needs_repair": ("bool", "recorded_boolean"),
    },
    "military.assets": {
        "starbase_index": ("number", "manager_identifier"),
        "fleet_id": ("number", "fleet_identifier"),
        "system_id": ("number", "system_identifier"),
        "level": ("string", "level_identifier"),
        "military_power": ("number", "saved_military_power"),
        "shipyard_count": ("number", "installed_modules"),
        "queue_length": ("number", "items"),
        "queue": ("object", "recorded_queue"),
        "modules": ("array", "definition_identifiers"),
        "buildings": ("array", "definition_identifiers"),
        "importance": ("array", "inclusion_reasons"),
    },
    "military.contacts": {
        "fleet_id": ("number", "identifier"),
        "owner_country_id": ("number", "country_identifier"),
        "ship_count": ("number", "ships"),
        "target_visibility": ("string", "recorded_visibility"),
        "system_id": ("number", "system_identifier"),
        "ship_class": ("string", "class_identifier"),
        "military_power": ("number", "saved_military_power"),
        "current_sensor_contact": ("bool", "recorded_boolean"),
        "active_war_target": ("bool", "recorded_boolean"),
        "availability_reasons": ("array", "recorded_reasons"),
    },
    "military.operations": {
        "node_id": ("string", "plan_node_reference"),
        "state": ("string", "execution_state"),
        "outcome_tier": ("string", "verified_outcome_tier"),
        "failure_reason": ("string", "recorded_failure"),
        "fleet_id": ("number", "fleet_identifier"),
        "arrival": ("object", "verified_arrival_evidence"),
        "action_type": ("string", "action_identifier"),
    },
    "military.logistics": {
        "kind": ("string", "logistics_record_kind"),
        "resource": ("string", "resource_identifier"),
        "amount": ("number", "resource_units_at_snapshot"),
        "fleet_id": ("number", "fleet_identifier"),
        "details": ("object", "recorded_template_or_design_catalog"),
    },
}


class MilitaryRuntimeProvider(EconomicStateQueryProvider):
    """Reuse deterministic query operators and Registry; add no write authority."""

    def __init__(self, registry, binding, scientific_executor=None):
        self.registry, self.binding = registry, binding
        self.scientific_executor = scientific_executor
        self.observation = binding.observation
        self.rows = {
            name: [
                (deepcopy(row), f"{binding.ref}/{name}/{i}")
                for i, row in enumerate(data)
            ]
            for name, data in binding.tables.items()
        }
        self.variables = {
            name: {
                key: MilitaryVariable(key.replace("_", " "), unit, kind, (key,))
                for key, (kind, unit) in fields.items()
            }
            for name, fields in FIELDS.items()
        }
        self._cells = {}
        self.grants = self._current_grants()

    def _current_grants(self):
        provider = self.registry.provider
        # Observation wrappers cache catalogs for discovery, not grant revocation.
        while getattr(provider, "registry", None) is not None:
            provider = provider.registry.provider
        if provider is None:
            return ()
        catalog = provider.catalog(
            session_id=self.observation.session_id,
            country_id=self.observation.country_id,
        )
        return tuple(
            sorted(
                json.dumps(
                    t.model_dump(mode="json") if isinstance(t, ToolDefinition) else t,
                    sort_keys=True,
                )
                for t in catalog
                if (t.domain if isinstance(t, ToolDefinition) else t.get("domain"))
                == "military"
                and (
                    t.application_id
                    if isinstance(t, ToolDefinition)
                    else t.get("application_id")
                )
                == "fleet_operations"
            )
        )

    def _authorized(self, session_id, country_id):
        return (
            session_id == self.observation.session_id
            and country_id == self.observation.country_id
            and bool(self.observation.snapshot_id)
            and bool(self.grants)
            and self.grants == self._current_grants()
        )

    def catalog(self, *, session_id, country_id):
        existing = list(self.registry.catalog(session_id, country_id))
        if self._authorized(session_id, country_id):
            for name, model, description in (
                (
                    QUERY,
                    RuntimeQuery,
                    (
                        "Dereference a fixed $ runtime variable in a pinned authorized binding. Batch select/AND where/order_by/aggregate/group_by/window. "
                        "Aggregates precede row limits; unknown is not zero. Use the binding from the strategic manifest. "
                        "No mining/research station records, live refresh, Native validation or writes. Same data for all HIMA participants. "
                        "Default IDs only; describe variables for details. Query specific objects/fields. "
                        "If continuation is present, it identifies omitted batches and row windows."
                    ),
                ),
                (
                    DESCRIBE,
                    RuntimeDescribe,
                    "Discover authorized military state field definitions, units and types. "
                    "Fixed semantic dataset names; no other department variables. Use next_offset for the next window when present.",
                ),
                (PATH, HyperlaneRequest, "Verify up to 8 origin and destination pairs in the pinned, "
                 "authorized save graph. Returns exact direct neighbors and shortest known hyperlane sequences. "
                 "Required before claiming an onward path, geographic gateway or multi-hop connection."),
            ):
                existing.append(
                    ToolDefinition(
                        name=name,
                        domain="military",
                        application_id="fleet_operations",
                        read_only=True,
                        tags=["observation_detail"],
                        description=description,
                        parameters=model.model_json_schema(),
                    )
                )
            if self.scientific_executor is not None:
                existing.append(ToolDefinition(
                    name=COMPUTE, domain="military", application_id="fleet_operations",
                    read_only=True, tags=["observation_detail"],
                    description=(
                        "Run your own scientific Python program in an isolated CPU-only environment. "
                        "NumPy 2.2.6, SciPy 1.15.3, NetworkX 3.4.2 and Pandas 2.2.3 are installed. "
                        "state('$GALAXY_GRAPH') (or another selected variable) returns a private list of row dictionaries; "
                        "describe(variable) gives field definitions/units; metadata gives binding/date/coverage. "
                        "Data is supplied directly from the pinned authorized snapshot, not interpolated into prompts. "
                        "Select required variables; use registered fields, inspect their shape, and print concise results. "
                        "You may revise code after errors. Each call is a fresh private workspace; no cross-call files. "
                        "30s wall, 15s per-process CPU, 512MiB memory, one CPU quota, 32 processes, 32KiB output per stream. "
                        "No network, host files, Native calls or game commands. Null means unknown. "
                        "Computations and simulations are derived evidence under your assumptions, not Native validation "
                        "or proof of passage, repair, battle outcome or execution. Monty remains available for cheap queries."
                    ), parameters=ScientificRequest.model_json_schema()))
        return existing

    def _default_select(self, dataset):
        return {
            "military.systems": ["system_id", "name"],
            "military.connections": ["source", "target", "kind"],
            "military.fleets": ["fleet_id", "name"],
            "military.assets": ["starbase_index", "system_id"],
            "military.contacts": ["fleet_id", "system_id"],
            "military.operations": ["node_id", "state", "outcome_tier"],
            "military.logistics": ["kind", "resource", "amount", "fleet_id"],
        }[dataset]

    def _source_coverage(self, dataset):
        if dataset == "military.logistics":
            return (
                isinstance(self.binding.raw.get("country_stockpile"), dict)
                and isinstance(self.binding.raw.get("fleet_templates"), list)
                and isinstance(self.binding.raw.get("player_ship_design_ids"), list)
            ), 0
        if dataset == "military.operations":
            return self.binding.feedback_complete, 0
        required = {
            "military.systems": ["systems"],
            "military.connections": ["systems"],
            "military.fleets": ["fleets"],
            "military.assets": ["owned_starbases", "shipyards"],
            "military.contacts": ["hostile_targets", "blocked_hostile_targets"],
        }
        return all(
            isinstance(self.binding.raw.get(k), list) for k in required.get(dataset, [])
        ), 0

    def _execute(self, query):
        if query.dataset == "military.logistics" and any(
            a.field == "amount" and a.op != "count_known" for a in query.aggregate
        ):
            single_resource = any(
                p.field == "resource" and p.op == "eq" and isinstance(p.value, str)
                for p in query.where
            )
            if "resource" not in query.group_by and not single_resource:
                raise ValueError(
                    "Resource amounts require grouping by resource or a single resource equality filter; no cross-resource conversion is assumed"
                )
        return super()._execute(query)

    def _cell(self, dataset, index, key):
        variable = self._variable(dataset, key)
        if variable.kind == "bool":
            value = self.rows[dataset][index][0].get(key)
            return value if type(value) is bool else None
        return super()._cell(dataset, index, key)

    def _variable(self, dataset, key):
        if dataset not in self.variables:
            raise ValueError(
                "Variable unavailable in this responsibility scope; use describe_state_variables"
            )
        if key not in self.variables[dataset]:
            raise ValueError(
                f"Unknown field {key!r} in the authorized runtime variable. "
                "Wildcard selection is not supported. Use explicit registered field names "
                "from describe_state_variables; this is a field-selection error, not a permission denial."
            )
        return self.variables[dataset][key]

    def invoke(self, *, session_id, country_id, name, arguments):
        if not self._authorized(session_id, country_id):
            raise ValueError(
                "Runtime binding authority changed or is unavailable; start a newly authorized planning cycle"
            )
        if name == PATH:
            request = HyperlaneRequest.model_validate(arguments)
            if request.binding != self.binding.ref:
                raise ValueError("Binding mismatch; use the pinned reference in this planning cycle")
            return {
                "schema": "military_known_hyperlane_paths.v1", "binding": self.binding.ref,
                "as_of": self.observation.game_date,
                "paths": known_hyperlane_paths(self.binding.tables, request.pairs),
                "scope": "Recorded authorized hyperlanes only. Fleet passage, actual travel time and off-map routes are unknown.",
            }
        if name == COMPUTE:
            if self.scientific_executor is None:
                raise ValueError("Scientific Python is not configured")
            request = ScientificRequest.model_validate(arguments)
            if request.binding != self.binding.ref:
                raise ValueError("Binding mismatch; use the pinned reference in this planning cycle")
            variables = list(dict.fromkeys(request.variables))
            payload = {"code": request.code, "snapshot": {
                "variables": {v: [pick(row, FIELDS[VARIABLES[v]]) for row in self.binding.tables[VARIABLES[v]]] for v in variables},
                "definitions": {v: {k: d.metadata() for k, d in self.variables[VARIABLES[v]].items()} for v in variables},
                "metadata": {"binding": self.binding.ref, "as_of": self.observation.game_date,
                    "coverage": {v: {"rows": len(self.binding.tables[VARIABLES[v]]),
                                     "source_complete": self._source_coverage(VARIABLES[v])[0]} for v in variables},
                    "semantics": "Authorized pinned saved-state tables. Unknowns remain null; topology does not establish Native passage or actual travel time."}}}
            result = self.scientific_executor.execute(payload)
            # Full inputs/code/backend identity remain in the existing evidence store.
            # The model receives a short receipt, never the image digest or raw scope.
            with self.binding.evidence_lock:
                ref = self.binding.presentation._record(
                    {"scope": self.binding.scope, "request": payload, "result": result},
                    {"binding": self.binding.ref, "kind": "model_computation", "status": result["status"]},
                    kind="scientific_computation")
                self.binding.presentation._persist()
            if not self._authorized(session_id, country_id):
                raise ValueError("Runtime authority changed during computation; result retained for backend audit only")
            return {"schema": "scientific_computation.v1", "binding": self.binding.ref,
                    "computation_ref": f"{self.binding.ref}/computation/{ref.rsplit('.', 1)[1]}",
                    **{k: result[k] for k in ("status", "exit_code", "stdout", "stderr", "metrics")},
                    "evidence_class": "model_program_derived_result",
                    "limitations": "Successful execution is not a proof of algorithm correctness, game rules, Native legality or effect. No game writes occurred."}
        if name not in (QUERY, DESCRIBE):

            def forbidden(value):
                if isinstance(value, list):
                    return any(forbidden(v) for v in value)
                if isinstance(value, dict):
                    for key, val in value.items():
                        if key == "fleet_id":
                            ids = (
                                [val]
                                if isinstance(val, (int, str))
                                else ([val.get("eq")] + val.get("in", []))
                                if isinstance(val, dict)
                                else []
                            )
                            if any(
                                _excluded_id(v, self.binding.excluded_ids) for v in ids
                            ):
                                return True
                        if (
                            key == "fleet_ids"
                            and isinstance(val, list)
                            and any(
                                _excluded_id(v, self.binding.excluded_ids) for v in val
                            )
                        ):
                            return True
                        if forbidden(val):
                            return True
                return False

            if forbidden(arguments):
                raise ValueError(
                    "Target unavailable in the military planning workspace"
                )
            result = self.registry.invoke(
                session_id=session_id,
                country_id=country_id,
                role=AgentRole.MILITARY,
                name=name,
                arguments=arguments,
            )
            projected = sanitize(
                result, country_id, self.binding.excluded_ids, {"military"}
            )
            if projected != result and isinstance(projected, dict):
                projected["workspace_projection"] = {
                    "policy": "Authorized military decision facts; native-managed infrastructure records excluded.",
                    "upstream_coverage": "Original coverage fields describe the source query, not the projected row count.",
                }
            return projected
        request = (RuntimeQuery if name == QUERY else RuntimeDescribe).model_validate(
            arguments
        )
        if request.binding != self.binding.ref:
            raise ValueError(
                "Binding mismatch; use the pinned reference in this planning cycle"
            )
        if name == DESCRIBE:
            found = {
                k: v.metadata()
                for k, v in self.variables[VARIABLES[request.variable]].items()
                if request.search.casefold() in (k + " " + v.definition).casefold()
            }
            keys = sorted(found)[
                request.window.offset : request.window.offset + request.window.limit
            ]
            return {
                "schema": "military_runtime_query.v1",
                "binding": self.binding.ref,
                "variables": {key: found[key] for key in keys},
                "total_variables": len(found),
                "returned_variables": len(keys),
            }
        return {
            "schema": "military_runtime_query.v1",
            "binding": self.binding.ref,
            "game_date": self.observation.game_date,
            "results": [
                self._execute(
                    query.model_copy(update={"dataset": VARIABLES[query.dataset]})
                )
                for query in request.queries
            ],
            "semantics": "Pinned authorized saved observation. Coverage is relative to this table, not global intelligence. No fresh Native validity or execution.",
        }
