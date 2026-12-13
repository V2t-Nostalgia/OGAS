import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from iag.rules.decision_facts import DecisionFact, content_hash
from iag.rules.load_order import build_load_plan
from iag.rules.parser import Node
from iag.rules.service import RuleService
from iag.rules.store import RuleIndex
from iag.stellaris.execution.candidate_evidence import (
    CandidateEvidenceEnricher,
    expand_fact,
)


class Parser:
    identity = "explicit-e2-test-ast"

    def parse(self, text, path=""):
        return tuple(Node.from_json(row) for row in json.loads(text))


@pytest.fixture
def rules(tmp_path):
    folder = tmp_path / "common/buildings"
    folder.mkdir(parents=True)
    nodes = (
        Node("@cost", value="150"),
        Node(
            "factory",
            children=(
                Node(
                    "resources",
                    children=(
                        Node("cost", children=(Node("minerals", value="@cost"),)),
                        Node("upkeep", children=(Node("energy", value="2"),)),
                    ),
                ),
                Node(
                    "triggered_planet_modifier",
                    children=(
                        Node(
                            "potential",
                            children=(Node("has_civic", value="unresolved"),),
                        ),
                        Node(
                            "modifier",
                            children=(Node("planet_housing_add", value="5"),),
                        ),
                    ),
                ),
                Node(
                    "inline_script", children=(Node("script", value="jobs/unresolved"),)
                ),
                Node("prerequisites", children=(Node(None, value="tech_materials"),)),
            ),
        ),
    )
    (folder / "base.txt").write_text(json.dumps([n.to_dict() for n in nodes]))
    parser = Parser()
    service = RuleService.__new__(RuleService)
    service._index = RuleIndex(
        load_plan=build_load_plan(
            tmp_path, parser, game_version="4.5.2", read_launcher_order=False
        ),
        parser=parser,
    )
    yield service
    service._index.close()


def test_construction_reuses_definition_work_without_caching_native_offers(rules, monkeypatch):
    from iag.stellaris.execution import construction_search

    compile_building = Mock(wraps=construction_search.classify_building)
    monkeypatch.setattr(construction_search, "classify_building", compile_building)
    args = {"resource": "minerals", "objective": "balanced", "limit": 4,
            "resources": {"minerals", "energy"}, "rules": rules,
            "positions": [{"index": 0, "colony": 1, "planet": 3, "building": "factory"}]}
    basis = {"parameters": {"colony_id": 1, "zone_id": 2, "building_id": "factory"},
             "native_validation": {"native_is_valid": True}}
    validate = Mock(side_effect=[{"instances": [{**basis, "instance_id": handle}]}
                                  for handle in ("first", "second")])
    first = construction_search.search_candidates(**args, validate=validate)
    first["instances"][0]["evidence"]["binding"]["resolution"] = "mutated"
    second = construction_search.search_candidates(**args, validate=validate)
    assert validate.call_count == 2
    assert compile_building.call_count == 1
    assert second["instances"][0]["instance_id"] == "second"
    assert second["instances"][0]["evidence"]["binding"]["resolution"] == "resolved"
    conflict = construction_search.search_candidates(**args, validate=lambda _: {"instances": []},
        recorded_binding={"game_version": "4.6.0"})
    assert compile_building.call_count == 2 and conflict["instances"] == []


def offer():
    frame = {
        "batch_id": "b",
        "request_id": "r",
        "generation": 1,
        "idle_sequence": 3,
        "world_identity": 7,
        "game_date": 12,
        "frame_stable": True,
    }
    return {
        "instance_id": "a" * 32,
        "candidate_id": "candidate",
        "action_type": "build_building",
        "actor_country_id": 0,
        "parameters": {"building_id": "factory", "colony_id": 0, "zone_id": 1},
        "snapshot": {"world_identity": 7, "runtime_instance_id": 9, "game_date": "12"},
        "parameter_sources": {
            "semantic_projection": "ordinary_new_building",
            "decision_frame": frame,
            "candidate_witness": {
                "command": "add_buildable_to_queue_command",
                "values": {"building_id": "factory"},
                "snapshot": {
                    "world": 7,
                    "instance": 9,
                    "date": 12,
                    "tick": 3,
                    "build": "elf",
                    "sdk": "sdk",
                },
            },
        },
        "native_validation": {
            "native_is_valid": True,
            "decision_frame": frame,
            "country_id": 0,
            "world_identity": 7,
            "game_date_before": 12,
            "game_date_after": 12,
        },
    }


