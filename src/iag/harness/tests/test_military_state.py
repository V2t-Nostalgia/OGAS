import json
from copy import deepcopy
from pathlib import Path

import pytest

from iag.harness.context import BaselineResult, ContextAssembler, StateChange
from iag.harness.contracts import AgentRole, ToolDefinition
from iag.harness.military_state import (
    DESCRIBE,
    PATH,
    QUERY,
    VARIABLES,
    MilitaryBinding,
    MilitaryRuntimeProvider,
    articulation_points,
    sanitize,
    strategic_view,
)
from iag.harness.planner import HimaPlanningService
from iag.harness.semantic_presentation import SemanticPresentation
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


class Provider:
    def __init__(self):
        self.granted = True
        self.calls = []
        self.result = {}

    def catalog(self, **kwargs):
        return (
            [
                ToolDefinition(
                    name="fleet_operations__inspect_fleet_navigation",
                    domain="military",
                    application_id="fleet_operations",
                    description="Frozen route",
                    parameters={"type": "object"},
                )
            ]
            if self.granted
            else []
        )

    def invoke(self, **kwargs):
        self.calls.append(kwargs)
        return deepcopy(self.result)


@pytest.fixture
def obs():
    return observation(
        domains={
            "military": {
                "schema": "iag.stellaris_fleet_state.v1",
                "systems": [
                    {
                        "system_id": i,
                        "name_key": f"S{i}",
                        "hyperlane_neighbors": adj,
                        "owned_by_owner": True if i == 1 else None,
                        "ownership_status": "owned" if i == 1 else "unknown",
                    }
                    for i, adj in [(1, [2]), (2, [1, 3]), (3, [2]), (4, [])]
                ],
                "connections": [
                    {
                        "source": 1,
                        "target": 4,
                        "kind": "wormhole",
                        "direction": "forward",
                        "conditions": {"access": "unknown"},
                    }
                ],
                "fleets": [
                    {
                        "fleet_id": 1,
                        "ship_class": "shipclass_military",
                        "military_power": 10000.0,
                        "player_controllable": True,
                        "movement": {"current_system_id": 1},
                        "fleet_composition": [{"design_id": 2, "current_count": 4}],
                    },
                    {
                        "fleet_id": 2,
                        "ship_class": "shipclass_military",
                        "military_power": None,
                        "movement": {"current_system_id": 3},
                    },
                    {
                        "fleet_id": 3,
                        "ship_class": "shipclass_starbase",
                        "military_power": 80.0,
                        "stationary_installation": False,
                    },
                    {
                        "fleet_id": 4,
                        "ship_class": "shipclass_military",
                        "military_power": 300.0,
                        "stationary_installation": False,
                    },
                    {
                        "fleet_id": 5,
                        "ship_class": "shipclass_juggernaut",
                        "military_power": 2000.0,
                        "movement": {"current_system_id": 1},
                    },
                    {
                        "fleet_id": 6,
                        "ship_class": "shipclass_mining_station",
                        "name_key": "MINING_PRIVATE_MARKER",
                    },
                    {
                        "fleet_id": 7,
                        "ship_class": "shipclass_research_station",
                        "name_key": "RESEARCH_PRIVATE_MARKER",
                    },
                ],
                "owned_starbases": [
                    {
                        "starbase_index": 10,
                        "station_fleet_id": 3,
                        "system_id": 1,
                        "level": "starbase_level_outpost",
                    },
                    {
                        "starbase_index": 11,
                        "station_fleet_id": 4,
                        "system_id": 2,
                        "level": "starbase_level_outpost",
                    },
                ],
                "shipyards": [],
                "hostile_targets": [],
                "blocked_hostile_targets": [],
            },
            "economy": {"secret": "ECONOMY_PRIVATE_MARKER"},
        }
    )


