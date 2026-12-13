from pathlib import Path
from types import SimpleNamespace
import zipfile
import pytest

from iag.harness.military_state import military_tables
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state import player_action_observations_t378 as facts


def world():
    return WorldStateIndex('''
country={
0={ship_design_collection={ship_design={7} auto_gen_design=no}}
1={ship_design_collection={ship_design={8}}}
}
ship_design={
7=
{
name={key="Own literal" literal=yes}
graphical_culture="humanoid_01"
role="gunship"
fleet_specialization_tag="test_specialization"
upgrade_ship_components=yes
growth_stages=
{
{
ship_size="corvette"
section=
{
slot="mid"
template="CORVETTE_MID_S3"
component=
{
slot="SMALL_GUN_01"
template="SMALL_RED_LASER"
}
}
required_component="FISSION_REACTOR"
}
}
}
8={name={key="FOREIGN_DESIGN"}}
}
army={
20={name={key="Own army"} type="assault_army" owner=0 species=3 colony=9 health=200 max_health=200 morale=100}
21={name={key="FOREIGN_ARMY"} type="assault_army" owner=1 health=200}
}
colony={
9={carrier={type="planet" reference=4} owner=0}
10={carrier={type="planet" reference=5} owner=1}
}
planets={planet={
4={colony=9 owner=0}
5={colony=10 owner=1}
}}
''')


def test_owned_design_is_complete_and_foreign_catalog_not_exposed():
    result = facts.design_observations(world(), 0)
    assert [row["design_id"] for row in result["designs"]] == [7]
    row = result["designs"][0]
    assert row["role"] == "gunship"
    assert row["fleet_specialization_tag"] == "test_specialization"
    assert row["name_is_literal"] is True
    assert row["growth_stages"][0]["sections"][0]["components"][0]["component_id"] == "SMALL_RED_LASER"
    assert row["growth_stages"][0]["required_components"] == ["FISSION_REACTOR"]
    assert result["component_catalog_status"] == "unavailable"


def test_component_details_distinguish_technology_from_native_eligibility(monkeypatch):
    monkeypatch.setattr(facts, "ship_component_catalog", lambda root: ({
        "component_id": "L1", "power": -5, "prerequisite_options": [["tech_laser"]],
        "source": {"path": "own-rule.txt", "line": 1},
    },))
    available = facts.design_observations(world(), 0, game_root=Path("fixture"),
                                         known_technologies=["tech_laser"])
    row = available["components"][0]
    assert row["technology_prerequisites_met"] is True
    assert row["native_eligibility"] is None
    assert row["power"] == -5
    absent = facts.design_observations(world(), 0, game_root=Path("fixture"))
    assert absent["components"][0]["technology_prerequisites_met"] is False


def test_armies_and_settings_only_join_owned_current_objects():
    result = facts.army_observations(world(), 0)
    assert [row["army_id"] for row in result["armies"]] == [20]
    assert result["armies"][0]["health"] == "200"
    assert [(r["colony_id"], r["planet_id"]) for r in result["planet_army_settings"]] == [(9, 4)]


def test_existing_pinned_query_table_carries_family_records_without_aliasing():
    details = facts.military_family_observations(SimpleNamespace(index=world()), 0)
    domain = {"player_action_observations": details}
    tables, _ = military_tables(domain, 0)
    rows = tables["military.logistics"]
    assert {r["kind"] for r in rows} == {
        "ship_design", "army", "planet_army_settings", "family_observation_status"}
    design = next(r["details"] for r in rows if r["kind"] == "ship_design")
    design["growth_stages"].clear()
    assert details["ship_designs"]["designs"][0]["growth_stages"]


def test_actual_retained_462_catalog_and_army_refs():
    root = next((parent for parent in Path(__file__).resolve().parents
                 if (parent / ".ogas-team/shared").is_dir()), None)
    if root is None:
        pytest.skip("Retained 4.6.2 author evidence is outside the source checkout")
    save = root / ".ogas-team/theaters/actions/S-12/windows-evidence/t378a59/out/t378_before_4.sav"
    if not save.is_file():
        pytest.skip("Retained 4.6.2 author evidence is not installed in this checkout")
    with zipfile.ZipFile(save) as archive:
        index = WorldStateIndex(archive.read("gamestate").decode("utf-8-sig"))
    result = facts.military_family_observations(SimpleNamespace(index=index), 0)
    assert result["ship_designs"]["designs"]
    army = next(r for r in result["armies"]["armies"] if r["army_id"] == 281)
    assert army["health"] == "200"
    assert army["transport"] == {"ship_id": 2226, "fleet_id": 793}
    assert any(r["colony_id"] == 33 and r["planet_id"] == 159
               for r in result["armies"]["planet_army_settings"])


def test_family_details_reachable_through_existing_pinned_harness_query():
    from iag.harness.tests._fixtures import observation
    from iag.harness.tests.test_military_state import session
    from iag.harness.military_state import QUERY
    facts_at_frame = facts.military_family_observations(SimpleNamespace(index=world()), 0)
    observed = observation(domains={"military": {
        "player_action_observations": facts_at_frame}})
    binding, provider, _ = session(observed)
    result = provider.invoke(session_id="s", country_id="c", name=QUERY, arguments={
        "binding": binding.ref, "queries": [{
            "variable": "$MILITARY_LOGISTICS", "select": ["kind", "details"],
            "where": [{"field": "kind", "op": "eq", "value": "ship_design"}],
        }]})
    design = result["results"][0]["rows"][0][1]
    assert design["design_id"] == 7
    assert design["growth_stages"][0]["required_components"] == ["FISSION_REACTOR"]
