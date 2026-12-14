"""The empire designer reads a (synthetic) game directory, edits fields only, and applies the game's rules."""
from types import SimpleNamespace

import pytest

from iag.platform import empire_catalog as designer
from iag.platform import single_player

DESIGN = '''{
	key="fixture"
	name="EMPIRE_fixture"
	adjective={ key="Fixture" }
	species={
		class="HUM"
		portrait="human"
		species_name={ key="Fixturian" }
		trait="trait_organic"
		trait="trait_adaptive"
	}
	authority="auth_democratic"
	government="gov_fixture"
	planet_name={ key="Home" }
	planet_class="pc_continental"
	system_name={ key="Sun" }
	graphical_culture="mammalian_01"
	empire_flag={ icon={ category="human" file="a.dds" } background={ category="backgrounds" file="b.dds" } colors={ "blue" "black" "null" "null" } }
	ruler={ gender=female name={ full_names={ key="Ada" } } portrait="human" }
	untouched_by_ogas={ nested={ a=1 } # a comment the game wrote
	}
	ethic="ethic_fanatic_egalitarian"
	ethic="ethic_xenophile"
	civics={ "civic_one" "civic_two" }
	origin="origin_default"
}'''
NAMES = {"EMPIRE_fixture": "Fixture Union", "civic_one": "One"}


@pytest.fixture
def game(tmp_path):
    files = {
        "common/species_archetypes/a.txt": "BIOLOGICAL = { species_trait_points = 2 species_max_traits = 5 }\n"
                                           "MACHINE = { species_trait_points = 1 species_max_traits = 5 }",
        "common/species_classes/a.txt": 'HUM = { archetype = BIOLOGICAL trait = "trait_organic" }\n'
                                        'MACHINE = { archetype = MACHINE trait = "trait_machine_unit"\n'
                                        ' possible = { authority = { value = auth_machine } } }',
        "common/portrait_sets/a.txt": "humans = { species_class = HUM portraits = { human human2 } }\n"
                                      "machines = { species_class = MACHINE portraits = { bot } }",
        "common/traits/04_species_traits.txt":
            "trait_organic = { cost = 0 allowed_archetypes = { BIOLOGICAL } }\n"
            "trait_adaptive = { cost = 2 allowed_archetypes = { BIOLOGICAL } opposites = { trait_nonadaptive } }\n"
            "trait_nonadaptive = { cost = -2 allowed_archetypes = { BIOLOGICAL } opposites = { trait_adaptive } }\n"
            "trait_intelligent = { cost = 2 allowed_archetypes = { BIOLOGICAL } }\n"
            "trait_machine_unit = { cost = 0 allowed_archetypes = { MACHINE } }\n"
            "trait_later = { cost = 1 initial = no allowed_archetypes = { BIOLOGICAL } }",
        "common/ethics/a.txt":
            "ethic_fanatic_egalitarian = { cost = 2 category = col }\nethic_egalitarian = { cost = 1 category = col }\n"
            "ethic_authoritarian = { cost = 1 category = col }\nethic_xenophile = { cost = 1 category = xen }\n"
            "ethic_militarist = { cost = 1 category = mil }\nethic_absolute_egalitarian = { cost = 3 category = col }",
        "common/governments/authorities/a.txt":
            "auth_democratic = { possible = { ethics = { NOR = { value = ethic_authoritarian } } } }\n"
            "auth_imperial = { }\nauth_machine = { }",
        "common/governments/civics/00_civics.txt":
            "civic_one = { }\ncivic_two = { possible = { authority = { NOT = { value = auth_imperial } } } }\n"
            "civic_three = { potential = { ethics = { value = ethic_militarist } } }\n"
            "civic_dlc = { playable = { host_has_dlc = \"Missing Pack\" } }",
        "common/governments/civics/00_origins.txt": "origin_default = { is_origin = yes }\n"
                                                    "origin_machine = { is_origin = yes possible = { authority = { value = auth_machine } } }",
        "common/planet_classes/a.txt": "pc_continental = { initial = yes }\npc_ocean = { initial = yes }\npc_barren = { }",
        "common/graphical_culture/a.txt": "mammalian_01 = { ship_color = yes }",
        "common/name_lists/a.txt": "HUMAN1 = { }\ndefault = { }",
        "flags/colors.txt": "colors = { blue = { flag = hsv { 0.6 0.8 0.8 } } black = { flag = rgb { 0 0 0 } } }",
    }
    for name, text in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    for name in ("flags/human/a.dds", "flags/backgrounds/b.dds"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"")
    return tmp_path


def test_catalog_lists_only_what_a_new_empire_may_pick(game):
    lists = designer.catalog(game, set(), NAMES)
    ids = lambda key: [row["id"] for row in lists[key]]  # noqa: E731
    assert ids("species_classes") == ["HUM", "MACHINE"] and lists["species_classes"][0]["auto_trait"] == "trait_organic"
    assert "trait_later" not in ids("traits") and "ethic_absolute_egalitarian" not in ids("ethics")
    assert "civic_dlc" not in ids("civics") and lists["civics"][0]["name"] == "One"
    assert ids("origins") == ["origin_default", "origin_machine"] and ids("planets") == ["pc_continental", "pc_ocean"]
    assert lists["colors"] == {"blue": "#296acc", "black": "#000000"}
    assert lists["flags"] == {"backgrounds": ["b.dds"], "human": ["a.dds"]}


