import hashlib
import json
from copy import deepcopy
from pathlib import Path

import pytest
from pydantic import ValidationError

from iag.harness.context import (
    ContextAssembler,
    ObservationContextEngine,
    normalize_observation,
    population_projection,
    research_projection,
)
from iag.harness.contracts import AgentRole, HarnessConfig
from iag.harness.economic_evidence import evidence_projection, expand_facts
from iag.harness.economic_query import QUERY
from iag.harness.planner import HimaPlanningService
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_economic_observation import state
from iag.harness.tests.test_economic_query import Provider
from iag.harness.tools import LazyToolRegistry
from iag.rules.decision_facts import DecisionFact


def fixture(count=3):
    raw = state()
    planets = []
    for i in range(count):
        planet = deepcopy(raw["domains"]["economy"]["planets"][0])
        planet.update(planet_id=i, owner_id="c", name=f"Colony {i}")
        planet["metrics"].update(
            resource_production={"minerals": 20 + i, "energy": 0},
            resource_upkeep={"minerals": 5, "energy": -2},
            sapient_pops_raw=1200,
            num_pops_raw=1250,
            potential_ideology_followers_raw=1000,
            population_by_category={"worker": 700, "civilian": 300, "specialist": 200, "pre_sapients": 50},
            employable_pops_raw=1000,
            employed_raw=700,
            free_workforce_raw=200,
        )
        planet["construction"] = {
            "queue_depth": 2,
            "pending_items": [
                {
                    "item_id": i * 10,
                    "kind": "building",
                    "building_id": "factory",
                    "progress": 5,
                    "progress_needed": 100,
                    "resources": {"minerals": 400},
                },
                {
                    "item_id": i * 10 + 1,
                    "kind": "district",
                    "district_type": "industrial",
                    "progress": 0,
                    "progress_needed": 100,
                    "resources": {"minerals": 200},
                },
            ],
        }
        planets.append(planet)
    raw["domains"]["economy"].update(planets=planets, planet_count=count)
    return observation(domains=raw["domains"])


def project(obs, **kwargs):
    scoped = ContextAssembler.responsibility_state(obs.state, AgentRole.ECONOMY)
    return evidence_projection(
        scoped,
        observation=obs,
        baseline=kwargs.get("baseline", {}),
        invalidated=kwargs.get("invalidated", False),
    )["domains"]


def cells(table):
    return [
        dict(zip(table["columns"], row["values"], strict=True)) for row in table["rows"]
    ]


def test_complete_values_sources_and_lossless_compact_contract():
    obs = fixture(100)
    original = obs.model_dump(mode="json")
    output = project(obs)
    economy = output["economy"]
    assert len(economy["colonies"]["rows"]) == 100
    assert len(economy["construction"]["rows"]) == 200
    assert economy["coverage"]["colony_domain_complete"]
    assert economy["coverage"]["queue_domain_complete"]
    for i, row in enumerate(cells(economy["colonies"])):
        assert row["resource_production"] == {"minerals": 20 + i, "energy": 0}
        assert row["resource_upkeep"] == {"minerals": 5, "energy": -2}
        assert row["resource_profit"] == {"minerals": -4}
        assert row["population_raw"] == 1200
        assert row["total_population_raw"] == 1250
        assert row["potential_ideology_followers_raw"] == 1000
        assert row["population_by_category"]["civilian"] == 300
        assert row["employed_population_raw"] == 700
        assert row["unemployed_pops"] == 300
        assert row["free_jobs"] == 200
    assert cells(economy["construction"])[1]["district_type"] == "industrial"
    expanded = list(expand_facts(economy["colonies"], economy["binding"]))
    assert len(expanded) == 100 * len(economy["colonies"]["columns"])
    assert len({f.fact_id for f in expanded}) == len(expanded)
    assert expanded[0].evidence[0].source_id == obs.snapshot_id
    assert expanded[0].evidence[0].path.startswith("/domains/economy/planets/0/")
    # Independent read of raw source path and conversion, not the projection reader.
    for fact in expanded:
        raw = obs.state
        for component in fact.evidence[0].path.strip("/").split("/"):
            raw = raw[int(component)] if isinstance(raw, list) else raw.get(component)
        if fact.definition.value_type == "number":
            assert fact.value == raw / fact.definition.divisor
        else:
            assert fact.value == raw
    compact = len(json.dumps(economy["colonies"]))
    repeated = len(json.dumps([f.model_dump(mode="json") for f in expanded]))
    assert compact < repeated / 2
    assert obs.model_dump(mode="json") == original
    assert "HISTORY_SECRET" not in json.dumps(output)
    assert "DETAIL_SECRET" not in json.dumps(output)
    assert "MILITARY_SECRET" not in json.dumps(output)