def session(obs, provider=None, role=AgentRole.MILITARY, store=None):
    base = provider or Provider()
    binding = MilitaryBinding(obs, store=store)
    wrapped = MilitaryRuntimeProvider(LazyToolRegistry(base), binding)
    return (
        binding,
        wrapped,
        ModelToolSession(
            LazyToolRegistry(wrapped), session_id="s", country_id="c", role=role
        ),
    )


def test_full_known_graph_and_strategic_station_classification(obs):
    view = strategic_view(obs.domains["military"], "c")
    assert {r[0] for r in view["systems"]["rows"]} == {1, 2, 3, 4}
    assert len(view["connections"]["rows"]) == 3
    assert view["connections"]["rows"][-1][2:4] == ["wormhole", "forward"]
    assert {r[0] for r in view["forces"]["rows"]} == {1, 2, 5}
    assert {r[0] for r in view["strategic_assets"]["rows"]} == {11}
    assert "known_hyperlane_articulation" in view["strategic_assets"]["rows"][0][-1]
    assert view["systems"]["rows"][1][4] == "unknown"
    assert "MINING_PRIVATE_MARKER" not in json.dumps(view)
    assert articulation_points([1, 2, 3, 4], [(1, 2), (2, 3)]) == {2}
    assert articulation_points([1, 2, 3], [(1, 2), (2, 3), (3, 1)]) == set()


def test_pinned_query_filter_unknown_aggregate_and_monty(obs):
    binding, provider, tools = session(obs)
    result = tools.handle(
        QUERY,
        {
            "binding": binding.ref,
            "queries": [
                {
                    "variable": "$MILITARY_FLEETS",
                    "aggregate": [{"field": "military_power", "op": "sum"}],
                },
                {
                    "variable": "$MILITARY_FLEETS",
                    "select": ["fleet_id", "fleet_composition"],
                    "where": [
                        {"field": "player_controllable", "op": "eq", "value": True}
                    ],
                    "window": {"limit": 1},
                },
            ],
        },
    )["result"]
    aggregate = result["results"][0]["groups"][0]["aggregates"][0]
    assert aggregate["value"] is None and aggregate["known_value"] == 12000
    assert aggregate["unknown_count"] == 1
    assert result["results"][1]["rows"] == [[1, [{"design_id": 2, "current_count": 4}]]]
    obs.state["domains"]["military"]["fleets"][0]["military_power"] = 999
    assert provider._cell("military.fleets", 0, "military_power") == 10000
    computed = tools.handle(
        "run_readonly_query",
        {
            "tools": [QUERY],
            "inputs": {
                "arguments": {
                    "binding": binding.ref,
                    "queries": [{"variable": "$GALAXY_SYSTEMS"}],
                }
            },
            "code": f"data = call_tool('{QUERY}', arguments)\nresult = len(data['results'][0]['rows'])",
        },
    )
    assert computed["result"] == 4


def test_expanded_sandbox_budget_keeps_military_query_ceiling(obs):
    binding, provider, tools = session(obs)
    tools.sandbox.max_output_chars = 65_536
    composition = [{"design_id": index, "current_count": 2} for index in range(100)]
    provider.rows["military.fleets"] = [
        ({"fleet_id": index, "fleet_composition": composition}, f"/fleets/{index}")
        for index in range(10)
    ]
    query = {"variable": "$MILITARY_FLEETS", "select": ["fleet_id", "fleet_composition"]}
    args = {"binding": binding.ref, "queries": [query]}
    raw = provider.invoke(session_id="s", country_id="c", name=QUERY, arguments=args)
    assert len(json.dumps(raw)) > 24_000
    page = tools.handle(QUERY, args)["result"]
    assert len(json.dumps(page)) < 24_000
    rows = page["results"][0]["rows"]
    assert rows and rows == raw["results"][0]["rows"][:len(rows)]
    omitted, = page["continuation"]["remaining_batches"]
    assert omitted["omitted_count"] == 10 - len(rows)
    assert omitted["window"] == {"offset": len(rows), "limit": 10 - len(rows)}
    assert tools.evidence()[-1]["result"] == page


