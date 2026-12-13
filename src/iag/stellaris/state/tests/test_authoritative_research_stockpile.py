import pytest
from iag.stellaris.state.extract_game_state import extract_country_state
from iag.stellaris.state.tests.test_research_profiles import FIXTURE


@pytest.mark.parametrize("country", [0, 9])
@pytest.mark.parametrize("known", [True, False])
def test_actor_research_reserve_ignores_stale_economic_resource_mirror(country, known):
    raw = FIXTURE.replace(" 0=\n {", f" {country}=\n {{", 1)
    raw = raw.replace("  tech_status=", """  modules=
  {
   standard_economy_module=
   {
    resources=
    {
     energy=999
     physics_research=50000
     society_research=60000
     engineering_research=70000
    }
   }
  }
  tech_status=""", 1)
    if not known:
        raw = raw.replace("   stored_techpoints=\n   {\n    0 1003.12514 929.28514\n   }", "")
    state, research = extract_country_state(raw, country)
    assert state["country_id"] == country
    assert state["stockpile"]["energy"] == 999
    expected = {"physics_research": 0.0, "society_research": 1003.12514, "engineering_research": 929.28514}
    for key, value in expected.items():
        assert state["stockpile"][key] == (value if known else None)
        assert state["stockpile"][key] == research["fields"][key.removesuffix("_research")]["stored_research_points"]
