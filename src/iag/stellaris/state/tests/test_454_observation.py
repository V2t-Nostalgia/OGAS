from __future__ import annotations

import pytest

from iag.stellaris.state.extract_game_state import extract_game_state
from iag.stellaris.state.population import group_population
from iag.stellaris.state.saved_names import country_name, english_localization
from iag.stellaris.state.state_index import WorldStateIndex


SAVE = '''
date="2200.03.01"
player={
 {
  country=0
 }
}
country={
 0=
 {
  tech_status={
   stored_techpoints={ 0 0 0 }
  }
  owned_planets=
  {
   7
  }
  num_sapient_pops=5203
 }
}
planets={
 3=
 {
  owner=0
  colony=7
  build_queue=0
 }
 7=
 {
  owner=1
  colony=3
  build_queue=1
 }
}
colony={
 7=
 {
  pop_groups={ 8 9 }
  num_sapient_pops=5206
 }
 3={ num_sapient_pops=9000 }
}
pop_groups={
 8={ key={ category="worker" } planet=7 size=5206 }
 9={ key={ category="pre_sapients" } planet=7 size=114 }
}
pop_jobs={ }
districts={ }
zones={ }
buildings={ }
'''


def test_population_uses_colony_refs_and_excludes_pre_sapients():
    view = extract_game_state(SAVE, state_index=WorldStateIndex(SAVE))
    assert view["country"]["num_sapient_pops_raw"] == 5206
    assert view["country"]["population_source"] == "saved_pop_groups"
    planet, = view["planets"]
    assert planet["planet_id"] == 3 and planet["colony_id"] == 7
    assert planet["metrics"]["sapient_pops_raw"] == 5206
    assert planet["metrics"]["population_source"] == "saved_pop_groups"


@pytest.mark.parametrize("group", [None, 'key={ category="worker" } planet=3 size=10',
                                  'key={ category="worker" } planet=7 size=bad'])
def test_invalid_population_group_does_not_report_partial_or_zero(group):
    assert group_population(7, "pop_groups={ 8 }", {8: group}) is None


def test_population_falls_back_to_legacy_counts_or_unknown():
    text = SAVE.replace("pop_groups={ 8 9 }", "pop_groups={ 8 16 }")
    view = extract_game_state(text, state_index=WorldStateIndex(text))
    assert view["country"]["num_sapient_pops_raw"] == 5203
    assert view["country"]["population_source"] == "saved_country_counter"
    assert view["planets"][0]["metrics"]["population_source"] == "saved_colony_counter"
    text = text.replace("num_sapient_pops=5203", "").replace("num_sapient_pops=5206", "")
    view = extract_game_state(text, state_index=WorldStateIndex(text))
    assert view["country"]["num_sapient_pops_raw"] is None
    assert view["planets"][0]["metrics"]["sapient_pops_raw"] is None


def test_nested_generated_name_uses_localization_without_leaking_placeholders(tmp_path):
    directory = tmp_path / "localisation" / "english"
    directory.mkdir(parents=True)
    (directory / "names_l_english.yml").write_text(
        'l_english:\n SPEC_Fixture:0 "Fixture"\n Noble: "Noble"\n NAME_Realm: "Realm"\n adj_format: "adj $1$"\n',
        encoding="utf-8-sig",
    )
    saved = '''name={ key="%ADJ%" variables={
      { key="1" value={ key="Noble" variables={
        { key="1" value={ key="%ADJECTIVE%" variables={
          { key="adjective" value={ key="SPEC_Fixture" } }
          { key="1" value={ key="NAME_Realm" } }
        } } }
      } } }
    } }'''
    lookup = english_localization(tmp_path)
    assert country_name(saved, 99, lookup) == {
        "name": "Noble Fixture Realm", "name_key": "%ADJ%", "name_resolution": "resolved",
    }
    assert country_name(saved, 99, {}) == {
        "name": "99", "name_key": "%ADJ%", "name_resolution": "unresolved",
    }