def test_owned_leaders_market_and_ideology_survive_compact_projection():
    obs = fixture(1)
    economy = obs.state["domains"]["economy"]
    economy.update(leader_roster={"leaders": [{"leader_id": 12}]},
                   market={"internal_fluctuations": {"minerals": 7.4778}},
                   ideology={"coverage": "eligibility_only", "potential_followers_raw": 1000})
    scoped = project(obs)["economy"]
    for key in ("leader_roster", "market", "ideology"):
        assert scoped[key] == economy[key]


def test_default_economy_packet_reuses_colony_facts_without_changing_raw_evidence(tmp_path):
    obs = fixture(30)
    economy = obs.state["domains"]["economy"]
    economy.update(
        leader_roster={"leaders": [{"leader_id": 12, "name": "Scientist",
                                   "saved_name": {"key": "RAW_NAME"}, "class": "scientist"}]},
        ideology={"advocate_roster": [{"leader_id": 12, "class": "scientist", "assignment": None,
                                      "listed_as_advocate": False}]},
        employment_evidence={"10": {"unemployed_raw": 300, "unfilled_workforce_capacity_raw": 200,
                                    "full_employment": False, "source": "/domains/economy/employment_evidence/10"}},
    )
    baseline = ObservationContextEngine(HarnessStore(tmp_path / "harness.sqlite")).observe(obs)
    scoped = ContextAssembler.responsibility_state(obs.state, AgentRole.ECONOMY)
    raw = evidence_projection(research_projection(population_projection(scoped)), observation=obs,
                              baseline=baseline.baseline)["domains"]["economy"]
    assembly = ContextAssembler().build(
        role=AgentRole.ECONOMY, system_prompt="test", observation=obs, baseline=baseline, directive="",
        compressed_history="", tools=[], economic_observation_mode=HarnessConfig().economic_observation_mode,
    )
    compact = json.loads(assembly.layers[-1].content)["current_state"]["domains"]["economy"]
    assert compact["binding"] == raw["binding"]
    assert compact["leader_roster"]["leaders"][0] == {
        "leader_id": 12, "name": "Scientist", "class": "scientist",
    }
    assert compact["ideology"]["advocate_roster"] == [{"leader_id": 12, "listed_as_advocate": False}]
    assert "unemployed_raw" not in compact["employment_evidence"]["10"]
    assert compact["employment_evidence"]["10"]["full_employment"] is False
    assert compact["colonies"]["on_demand"]
    assert "resource_production" not in compact["colonies"]["columns"]
    assert "resource_production" in raw["colonies"]["columns"]
    assert "colony_profit:minerals" in compact["anomalies"][0]["signals"]
    raw_facts = {fact.fact_id: fact for fact in expand_facts(raw["colonies"], raw["binding"])}
    for fact in expand_facts(compact["colonies"], compact["binding"]):
        assert raw_facts[fact.fact_id] == fact
    assert len(json.dumps(compact)) < 0.8 * len(json.dumps(raw))
    assert obs.state["domains"]["economy"]["leader_roster"]["leaders"][0]["saved_name"]


@pytest.mark.parametrize("value", [None, True, "5", float("nan"), float("inf")])
def test_invalid_numeric_values_are_explicit_unknown(value):
    obs = fixture(1)
    obs.state["domains"]["economy"]["planets"][0]["metrics"]["stability"] = value
    row = project(obs)["economy"]["colonies"]["rows"][0]
    assert row["quality"]["stability"] == "unknown"


def test_research_summary_retains_saved_candidates_and_distinguishes_absent_lists():
    obs = fixture(1)
    raw = obs.state["domains"]["research"]
    raw["candidate_authority"] = "synchronized_save_tech_status"
    raw["fields"]["physics"].update(
        alternatives=["tech_shields_2"],
        always_available=[],
        legal_candidate_ids=["tech_shields_2"],
    )
    options = project(obs)["research"]["saved_options"]
    assert options["authority"] == "synchronized_save_tech_status"
    assert options["fields"]["physics"] == {
        "source_path": "/domains/research/fields/physics",
        "alternatives": ["tech_shields_2"],
        "always_available": [],
        "legal_candidate_ids": ["tech_shields_2"],
    }
    assert options["fields"]["engineering"]["legal_candidate_ids"] is None


