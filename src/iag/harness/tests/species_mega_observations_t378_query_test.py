"""Prepared ordinary-provider tests after parent applies shared PATCH."""
import pytest

from iag.harness.contracts import AgentRole
from iag.harness.economic_query import EconomicStateQueryProvider, QUERY, DESCRIBE
from iag.harness.tests.test_economic_detail import setup as detail_setup, Provider
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError

DATASET = "species_megastructures"


def setup(role=AgentRole.ECONOMY):
    obs, _, _ = detail_setup()
    obs.state["domains"]["economy"]["species_mega_observations"] = {
        "schema": "ogas.species_mega_observations.v1", "country_id": "c",
        "snapshot_id": "snapshot", "game_date": obs.game_date,
        "records": [{"kind": "species", "identity": "1996488705", "country_id": "c",
            "reference_type": "CSpecies", "details": {"trait_keys": ["trait_a"]},
            "current_engine": {"cost": None, "time": None, "eligibility": None},
            "provenance": {"country_id": "c", "snapshot_id": "snapshot",
                           "game_date": obs.game_date, "source": "save"}}]}
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id="s", country_id="c", role=role)
    return obs, provider, session


def test_full_provider_boot_catalog_and_query_use_existing_tool_and_evidence():
    obs, provider, session = setup()
    assert set(provider.variables) == {"colonies", "empire_resources", "governance", DATASET}
    names = session.handle(DESCRIBE, {"dataset": DATASET})["result"]["variables"]
    assert set(names) == {"kind", "identity", "country_id", "reference_type", "details", "provenance", "current_engine"}
    obs.state["domains"]["economy"]["species_mega_observations"]["records"][0]["details"]["trait_keys"] = ["mutated"]
    result = session.handle(QUERY, {"queries": [{"dataset": DATASET}]})["result"]
    assert result["results"][0]["rows"][0][2]["trait_keys"] == ["trait_a"]
    assert result["results"][0]["rows"][0][4]["cost"] is None
    assert result["snapshot_id"] == "snapshot"
    assert session.evidence()[-1]["result"] == result
    assert provider.invoke(session_id="s", country_id="c", name="read_economy", arguments={}) == {"unchanged": True}


@pytest.mark.parametrize("role", [AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME])
def test_existing_application_role_visibility_preserved(role):
    _, _, session = setup(role)
    with pytest.raises(ToolRegistryError):
        session.handle(QUERY, {"queries": [{"dataset": DATASET}]})


def test_old_datasets_remain_and_missing_family_is_unknown():
    obs, _, _ = detail_setup()
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    assert provider.rows["colonies"]
    assert provider.rows[DATASET] == []
    assert provider._source_coverage(DATASET) == (False, 0)
    assert "governance" in provider.variables


@pytest.mark.parametrize("field,value", [("snapshot_id", "old"), ("country_id", "foreign"),
                                        ("game_date", "2300.01.01")])
def test_source_pin_mismatch_rejected(field, value):
    obs, _, _ = setup()
    obs.state["domains"]["economy"]["species_mega_observations"][field] = value
    with pytest.raises(ValueError):
        EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)


def test_foreign_row_and_arbitrary_query_path_rejected():
    obs, _, session = setup()
    with pytest.raises(ValueError):
        session.handle(QUERY, {"queries": [{"dataset": DATASET, "select": ["raw_save"]}]})
    with pytest.raises(ValueError):
        session.handle(QUERY, {"snapshot_id": "old", "queries": [{"dataset": DATASET}]})
    obs.state["domains"]["economy"]["species_mega_observations"]["records"][0]["country_id"] = "foreign"
    with pytest.raises(ValueError):
        EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
