"""Prepared parent tests for ordinary query composition. Unrun by W8."""
import pytest

from iag.harness.contracts import AgentRole
from iag.harness.economic_query import EconomicStateQueryProvider, QUERY, DESCRIBE
from iag.harness.tests.test_economic_detail import setup as economic_setup, Provider
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


def setup(role=AgentRole.ECONOMY, metrics=True):
    observation, _, _ = economic_setup()
    if metrics:
        observation.state["domains"]["economy"]["planets"][0]["metrics"].update({
            "automation_enabled": False, "ascension_tier": 2, "designation": "col_mining",
            "final_designation": "col_mining",
            "job_rules": {"favorite_jobs": [{"category": "worker", "job_type": "miner"}]}})
    observation.state["domains"]["economy"]["governance_observations"] = {
        "schema": "ogas.governance_observations.v1", "country_id": "c",
        "snapshot_id": "snapshot", "game_date": observation.game_date, "records": [
            {"kind": "pending_tenet_group", "identity": "100663297:0", "country_id": "c",
             "details": {"ideology_id": 100663297, "index": 0,
                         "definition_keys": ["tenet_unity"], "tier": None},
             "current_engine": {"cost": None, "time": None, "eligibility": None, "menu": None},
             "provenance": {"source": "save", "country_id": "c", "snapshot_id": "snapshot",
                            "game_date": observation.game_date}}]}
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), observation)
    session = ModelToolSession(LazyToolRegistry(provider), session_id="s", country_id="c", role=role)
    return observation, provider, session


def test_existing_ordinary_provider_exposes_saved_colony_fields_and_governance_details():
    observation, provider, session = setup()
    assert {"colonies", "empire_resources", "governance", "species_megastructures"} <= set(provider.variables)
    schema = session.handle(DESCRIBE, {"dataset": "colonies", "search": "automation"})["result"]
    assert schema["variables"]["automation_enabled"]["type"] == "boolean"
    result = session.handle(QUERY, {"queries": [
        {"dataset": "colonies", "select": ["automation_enabled", "ascension_tier",
                                         "designation", "favorite_jobs"]},
        {"dataset": "governance", "where": [{"field": "kind", "op": "eq",
                                           "value": "pending_tenet_group"}],
         "select": ["identity", "details", "current_engine"]} ]})["result"]
    assert result["snapshot_id"] == "snapshot"
    assert result["results"][0]["rows"][0] == [
        False, 2, "col_mining", [{"category": "worker", "job_type": "miner"}]]
    details = result["results"][1]["rows"][0][1]
    assert details["ideology_id"] == 100663297 and details["tier"] is None
    assert result["results"][1]["rows"][0][2]["menu"] is None
    observation.state["domains"]["economy"]["planets"][0]["metrics"]["automation_enabled"] = True
    assert session.handle(QUERY, {"queries": [
        {"dataset": "colonies", "select": ["automation_enabled"]}]})["result"]["results"][0]["rows"] == [[False]]
    assert session.evidence()[-1]["result"]["snapshot_id"] == "snapshot"
    assert provider.invoke(session_id="s", country_id="c", name="read_economy", arguments={}) == {"unchanged": True}


def test_missing_saved_colony_facts_are_unknown_not_defaulted():
    _, _, session = setup(metrics=False)
    result = session.handle(QUERY, {"queries": [{"dataset": "colonies",
        "select": ["automation_enabled", "ascension_tier", "designation", "favorite_jobs"]}]})["result"]
    assert result["results"][0]["rows"] == [[None, None, None, None]]


@pytest.mark.parametrize("role", [AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME])
def test_supplements_preserve_existing_department_authority(role):
    _, _, session = setup(role)
    with pytest.raises(ToolRegistryError):
        session.handle(QUERY, {"queries": [{"dataset": "governance"}]})


def test_foreign_and_stale_governance_rows_are_not_rebound_by_ordinary_provider():
    observation, _, _ = setup()
    row = observation.state["domains"]["economy"]["governance_observations"]["records"][0]
    for key, value in (("country_id", "foreign"), ("snapshot_id", "old"), ("game_date", "2300.01.01")):
        before = row["provenance"][key]
        row["provenance"][key] = value
        with pytest.raises(ValueError):
            EconomicStateQueryProvider(LazyToolRegistry(Provider()), observation)
        row["provenance"][key] = before