def test_literal_values_conditions_and_variable_sources(rules):
    result = rules.definition_facts("factory", "buildings")
    facts = [DecisionFact.model_validate(f) for f in result["facts"]]
    costs = [f for f in facts if f.metric == "base_cost.minerals"]
    assert costs[0].value == 150 and len(costs[0].evidence) == 2
    assert all(f.applicability == "definition_only" for f in facts)
    housing = next(f for f in facts if f.metric == "modifier.planet_housing_add")
    assert housing.value == 5 and "has_civic" in housing.condition
    assert result["actual_effect"]["value"] is None
    assert result["job_capacity"]["value"] is None
    assert result["unresolved"][0]["reason"] == "parameterized_inline_script"


def test_page_invariance_deduplication_and_contract_roundtrip(rules):
    second = offer()
    second["instance_id"] = "b" * 32
    page = {
        "instances": [offer(), second],
        "next_offset": 16,
        "domain_complete": False,
        "status": "native_valid",
        "evaluated": 16,
        "rejected": [{"reason": "original"}],
    }
    original = deepcopy(page)
    enriched = CandidateEvidenceEnricher(rules)(page)
    assert page == original
    attachment = enriched.pop("candidate_evidence")
    assert enriched == original
    assert len(attachment["definitions"]) == 1 and len(attachment["by_instance"]) == 2
    for fact_id in attachment["fact_dictionary"]:
        fact = expand_fact({"candidate_evidence": attachment}, fact_id)
        assert DecisionFact.model_validate(fact).fact_id == fact_id
    assert attachment["original_page_sha256"] == content_hash(original)


@pytest.mark.parametrize(
    "field,value",
    [("game_date", "13"), ("world_identity", 8), ("runtime_instance_id", 10)],
)
def test_frame_conflict_preserves_offer_but_withholds_facts(rules, field, value):
    item = offer()
    item["snapshot"][field] = value
    page = {"instances": [item]}
    out = CandidateEvidenceEnricher(rules)(page)
    assert out["instances"] == page["instances"]
    assert not out["candidate_evidence"]["fact_dictionary"]
    assert (
        out["candidate_evidence"]["by_instance"][item["instance_id"]]["status"]
        == "conflict"
    )


def test_recorded_identity_mismatch_and_missing_identity(rules):
    page = {"instances": [offer()]}
    out = CandidateEvidenceEnricher(rules, recorded_binding={"native_build": "wrong"})(
        page
    )
    assert not out["candidate_evidence"]["fact_dictionary"]
    out = CandidateEvidenceEnricher(rules, recorded_binding={"game_version": "4.4"})(
        page
    )
    bundle = out["candidate_evidence"]["definitions"]["buildings:factory"]
    assert bundle["binding"]["correspondence"] == "conflict"
    assert not out["candidate_evidence"]["fact_dictionary"]
    assert bundle["withheld_fact_count"] > 0
    out = CandidateEvidenceEnricher(rules)(page)
    assert (
        out["candidate_evidence"]["definitions"]["buildings:factory"]["binding"][
            "correspondence"
        ]
        == "unknown"
    )