@pytest.mark.parametrize("variable", ["$MILITARY_OPERATIONS", "$MILITARY_CONTACTS", "$MILITARY_LOGISTICS"])
@pytest.mark.parametrize("field", ["*", "not_a_registered_field"])
def test_invalid_select_feedback_is_not_permission_denial(obs, variable, field):
    base = Provider()
    binding, _, tools = session(obs, provider=base)
    args = {"binding": binding.ref, "queries": [{"variable": variable, "select": [field]}]}
    with pytest.raises(ValueError) as failed:
        tools.handle(QUERY, args)
    assert "Unknown field" in str(failed.value)
    assert "Wildcard selection is not supported" in str(failed.value)
    assert "not a permission denial" in str(failed.value)
    assert "unavailable in this responsibility scope" not in str(failed.value)
    described = tools.handle(DESCRIBE, {"binding": binding.ref, "variable": variable})
    assert described["success"] is True
    registered = list(described["result"]["variables"])
    corrected = tools.handle(QUERY, {"binding": binding.ref, "queries": [{"variable": variable, "select": registered[:2]}]})
    assert corrected["success"] is True
    assert base.calls == []
    base.granted = False
    with pytest.raises((ValueError, ToolRegistryError)) as revoked:
        tools.handle(QUERY, args)
    assert "Unknown field" not in str(revoked.value)


def test_role_grant_and_snapshot_isolation(obs, tmp_path):
    base = Provider()
    store = HarnessStore(tmp_path / "state.sqlite")
    binding, provider, tools = session(obs, base, store=store)
    request = {"binding": binding.ref, "queries": [{"variable": "$MILITARY_FLEETS"}]}
    assert tools.handle(QUERY, request)["result"]["binding"] == binding.ref
    route = {"binding": binding.ref, "pairs": [{"source_system_id": 1, "target_system_id": 3}]}
    assert tools.handle(PATH, route)["result"]["paths"][0]["path"] == [1, 2, 3]
    for role in (AgentRole.ECONOMY, AgentRole.DIPLOMACY, AgentRole.SUPREME):
        other = ModelToolSession(
            LazyToolRegistry(provider), session_id="s", country_id="c", role=role
        )
        assert QUERY not in json.dumps(other.schemas())
        with pytest.raises(ToolRegistryError):
            other.handle(QUERY, request)
        with pytest.raises(ToolRegistryError):
            other.handle(PATH, route)
    with pytest.raises(ValueError):
        provider.invoke(
            session_id="s", country_id="foreign", name=QUERY, arguments=request
        )
    for changed in (
        {"snapshot_id": "new"},
        {"world_id": "new"},
        {"rules_revision": "new"},
        {"session_epoch": "new"},
    ):
        second, other, _ = session(obs.model_copy(update=changed))
        assert second.ref != binding.ref
        with pytest.raises(ValueError, match="Binding mismatch"):
            other.invoke(session_id="s", country_id="c", name=QUERY, arguments=request)
        with pytest.raises(ValueError, match="Binding mismatch"):
            other.invoke(session_id="s", country_id="c", name=PATH, arguments=route)
    raw = binding.presentation.resolve(binding.evidence_ref, scope=binding.scope)
    assert raw["state"]["fleets"][-1]["name_key"] == "RESEARCH_PRIVATE_MARKER"
    assert store.get_state("s", "c", f"semantic_evidence.{binding.presentation.serial}")
    base.granted = False
    with pytest.raises(ValueError, match="authority"):
        tools.handle(QUERY, request)
    with pytest.raises(ValueError, match="authority"):
        tools.handle(PATH, route)