def test_sparse_maps_partial_queue_and_empty_research():
    obs = fixture(1)
    planet = obs.state["domains"]["economy"]["planets"][0]
    planet["metrics"]["resource_production"] = {"minerals": None, "energy": 0}
    planet["construction"]["pending_items"].append(None)
    obs.state["domains"]["research"]["fields"]["society"] = {
        "current": None,
        "queue_observation": "empty",
        "auto_researching": False,
    }
    out = project(obs)
    econ = out["economy"]
    assert econ["colonies"]["rows"][0]["quality"]["resource_production"] == "partial"
    assert cells(econ["colonies"])[0]["resource_production"] == {
        "minerals": None,
        "energy": 0,
    }
    assert not econ["coverage"]["queue_domain_complete"]
    assert econ["coverage"]["colony_domain_complete"]
    assert len(econ["construction"]["rows"]) == 3
    research = out["research"]["slots"]
    assert research["rows"][1]["slot_status"] == "empty"
    assert research["rows"][2]["slot_status"] == "unknown"
    assert cells(research)[0]["progress"] == 102.8
    assert cells(research)[1]["auto_researching"] is False
    assert "completion_percentage" not in research["columns"]


@pytest.mark.parametrize("progress,quality", [(None, "unknown"), (0, "observed"), (12.5, "observed")])
def test_research_facts_preserve_selected_technology_with_unknown_or_zero_progress(progress, quality):
    obs = fixture(1)
    field = obs.state["domains"]["research"]["fields"]["physics"]
    field["current"]["progress"] = progress
    result = project(obs)["research"]
    row = result["slots"]["rows"][0]
    assert row["slot_status"] == "selected"
    assert row["progress_quality"] == quality
    assert row["selection_started_at"] is None
    assert cells(result["slots"])[0]["technology_id"] == "active"
    assert cells(result["slots"])[0]["progress"] == progress
    assert "every technology purpose" in result["semantics"]["decision_owner"]


def test_current_none_without_empty_queue_evidence_is_unknown():
    obs = fixture(1)
    obs.state["domains"]["research"]["fields"]["society"] = {"current": None}
    assert project(obs)["research"]["slots"]["rows"][1]["slot_status"] == "unknown"


def test_foreign_and_invalid_records_preserve_original_pointers():
    obs = fixture(4)
    planets = obs.state["domains"]["economy"]["planets"]
    planets[0]["owner_id"] = "other"
    planets[0]["name"] = "FOREIGN_SECRET"
    planets[1] = None
    result = project(obs)["economy"]
    assert len(result["colonies"]["rows"]) == 2
    assert result["colonies"]["rows"][0]["source_path"].endswith("/2")
    assert result["anomalies"][0]["signals"]["stability"]["source_path"].endswith(
        "/2/metrics/stability"
    )
    assert "FOREIGN_SECRET" not in json.dumps(result)
    assert not result["coverage"]["colony_domain_complete"]


def test_source_identity_changes_and_incompatible_baseline():
    obs = fixture(1)
    old = project(obs)["economy"]
    obs.state["domains"]["economy"]["country"]["stockpile"]["minerals"] += 1
    changed = project(obs)["economy"]
    assert old["binding"]["source_sha256"] != changed["binding"]["source_sha256"]
    assert changed["binding"]["rule_correspondence"] == "unknown"
    baseline = {"state": state(), "game_date": "2199.12.01", "country_id": "other"}
    assert (
        project(obs, baseline=baseline)["economy"]["trends"]["metrics"]["stockpile"][
            "minerals"
        ]["absolute_change"]
        is None
    )


@pytest.mark.parametrize("role", list(AgentRole))
def test_assembly_mode_scope_raw_retention_and_no_extra_tools(tmp_path, role):
    obs = fixture(2)
    store = HarnessStore(tmp_path / "harness.sqlite")
    engine = ObservationContextEngine(store)
    baseline = engine.observe(obs)
    result = ContextAssembler().build(
        role=role,
        system_prompt="test",
        observation=obs,
        baseline=baseline,
        directive="",
        compressed_history="",
        tools=[],
        economic_observation_mode="evidence_summary",
    )
    payload = json.loads(result.layers[-1].content)
    if role == AgentRole.ECONOMY:
        assert (
            payload["current_state"]["domains"]["economy"]["schema"]
            == "economic_evidence.v1"
        )
        assert "MILITARY_SECRET" not in result.layers[-1].content
    else:
        assert "economic_evidence.v1" not in result.layers[-1].content
    if role in (AgentRole.MILITARY, AgentRole.DIPLOMACY):
        assert "resource_production" not in result.layers[-1].content
    assert store.get_state("s", "c", engine.LAST_KEY)["state"] == obs.state
    assert HarnessConfig().economic_observation_mode == "evidence_summary"


