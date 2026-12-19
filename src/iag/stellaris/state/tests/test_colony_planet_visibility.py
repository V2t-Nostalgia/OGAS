"""Country Colony refs must never alias another empire's Planet refs."""
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.harness.military_state import military_tables
from iag.platform.observation import ObservationSource
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles, owned_colony_planet_ids
from iag.stellaris.state.state_index import WorldStateIndex


SAVE = '''
date="2201.01.02"
player={ { country=0 } }
country={
 0={ owned_planets={ 0 } }
 1={ owned_planets={ 1 } }
}
fleet={ }
ships={ }
fleet_template={ }
galactic_object={
 23=
 {
  name={ key="Sol" }
  planet=0
  planet=1
  planet=3
  discovery={ 0 }
 }
 0=
 {
  name={ key="Other" }
  planet=33
  discovery={ 1 }
 }
}
planets={ planet={
 0={ planet_class="pc_g_star" }
 1={ planet_class="pc_barren" }
 3={ owner=0 colony=0 coordinate={ origin=23 } }
 33={ owner=1 colony=1 coordinate={ origin=0 } }
} }
colony={
 0={ planet=3 }
 1={ planet=33 }
}
starbase_mgr={ starbases={ } }
'''


@pytest.mark.parametrize("indexed", [False, True])
def test_real_layout_joins_colony_refs_to_owned_planets(indexed):
    index = WorldStateIndex(SAVE) if indexed else None
    for country, system_id, planet_id in ((0, 23, 3), (1, 0, 33)):
        profile = extract_fleet_profiles(SAVE, owner=country, state_index=index)
        owned = [s for s in profile["systems"] if s["owned_by_owner"]]
        assert owned[0]["owned_colony_ids"] == [country]
        assert [(s["system_id"], s["owned_planet_ids"]) for s in owned] == [(system_id, [planet_id])]


@pytest.mark.parametrize("fault", ["foreign_owner", "missing_owner", "missing_colony", "duplicate_link"])
def test_modern_colony_chain_does_not_grant_ambiguous_or_foreign_ownership(fault):
    planets = {3: "owner=0 colony=1", 33: "owner=1 colony=1"}
    colonies = {1: "planet=33"}
    if fault == "foreign_owner":
        planets.pop(33)
    elif fault == "missing_owner":
        planets = {33: "colony=1"}
    elif fault == "missing_colony":
        planets = {33: "owner=1 colony=1"}
        colonies = {}
    assert owned_colony_planet_ids("owned_planets={ 1 }", 1, planets, colonies) == set()


@pytest.mark.parametrize("reverse,expected", [
    ("planet=33", {33}), ("planet=3", set()), ("planet=999", set()),
    ("planet=4294967295", set()), ("planet=none", set()),
    ("planet=33 planet=3", set()), ("planet={ 33 }", set()),
    ("event={ planet=999 } stability=51.7194", {33}),
    ("stability=51.7194", {33}),
])
def test_explicit_colony_planet_must_agree_but_real_save_omits_it(reverse, expected):
    assert owned_colony_planet_ids("owned_planets={ 1 }", 1,
        {33: "owner=1 colony=1"}, {1: reverse}) == expected


@pytest.mark.parametrize("indexed", [False, True])
@pytest.mark.parametrize("section", ["colony=none", "colony={", "colony = { 1={ planet=33 } }"])
def test_malformed_colony_section_is_not_absent_legacy_layout(indexed, section):
    prefix, _ = SAVE.split("\ncolony=", 1)
    text = prefix + "\n" + section
    with pytest.raises(ValueError, match="colony"):
        extract_fleet_profiles(text, owner=1, state_index=WorldStateIndex(text) if indexed else None)


@pytest.mark.parametrize("indexed", [False, True])
def test_missing_colony_section_preserves_legacy_planet_layout(indexed):
    prefix, _ = SAVE.split("\ncolony=", 1)
    text = prefix.replace("owned_planets={ 0 }", "owned_planets={ 3 }")
    text = text.replace("owned_planets={ 1 }", "owned_planets={ 33 }")
    text = text.replace(" colony=0", "").replace(" colony=1", "")
    text += "\nstarbase_mgr={ starbases={ } }\n"
    profile = extract_fleet_profiles(text, owner=1, state_index=WorldStateIndex(text) if indexed else None)
    assert [(s["system_id"], s["owned_planet_ids"]) for s in profile["systems"] if s["owned_by_owner"]] == [(0, [33])]


def test_colony_reverse_ref_does_not_create_a_missing_planet():
    assert owned_colony_planet_ids("owned_planets={ 1 }", 1, {}, {1: "planet=33"}) == set()


@pytest.mark.parametrize("colonies", [None, {}])
def test_legacy_membership_keeps_planet_ids_but_rejects_foreign_owner(colonies):
    assert owned_colony_planet_ids("owned_planets={ 3 33 }", 0,
        {3: "name={ key=Earth }", 33: "owner=1"}, colonies) == {3}


@pytest.mark.parametrize("discovered", [False, True])
def test_visible_map_and_model_runtime_do_not_promote_colony_id_collision(tmp_path, discovered):
    text = SAVE.replace("discovery={ 0 }", "discovery={ 0 1 }") if discovered else SAVE
    index = WorldStateIndex(text)
    source = ObservationSource(tmp_path)
    source.snapshot = SimpleNamespace(identity=SimpleNamespace(campaign_id="two", sha256="same-save"),
        index=index, economy_state=lambda **_: {}, research_profile=lambda **_: {},
        fleet_profile=lambda owner: extract_fleet_profiles(text, owner=owner, state_index=index))
    visible = source.visible(1)["domains"]["military"]
    systems = {s["system_id"]: s for s in visible["systems"]}
    assert systems[0]["owned_planet_ids"] == [33]
    assert (23 in systems) is discovered
    if discovered:
        assert not systems[23]["owned_by_owner"]
        for private in ("planet_ids", "coordinate_targets", "move_destination"):
            assert private not in systems[23]
    assert [s["id"] for s in source.galaxy_map(1)["systems"] if s["owned"]] == [0]
    model, _ = military_tables(visible, "1")
    assert [s["system_id"] for s in model["military.systems"] if s["ownership"] == "owned"] == [0]


def test_real_two_empire_save_uses_economy_planet_identity(tmp_path):
    path = os.environ.get("OGAS_MULTI_EMPIRE_SAVE")
    if not path:
        pytest.skip("OGAS_MULTI_EMPIRE_SAVE not set; requires retained real two-empire save")
    source = ObservationSource(tmp_path)
    source.update({"save_path": str(Path(path))}, "real-two-empires")
    owners = {}
    for country in (0, 1):
        visible = source.visible(country)
        expected = {p["planet_id"] for p in visible["domains"]["economy"]["planets"]}
        actual = {p for s in visible["domains"]["military"]["systems"] for p in s["owned_planet_ids"]}
        assert actual == expected
        owners[country] = actual
    assert owners[0] and owners[1] and owners[0].isdisjoint(owners[1])