def test_no_infrastructure_query_or_raw_state_backdoor(obs):
    base = Provider()
    binding, _provider, tools = session(obs, base)
    raw = obs.domains["military"]
    base.result = {"domains": {"military": raw}}
    result = tools.handle(
        "load_tools", {"names": ["fleet_operations__inspect_fleet_navigation"]}
    )
    assert result["success"]
    result = tools.handle("fleet_operations__inspect_fleet_navigation", {})
    assert "MINING_PRIVATE_MARKER" not in json.dumps(result)
    for arguments in (
        {"fleet_id": 6},
        {"fleet_id": "6"},
        {"fleet_ids": [7]},
        {"fleet_ids": ["7"]},
        {"filters": {"fleet_id": {"eq": 6}}},
    ):
        with pytest.raises(ValueError, match="Target unavailable"):
            tools.handle("fleet_operations__inspect_fleet_navigation", arguments)
    for dataset in ("military.mining_stations", "economy.colonies", "raw", "../ships"):
        with pytest.raises(ValueError):
            tools.handle(
                QUERY, {"binding": binding.ref, "queries": [{"variable": dataset}]}
            )
    result = tools.handle(
        DESCRIBE, {"binding": binding.ref, "variable": "$MILITARY_FLEETS"}
    )["result"]
    assert "native_availability" not in result["variables"]
    base.result = {
        "message": "Archived state: "
        + json.dumps({"domains": {"military": raw, "economy": {"secret": "LEAK"}}})
    }
    result = tools.handle("fleet_operations__inspect_fleet_navigation", {})
    assert "MINING_PRIVATE_MARKER" not in json.dumps(
        result
    ) and "LEAK" not in json.dumps(result)


def test_revocation_through_cached_economic_observation_wrapper(obs):
    from iag.harness.economic_query import EconomicStateQueryProvider

    base = Provider()
    wrapped = EconomicStateQueryProvider(LazyToolRegistry(base), obs)
    binding = MilitaryBinding(obs)
    provider = MilitaryRuntimeProvider(LazyToolRegistry(wrapped), binding)
    assert provider.catalog(session_id="s", country_id="c")
    base.granted = False
    with pytest.raises(ValueError, match="authority"):
        provider.invoke(
            session_id="s",
            country_id="c",
            name=QUERY,
            arguments={
                "binding": binding.ref,
                "queries": [{"variable": "$MILITARY_FLEETS"}],
            },
        )


def test_context_history_delta_and_stable_prefix(obs):
    binding = MilitaryBinding(obs)
    raw = deepcopy(obs.state)
    baseline = BaselineResult(
        baseline={"state": raw},
        changes=[
            StateChange(
                path="/domains",
                kind="added",
                before_present=False,
                after_present=True,
                after=raw["domains"],
            )
        ],
    )
    context = ContextAssembler().build(
        role=AgentRole.MILITARY,
        system_prompt="POLICY",
        observation=obs,
        baseline=baseline,
        directive="Defend",
        compressed_history=json.dumps(raw),
        tools=[],
        military_observation_mode="strategic",
        military_binding=binding,
        extra_instruction="Actual prior evidence: " + json.dumps(raw),
    )
    wire = json.dumps(context.messages)
    assert "MINING_PRIVATE_MARKER" not in wire and "RESEARCH_PRIVATE_MARKER" not in wire
    # Cross-role records must not re-enter through embedded history or handoffs.
    assert "ECONOMY_PRIVATE_MARKER" not in wire
    assert "military_strategic_view.v1" in wire
    assert (
        context.messages[0]["role"]
        == context.messages[1]["role"]
        == context.messages[2]["role"]
        == "system"
    )
    layer = json.loads(context.layers[-1].content)
    assert layer["changes_since_baseline"][0]["values"] == "query_pinned_current_state"
    assert layer["runtime_state"]["binding"] == binding.ref