def test_query_retained_for_economy_only():
    obs = fixture(1)
    planner = HimaPlanningService(
        full_config(economic_observation_mode="evidence_summary"),
        tool_registry=LazyToolRegistry(Provider()),
    )
    session = planner._tool_session(obs, AgentRole.ECONOMY)
    assert QUERY in session.loaded
    for role in (AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME):
        assert QUERY not in planner._tool_session(obs, role).loaded


def test_contract_rejects_false_known_values():
    output = project(fixture(1))["economy"]
    fact = next(expand_facts(output["colonies"], output["binding"]))
    payload = fact.model_dump(mode="json")
    for update in (
        {"value": True},
        {"value": float("nan")},
        {"evidence": []},
        {"value": 12, "quality": "unknown"},
    ):
        with pytest.raises(ValidationError):
            DecisionFact.model_validate({**payload, **update})


@pytest.mark.parametrize("scenario", ["colonies", "queue", "research"])
def test_archived_observation_replay(scenario, record_property):
    root = Path(__file__).resolve().parents[4]
    path = (
        root
        / ".runtime-evidence/phase2-4.5.2-20261021-01/supervised-20261028-01/economic-query-run01"
        / f"{scenario}-17-A/input.json"
    )
    if not path.exists():
        pytest.skip("Optional historical model-only fixture is absent")
    source = path.read_bytes()
    obs = normalize_observation(json.loads(source)["raw_observation"])
    output = project(obs)
    economy = output["economy"]
    assert economy["coverage"]["returned_colonies"] == len(
        obs.state["domains"]["economy"]["planets"]
    )
    checked = 0
    for table in (
        economy["country"],
        economy["colonies"],
        economy["construction"],
        output["research"]["slots"],
    ):
        for fact in expand_facts(table, economy["binding"]):
            raw = obs.state
            for component in fact.evidence[0].path.strip("/").split("/"):
                raw = (
                    raw[int(component)]
                    if isinstance(raw, list)
                    else raw.get(component)
                    if isinstance(raw, dict)
                    else None
                )
            if fact.quality == "known":
                assert fact.value == (
                    raw / fact.definition.divisor
                    if fact.definition.value_type == "number"
                    else raw
                )
                checked += 1
            else:
                assert fact.value is None or fact.quality == "partial"
    record_property("input_sha256", hashlib.sha256(source).hexdigest())
    record_property("known_values_checked", checked)
    record_property("colony_rows", economy["coverage"]["returned_colonies"])
    record_property("compact_projection_bytes", len(json.dumps(output).encode()))
    record_property("raw_state_bytes", len(json.dumps(obs.state).encode()))
    record_property(
        "raw_domains_bytes",
        len(
            json.dumps(
                ContextAssembler.responsibility_state(obs.state, AgentRole.ECONOMY)[
                    "domains"
                ]
            ).encode()
        ),
    )
    assert checked > 0


def test_shared_registry_query_and_summary_values_agree():
    obs = fixture(1)
    planner = HimaPlanningService(
        full_config(economic_observation_mode="evidence_summary"),
        tool_registry=LazyToolRegistry(Provider()),
    )
    session = planner._tool_session(obs, AgentRole.ECONOMY)
    result = session.handle(
        QUERY,
        {
            "snapshot_id": obs.snapshot_id,
            "queries": [
                {
                    "dataset": "colonies",
                    "select": [
                        "population_raw",
                        "employable_population_raw",
                        "employed_population_raw",
                        "resource_production.minerals",
                        "resource_upkeep.minerals",
                    ],
                }
            ],
        },
    )["result"]["results"][0]
    assert result["rows"] == [[1200, 1000, 700, 20, 5]]
    row = cells(project(obs)["economy"]["colonies"])[0]
    assert result["rows"][0] == [
        row["population_raw"],
        row["employable_population_raw"],
        row["employed_population_raw"],
        row["resource_production"]["minerals"],
        row["resource_upkeep"]["minerals"],
    ]