def test_unchanged_fields_keep_the_bytes_the_game_wrote(game):
    draft = designer.read_design(DESIGN, NAMES)
    assert draft["name"] == "Fixture Union" and draft["species"]["name"] == "Fixturian" and draft["ruler"]["name"] == "Ada"
    assert designer.write_design(DESIGN, draft, NAMES) == DESIGN
    draft["planet"]["name"] = "New Home"
    changed = designer.write_design(DESIGN, draft, NAMES)
    assert 'planet_name={ key="New Home" }' in changed
    assert changed.replace('planet_name={ key="New Home" }', 'planet_name={ key="Home" }') == DESIGN


def test_edits_round_trip_and_government_follows_authority(game):
    draft = designer.read_design(DESIGN, NAMES)
    draft.update(name="Second Union", authority="auth_imperial", ethics=["ethic_authoritarian", "ethic_xenophile", "ethic_militarist"],
                 civics=["civic_one", "civic_three"])
    draft["species"]["traits"] = ["trait_organic", "trait_intelligent"]
    draft["ruler"].update(name="Grace", gender="male")
    draft["flag"]["colors"] = ["black", "blue", "null", "null"]
    written = designer.write_design(DESIGN, draft, NAMES, designer._raw(game, frozenset()))
    back = designer.read_design(written, NAMES)
    for field in ("name", "authority", "ethics", "civics", "ruler"):
        assert back[field] == draft[field], field
    assert back["species"]["traits"] == ["trait_organic", "trait_intelligent"] and back["flag"]["colors"][:2] == ["black", "blue"]
    assert "gov_fixture" not in written and "untouched_by_ogas={ nested={ a=1 } # a comment the game wrote" in written
    assert not designer.check(game, set(), back, designer.read_design(DESIGN, NAMES))["problems"]
    for bad in ('quote"', "brace{", ""):
        with pytest.raises(ValueError):
            designer.write_design(DESIGN, {**draft, "name": bad}, NAMES)
    with pytest.raises(ValueError):
        designer.write_design(DESIGN, {**draft, "authority": "auth_unknown"}, NAMES, designer._raw(game, frozenset()))


def test_rules_block_what_the_game_would_refuse(game):
    base = designer.read_design(DESIGN, NAMES)
    assert designer.check(game, set(), base, base)["problems"] == []
    codes = lambda draft: {(p["field"], p["code"]) for p in designer.check(game, set(), draft, base)["problems"]}  # noqa: E731
    assert codes({**base, "ethics": ["ethic_xenophile"]}) == {("ethics", "ethic_points")}
    assert ("ethics", "ethic_conflict") in codes({**base, "ethics": ["ethic_fanatic_egalitarian", "ethic_egalitarian"]})
    report = designer.check(game, set(), {**base, "authority": "auth_imperial"}, base)
    assert "civic_two" in report["blocked"]["civics"] and "civic_three" in report["hidden"]["civics"]
    assert {(p["field"], p["code"]) for p in report["problems"]} == set()  # civic_two was the template's own choice
    assert codes({**base, "authority": "auth_imperial", "civics": ["civic_one", "civic_three"]}) == {("civics", "not_allowed")}
    assert codes({**base, "civics": ["civic_one"]}) == {("civics", "civic_count")}
    assert codes({**base, "origin": "origin_machine"}) == {("origin", "not_allowed")}
    species = lambda **changes: {**base, "species": {**base["species"], **changes}}  # noqa: E731
    assert codes(species(traits=["trait_organic", "trait_adaptive", "trait_intelligent"])) == {("traits", "trait_points")}
    assert ("traits", "trait_conflict") in codes(species(traits=["trait_organic", "trait_adaptive", "trait_nonadaptive"]))
    assert ("species", "not_allowed") in codes(species(**{"class": "MACHINE"}, portrait="bot", traits=["trait_machine_unit"]))
    assert codes({**base, "name": " "}) == {("name", "required")}


def test_saved_setups_keep_only_catalog_values():
    store = {}
    service = SimpleNamespace(store=SimpleNamespace(get=lambda ns, key, default=None: store.get((ns, key), default),
                                                    put=lambda ns, key, value: store.__setitem__((ns, key), value)))
    save = lambda **config: single_player.change_configs(service, {"action": "config_save", "config": config}, set())  # noqa: E731
    first = save(name="Small", empire="humans1", values={"galaxy_size": "small"})["configs"]
    assert [(c["name"], c["values"]["galaxy_size"]) for c in first] == [("Small", "small")]
    renamed = save(id=first[0]["id"], name="Tiny", empire="humans1", values={"galaxy_size": "tiny"})["configs"]
    assert [(c["id"], c["name"]) for c in renamed] == [(first[0]["id"], "Tiny")]
    with pytest.raises(ValueError):
        save(name="Bad", empire="humans1", values={"galaxy_size": "enormous-beyond-the-catalog"})
    with pytest.raises(ValueError):
        save(name="", empire="humans1", values={})
    single_player.remember_launch(service, {"empire": "humans2", "values": {}, "randomize": {}}, set())
    assert [c["id"] for c in single_player.saved_configs(service)] == [first[0]["id"], "last"]
    single_player.remember_launch(service, {"empire": "humans1", "config_id": first[0]["id"]}, set())
    assert single_player.saved_configs(service)[0]["last_used_at"]
    assert single_player.change_configs(service, {"action": "config_delete", "config_id": first[0]["id"]}, set())["configs"][0]["id"] == "last"