def test_environment_references_and_wire_prefix_stay_stable(obs):
    wires, schemas = [], []
    for revision in ("first", "second"):
        current = obs.model_copy(
            deep=True, update={"snapshot_id": revision, "game_date": "2201.01.01"}
        )
        current.state["domains"]["military"]["fleets"][0]["military_power"] = (
            12 if revision == "first" else 34
        )
        binding, _, tools = session(current)
        context = ContextAssembler().build(
            role=AgentRole.MILITARY,
            system_prompt="POLICY",
            observation=current,
            baseline=BaselineResult(baseline={"state": current.state}),
            directive="Review",
            compressed_history="",
            tools=[],
            military_observation_mode="strategic",
            military_binding=binding,
        )
        presentation = SemanticPresentation(scope=binding.scope, actions=set())
        messages, schema = presentation.request(
            context.messages, tools.schemas(), stable_prefix=True
        )
        systems = [m["content"] for m in messages if m["role"] == "system"]
        assert all(name in "\n".join(systems) for name in VARIABLES)
        assert binding.ref not in "\n".join(systems)
        assert "military_strategic_view.v1" not in "\n".join(systems)
        assert not any("Evidence dictionary:\n" in text for text in systems)
        assert "$MILITARY_FLEETS" in json.dumps(schema)
        assert messages[-1]["content"].startswith("\nEvidence dictionary:")
        wires.append(systems)
        schemas.append(schema)
        result = tools.handle(
            QUERY,
            {
                "binding": binding.ref,
                "queries": [
                    {
                        "variable": "$MILITARY_FLEETS",
                        "select": ["fleet_id", "military_power"],
                        "where": [{"field": "fleet_id", "op": "eq", "value": 1}],
                    }
                ],
            },
        )["result"]
        assert result["results"][0]["rows"][0][1] == (12 if revision == "first" else 34)
    assert wires[0] == wires[1]
    assert schemas[0] == schemas[1]


def test_runtime_feedback_preserves_dispatch_arrival_and_history_coverage(obs):
    feedback = {
        "actions": [
            {
                "node_id": "move-1",
                "action_type": "move_fleet",
                "state": "accepted",
                "outcome_tier": "dispatched",
                "arrival": {},
                "failure_reason": None,
            },
            {
                "node_id": "move-2",
                "action_type": "native_queue_fleet_order_command",
                "state": "verified",
                "outcome_tier": "effect_verified",
                "arrival": {
                    "fleet_id": 1,
                    "actual_system_id": 3,
                    "requested_destination_system_id": 4,
                    "requested_destination_reached": False,
                },
                "failure_reason": None,
            },
        ],
        "older_intents_omitted": True,
    }
    binding = MilitaryBinding(obs, feedback)
    provider = MilitaryRuntimeProvider(LazyToolRegistry(Provider()), binding)
    result = provider.invoke(
        session_id="s",
        country_id="c",
        name=QUERY,
        arguments={
            "binding": binding.ref,
            "queries": [
                {
                    "variable": "$MILITARY_OPERATIONS",
                    "select": [
                        "node_id",
                        "state",
                        "outcome_tier",
                        "fleet_id",
                        "arrival",
                    ],
                }
            ],
        },
    )
    records = result["results"][0]["rows"]
    assert records[0] == ["move-1", "accepted", "dispatched", None, {}]
    assert (
        records[1][3] == 1 and records[1][4]["requested_destination_reached"] is False
    )
    assert provider._source_coverage("military.operations") == (False, 0)
    assert feedback["actions"][1].get("fleet_id") is None


def test_runtime_logistics_retains_budget_templates_without_mixed_unit_scores(obs):
    obs.state["domains"]["military"].update(
        country_stockpile={"energy": 100, "alloys": 20},
        fleet_templates=[
            {
                "fleet_id": 1,
                "fleet_template_id": 99,
                "design_targets": [{"design_id": 7, "target_count": 3}],
            }
        ],
        player_ship_design_ids=[7, 8],
    )
    binding, provider, _ = session(obs)
    result = provider.invoke(
        session_id="s",
        country_id="c",
        name=QUERY,
        arguments={
            "binding": binding.ref,
            "queries": [
                {
                    "variable": "$MILITARY_LOGISTICS",
                    "select": ["kind", "details"],
                    "where": [{"field": "kind", "op": "eq", "value": "fleet_template"}],
                }
            ],
        },
    )
    assert result["results"][0]["rows"][0][1]["design_targets"][0]["target_count"] == 3
    assert binding.view["resource_stockpiles"] == {"energy": 100, "alloys": 20}
    with pytest.raises(ValueError, match="cross-resource"):
        provider.invoke(
            session_id="s",
            country_id="c",
            name=QUERY,
            arguments={
                "binding": binding.ref,
                "queries": [
                    {
                        "variable": "$MILITARY_LOGISTICS",
                        "aggregate": [{"field": "amount", "op": "sum"}],
                    }
                ],
            },
        )


