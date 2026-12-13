"""Run only after parent applies shared PATCH; no new tool or authority."""
import pytest

from iag.harness.contracts import AgentRole
from iag.harness.economic_query import EconomicStateQueryProvider, QUERY, DESCRIBE
from iag.harness.tests.test_economic_detail import setup as economic_setup, Provider
from iag.harness.tools import LazyToolRegistry, ModelToolSession, ToolRegistryError


def setup(role=AgentRole.ECONOMY):
    obs, _, _ = economic_setup()
    row = {"kind": "government", "identity": "c", "country_id": "c",
        "details": {"authority_key": "auth_democratic", "current_cost": None},
        "current_engine": {"cost": None, "time": None, "eligibility": None},
        "provenance": {"country_id": "c", "snapshot_id": "snapshot",
                       "game_date": obs.game_date, "source": "save"}}
    obs.state["domains"]["economy"]["governance_observations"] = {
        "schema": "ogas.governance_observations.v1", "country_id": "c",
        "snapshot_id": "snapshot", "game_date": obs.game_date, "records": [row]}
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    session = ModelToolSession(LazyToolRegistry(provider), session_id="s", country_id="c", role=role)
    return obs, provider, session


def test_ordinary_provider_catalog_query_and_pinned_deep_copy():
    obs, provider, session = setup()
    assert set(provider.variables) == {"colonies", "empire_resources", "governance", "species_megastructures"}
    obs.state["domains"]["economy"]["governance_observations"]["records"][0]["details"]["authority_key"] = "mutated"
    schema = session.handle(DESCRIBE, {"dataset": "governance"})["result"]
    assert "details" in schema["variables"]
    assert schema["variables"]["details"]["scope"] == "empire"
    result = session.handle(QUERY, {"queries": [{"dataset": "governance"}]})["result"]
    assert result["snapshot_id"] == "snapshot"
    rows = result["results"][0]
    assert rows["rows"][0][2]["authority_key"] == "auth_democratic"
    assert rows["rows"][0][2]["current_cost"] is None
    assert rows["coverage"]["source_complete"] is True
    assert session.evidence()[-1]["result"] == result
    assert provider.invoke(session_id="s", country_id="c", name="read_economy", arguments={}) == {"unchanged": True}


@pytest.mark.parametrize("role", [AgentRole.MILITARY, AgentRole.DIPLOMACY, AgentRole.SUPREME])
def test_existing_role_authority_preserved(role):
    _, _, session = setup(role)
    with pytest.raises(ToolRegistryError):
        session.handle(QUERY, {"queries": [{"dataset": "governance"}]})


def test_foreign_stale_snapshot_and_arbitrary_paths_rejected():
    _, provider, session = setup()
    for args in (
        {"snapshot_id": "old", "queries": [{"dataset": "governance"}]},
        {"queries": [{"dataset": "governance", "select": ["raw_save"]}]},
        {"country_id": "foreign", "queries": [{"dataset": "governance"}]},
    ):
        with pytest.raises(ValueError):
            session.handle(QUERY, args)
    with pytest.raises(ValueError):
        provider.invoke(session_id="s", country_id="foreign", name=QUERY,
                        arguments={"queries": [{"dataset": "governance"}]})


@pytest.mark.parametrize("field,value", [("country_id", "foreign"),
                                        ("snapshot_id", "old"), ("game_date", "2300.01.01")])
def test_source_identity_mismatch_is_not_rebound(field, value):
    obs, _, _ = setup()
    obs.state["domains"]["economy"]["governance_observations"][field] = value
    with pytest.raises(ValueError):
        EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)


def test_absent_family_keeps_old_datasets_and_reports_unknown_coverage():
    obs, _, _ = economic_setup()
    provider = EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
    assert provider.rows["governance"] == []
    assert provider._source_coverage("governance") == (False, 0)
    assert provider.rows["colonies"]


def test_foreign_row_inside_correct_envelope_rejected():
    obs, _, _ = setup()
    obs.state["domains"]["economy"]["governance_observations"]["records"][0]["country_id"] = "foreign"
    with pytest.raises(ValueError):
        EconomicStateQueryProvider(LazyToolRegistry(Provider()), obs)