def test_unproven_target_and_unrelated_actions_never_query_index(rules, monkeypatch):
    monkeypatch.setattr(
        rules, "definition_facts", lambda *a, **k: pytest.fail("unauthorized mapping")
    )
    item = offer()
    item["parameters"]["building_id"] = "invented"
    assert not CandidateEvidenceEnricher(rules)({"instances": [item]})[
        "candidate_evidence"
    ]["fact_dictionary"]
    item["action_type"] = "move_fleet"
    assert not CandidateEvidenceEnricher(rules)({"instances": [item]})[
        "candidate_evidence"
    ]["by_instance"]


def test_same_authorized_response_through_application_and_harness(rules):
    from iag.applications.native_tools import NativeApplicationToolbox
    from iag.harness.contracts import AgentRole
    from iag.harness.native import NativeHarnessAdapter
    from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError

    service = Mock(
        campaign_id="world",
        authority=SimpleNamespace(
            actor_country_id=0,
            application_id="economy_governance",
            execution_authorized=False,
        ),
    )
    service.capabilities.return_value = [
        {"action_type": "build_building", "description": "Build"}
    ]
    page = CandidateEvidenceEnricher(rules)({"instances": [offer()]})
    service.available_instances.return_value = page
    service.search_construction_candidates.return_value = page
    adapter = NativeHarnessAdapter(
        {("world", "0", "economy_governance"): service},
        application_id="economy_governance",
        domain="economy",
    )
    actual = adapter.invoke(
        session_id="world",
        country_id="0",
        name="search_construction_candidates",
        arguments={"resource": "alloys"},
    )
    toolbox = NativeApplicationToolbox(
        Mock(tool_names=()), service, allow_execute=False
    )
    assert (
        actual
        == toolbox.dispatch(
            "search_construction_candidates", {"resource": "alloys"}
        )[0]
    )
    registry = LazyToolRegistry(adapter)
    economy = ModelToolSession(
        registry, session_id="world", country_id="0", role=AgentRole.ECONOMY
    )
    economy._record_observation(
        "inspect_native_instances", {"action_type": "build_building"}, page
    )
    assert (
        economy.evidence()[0]["result"]["candidate_evidence"]
        == page["candidate_evidence"]
    )
    for role in (AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME):
        assert not registry.search(
            session_id="world", country_id="0", role=role, query="building"
        )
        session = ModelToolSession(
            registry, session_id="world", country_id="0", role=role
        )
        with pytest.raises(ToolRegistryError):
            session.handle("load_tools", {"names": ["search_construction_candidates"]})
    service.execute_instance.assert_not_called()


def test_duplicate_and_expression_values_are_unknown(rules):
    index = rules._index
    original = index.definition_nodes
    root = Node(
        "factory",
        children=(
            Node(
                "resources",
                children=(
                    Node(
                        "cost",
                        children=(
                            Node("minerals", value="3"),
                            Node("minerals", value="4"),
                            Node("energy", value="@missing"),
                        ),
                    ),
                ),
            ),
        ),
    )
    index.definition_nodes = lambda _: (root,)
    try:
        result = rules.definition_facts("factory", "buildings")
        assert all(f["value"] is None for f in result["facts"])
        assert all(f["quality"] == "unknown" for f in result["facts"])
    finally:
        index.definition_nodes = original


def test_rules_are_resolved_once_per_page_and_rebound_between_pages(rules):
    factory = Mock(return_value=rules)
    enricher = CandidateEvidenceEnricher(factory)
    item2 = deepcopy(offer())
    item2["instance_id"] = "b" * 32
    page = {"instances": [offer(), item2]}
    first = enricher(page)
    assert factory.call_count == 1
    factory.side_effect = ValueError("rules configuration changed")
    later = enricher(page)
    assert factory.call_count == 2
    assert later["instances"] == first["instances"] == page["instances"]
    assert not later["candidate_evidence"]["fact_dictionary"]
    assert all(
        item["reason"] == "rule_source_unavailable"
        for item in later["candidate_evidence"]["by_instance"].values()
    )
    enricher({"instances": []})
    assert factory.call_count == 2