def test_design_evidence_not_names_decides_infrastructure():
    field_metadata = {"ship_class": {"type": "string", "unit": "class_identifier"}}
    assert sanitize(field_metadata, "0") == field_metadata
    from iag.harness.military_state import infrastructure
    from iag.stellaris.state.fleet_profiles import current_ship_size_evidence

    ships = {1: "ship_design_implementation={ design=7 growth_stage=1 }"}
    designs = {
        7: 'growth_stages={ { ship_size="corvette" } { ship_size="mining_station" } }'
    }
    evidence = current_ship_size_evidence([1], ships, designs)
    assert evidence["sizes"] == ["mining_station"] and evidence["complete"]
    assert infrastructure(
        {"ship_class": "shipclass_military", "ship_size_evidence": evidence}
    )
    assert not infrastructure(
        {
            "ship_class": "shipclass_military",
            "name_key": "shipclass_mining_station_name",
        }
    )
    assert not infrastructure(
        {
            "ship_class": "shipclass_military",
            "ship_size_evidence": current_ship_size_evidence([1, 2], ships, designs),
        }
    )


def test_hima_facts_are_pinned_without_peer_analysis(obs, tmp_path):
    seen = []

    def completion(endpoint, messages, **kwargs):
        text = "\n".join(m.get("content", "") or "" for m in messages)
        seen.append(text)
        if "independent HIMA proposer" in text:
            assert "PRIVATE_PROPOSAL" not in text
            result = {
                "expert_id": endpoint.model_id,
                "assessment": "PRIVATE_PROPOSAL " + endpoint.model_id,
                "objectives": [],
                "actions": [],
                "reasoning_summary": "Unknown routes; wait",
            }
        elif "You are the responsible department." in text:
            assert text.count("PRIVATE_PROPOSAL") == 2
            result = {
                "title": "Hold",
                "objective": "Await route evidence",
                "strategy_summary": "Uncertainty",
                "tasks": [],
            }
        else:
            result = {
                "domain": "military",
                "brief": "Assess readiness",
                "priorities": [],
                "constraints": [],
            }
        return {"content": json.dumps(result)}

    planner = HimaPlanningService(
        full_config(),
        completion_fn=completion,
        tool_registry=LazyToolRegistry(Provider()),
        evidence_store=HarnessStore(tmp_path / "hima.sqlite"),
    )
    from iag.harness.planner import consultation_scope
    planner.evidence_store.set_state("s", "c", "expert_consultation.v1", {
        "cycle": "test-cycle", "status": "authorized", "author": "supreme", "count": 2,
        "scope": consultation_scope(obs), "event_id": "event", "event_chain_id": "chain", "department": "military",
    })
    result = planner.plan_department(
        role=AgentRole.MILITARY,
        observation=obs,
        baseline=BaselineResult(baseline={"state": deepcopy(obs.state)}),
        directive="Review",
        compressed_history="",
        tools=[],
        consultation_cycle="test-cycle",
        event_payload={"event_id": "event", "event_chain_id": "chain"},
    )
    assert not result.errors and len(seen) == 4
    bindings = []
    for text in seen:
        assert "MINING_PRIVATE_MARKER" not in text
        start = text.index("[LAYER 7: current_context]") + len(
            "[LAYER 7: current_context]\n"
        )
        layer, _ = json.JSONDecoder().raw_decode(text[start:])
        bindings.append(layer["runtime_state"]["binding"])
    assert len(set(bindings)) == 1


SAVE = (
    Path(__file__).resolve().parents[4]
    / ".runtime-evidence/starbase-identity-20261113/source.sav"
)


