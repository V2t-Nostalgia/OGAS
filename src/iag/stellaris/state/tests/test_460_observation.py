"""Minimal legacy and 4.6 district, slot, zone and queue save extracts."""

import pytest

from iag.stellaris.state.extract_game_state import extract_game_state
from iag.stellaris.state.state_index import WorldStateIndex


SAVE = '''
date="2200.02.01"
player=
{
 {
  country=0
 }
}
country=
{
 0=
 {
  modules=
  {
   standard_economy_module=
   {
    resources=
    {
     influence=104.2
    }
   }
  }
  budget=
  {
   current_month=
   {
    balance=
    {
     base=
     {
      influence=4.2
     }
    }
   }
  }
  tech_status=
  {
   stored_techpoints={ 0 0 0 }
  }
 }
}
planets=
{
 planet=
 {
  3=
  {
   owner=0
   colony=42
   build_queue=7
  }
 }
}
colony=
{
 42=
 {
  districts=
  {
   113
  }
 }
}
pop_jobs={ }
districts=
{
 113=
 {
  type="district_ark_city"
  level=2
  ZONE_LIST=
  {
   SLOT_REFERENCES
  }
 }
}
SLOT_TABLE
zones=
{
 0=
 {
  type="zone_default"
  buildings=
  {
   6
  }
 }
 91=
 {
  type="zone_research_unity"
 }
}
buildings=
{
 6=
 {
  type="building_capital"
  position=0
 }
}
construction=
{
 queue_mgr=
 {
  queues=
  {
   7=
   {
    items=
    {
     8
    }
   }
  }
 }
 item_mgr=
 {
  items=
  {
   8=
   {
    buildable_zone=
    {
     zone="zone_factory"
     planet=42
     district=113
     zone_slot=QUEUED_SLOT
    }
   }
  }
 }
}
'''

SLOT_TABLE = '''
zone_slots=
{
 193=
 {
  zone_slot="slot_ark_government"
  zone=0
 }
 194=
 {
  zone_slot="slot_ark_city_01"
 }
 195=
 {
  zone_slot="slot_ark_city_02"
  zone=91
 }
}
'''


@pytest.mark.parametrize(
    "slot_list, references, slot_table, queued_slot",
    [
        ("zones", "0 4294967295 91", "", "1"),
        ("zone_slots", "193 194 195", SLOT_TABLE, "194"),
    ],
)
@pytest.mark.parametrize("indexed", [False, True])
def test_zone_and_build_queue_keep_ordinal_selectors(
    slot_list, references, slot_table, queued_slot, indexed
):
    text = (SAVE.replace("ZONE_LIST", slot_list).replace("SLOT_REFERENCES", references)
            .replace("SLOT_TABLE", slot_table).replace("QUEUED_SLOT", queued_slot))
    projected = extract_game_state(text, state_index=WorldStateIndex(text) if indexed else None)
    assert projected["country"]["stockpile"]["influence"] == 104.2
    assert projected["country"]["monthly_balance"]["influence"] == 4.2
    planet, = projected["planets"]
    district, = planet["districts"]
    assert district["zone_slot_references"] == [0, None, 91]
    assert [(zone["zone_id"], zone["slot_selector"]) for zone in district["zones"]] == [(0, 0), (91, 2)]
    assert district["zones"][0]["buildings"] == [
        {"object_id": 6, "position": 0, "type": "building_capital", "enabled": True}
    ]
    assert [zone["zone_id"] for zone in planet["zones"]] == [0, 91]
    queued, = planet["construction"]["pending_items"]
    assert (queued["district_id"], queued["colony_id"], queued["slot_selector"]) == (113, 42, 1)


def test_queue_delta_uses_the_same_projection_with_460_slot_items():
    from iag.stellaris.state.construction_queues import construction_queue_context

    text = '''
districts=
{
 113=
 {
  zone_slots={ 193 194 195 }
 }
}
construction=
{
 item_mgr=
 {
  items=
  {
   8=
   {
    paying_country=0
    buildable_zone=
    {
     zone="zone_industrial"
     planet=42
     district=113
     zone_slot=194
    }
   }
   9=
   {
    paying_country=0
    buildable_planet_building=
    {
     building="building_precinct_house" planet=42 zone=91
    }
   }
   10=
   {
    paying_country=1
    buildable_planet_building=
    {
     building="building_precinct_house"
     planet=42
     zone=91
    }
   }
  }
 }
}
''' + SLOT_TABLE
    assert construction_queue_context(text, 0) == {
        42: {"queued_items": 1, "queued_by_building": {"building_precinct_house": 1}},
    }


def test_population_categories_do_not_substitute_for_employment_counter():
    text = SAVE.replace("ZONE_LIST", "zone_slots").replace("SLOT_REFERENCES", "193 194 195")
    text = text.replace("SLOT_TABLE", SLOT_TABLE).replace("QUEUED_SLOT", "194")
    text = text.replace("influence=104.2", "influence=104.2\n     willpower=2")
    text = text.replace("  districts=", """  num_pops=5206
  num_potential_followers=5203
  pop_groups={ 1 2 3 }
  pop_jobs=
  {
   4
  }
  districts=""")
    text = text.replace("pop_jobs={ }", """pop_jobs=
{
 4=
 {
  type="artisan"
  max_workforce=3500
  workforce=3300
  pops=
  {
   {
    amount=3300
   }
  }
 }
}
pop_groups=
{
 1={ key={ category="civilian" } planet=42 size=1903 }
 2={ key={ category="specialist" } planet=42 size=3300 }
 3={ key={ category="pre_sapients" } planet=42 size=3 }
}
""")
    index = WorldStateIndex(text)
    state = extract_game_state(text, state_index=index)
    assert state["country"]["stockpile"]["willpower"] == 2
    metrics = state["planets"][0]["metrics"]
    assert metrics["num_pops_raw"] == 5206
    assert metrics["sapient_pops_raw"] == 5203
    assert metrics["potential_ideology_followers_raw"] == 5203
    assert metrics["population_by_category"] == {"civilian": 1903, "specialist": 3300, "pre_sapients": 3}
    assert metrics["employed_raw"] == 3300
    assert metrics["free_workforce_raw"] == 200
    assert metrics["employable_pops_raw"] is None
    assert metrics["unemployed_raw"] is None