@pytest.mark.skipif(not SAVE.exists(), reason="Retained 4.5.2 save unavailable")
def test_real_map_and_assets_without_station_records(tmp_path):
    from types import SimpleNamespace

    from iag.platform.observation import ObservationSource
    from iag.stellaris.state.fleet_profiles import (
        _direct_reference, extract_fleet_profiles, integer_values, repeated_integer,
    )
    from iag.stellaris.state.planet_profiles import load_gamestate
    from iag.stellaris.state.state_index import WorldStateIndex

    index = WorldStateIndex(load_gamestate(SAVE))
    full = extract_fleet_profiles(index.text, owner=0, state_index=index)
    source = ObservationSource(tmp_path)
    source.snapshot = SimpleNamespace(
        identity=SimpleNamespace(campaign_id="frozen", sha256="test"),
        index=index,
        fleet_profile=lambda **kwargs: full,
        economy_state=lambda **kwargs: {},
        research_profile=lambda **kwargs: {},
    )
    domain = source.visible(0)["domains"]["military"]
    result = strategic_view(domain, "0")
    systems = index.numeric_map("galactic_object")
    planets = index.planets()
    owned_colonies = set(integer_values(index.numeric_map("country")[0], "owned_planets"))
    colony_planets = {
        _direct_reference(block or "", "colony"): planet
        for planet, block in planets.items()
        if _direct_reference(block or "", "owner") == 0
        and _direct_reference(block or "", "colony") in owned_colonies
    }
    discovered = {sid for sid, block in systems.items() if 0 in integer_values(block or "", "discovery")}
    colony_systems = {sid for sid, block in systems.items()
        if set(repeated_integer(block or "", "planet")) & set(colony_planets.values())}
    starbase_systems = {s["system_id"] for s in full["systems"] if s["owned_starbase_indices"]}
    actual_systems = {row[0] for row in result["systems"]["rows"]}
    from iag.stellaris.state.fleet_profiles import known_system_ids
    known = known_system_ids(index.numeric_map("country")[0], owner=0, systems=systems)
    assert actual_systems == discovered | colony_systems | starbase_systems | (known & systems.keys())
    for row in domain["systems"]:
        if row["system_id"] not in discovered | colony_systems | starbase_systems:
            assert row["survey_status"] == "unknown"
            assert not {"planet_ids", "surveyed_planet_ids", "owner_country_id"} & row.keys()
    aliases = {120: {129: 5530}, 309: {185: 16783212}, 316: {46: 880, 48: 1826},
               495: {177: 33560448}, 534: {87: 330, 90: 1590}}
    for sid, references in aliases.items():
        assert sid not in discovered | colony_systems | starbase_systems
        assert (sid in actual_systems) == (sid in known)
        for colony, actual_planet in references.items():
            assert colony in repeated_integer(systems[sid], "planet")
            assert colony_planets[colony] == actual_planet
            assert _direct_reference(planets[colony], "owner") is None
            assert _direct_reference(planets[colony], "colony") is None
    expected = {
        (r["system_id"], n) for r in domain["systems"] for n in r["hyperlane_neighbors"]
    }
    actual = set()
    for s, t, kind, direction, *_ in result["connections"]["rows"]:
        actual.add((s, t))
        if direction == "both":
            actual.add((t, s))
    assert actual == expected
    assert (
        len(result["forces"]["rows"]) == 15
    )  # Excludes typed starbase and six design-proven infrastructure fleets.
    assert {r[0] for r in result["strategic_assets"]["rows"]} >= {321, 492, 365}
    assert 2138 in result["readiness"]["durability_deficit_fleet_ids"]
    assert len(result["readiness"]["durability_deficit_fleet_ids"]) == 8
    assert all(
        "mining_station" not in json.dumps(row)
        and "research_station" not in json.dumps(row)
        for row in result["forces"]["rows"]
    )
    assert sanitize({"fleet_id": 6, "ship_class": "shipclass_mining_station"}, "0") == {
        "omitted": "native_managed_infrastructure"
    }
