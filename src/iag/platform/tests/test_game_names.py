import json
import zipfile

from iag.platform.game_names import game_names, name_sources
from iag.platform.service import PlatformService
from iag.platform.tests.test_bridge import fixture, write_fixture
from iag.stellaris.state.saved_names import name_projection, resolve_saved_object_name


def write_localisation(root, language, text, stem="names"):
    target = root / "localisation" / language / f"{stem}_l_{language}.yml"
    target.parent.mkdir(parents=True)
    target.write_text(text, encoding="utf-8")


def test_active_dlc_and_mod_order_with_english_fallback(tmp_path):
    game, mod_a, mod_b = (tmp_path / name for name in ("game", "mod_a", "mod_b"))
    write_localisation(game, "english", 'NAME_Example:0 "English fallback"\n')
    write_localisation(game, "simp_chinese", 'NAME_Dlc: "本体"\n')
    write_localisation(mod_a, "simp_chinese", 'NAME_Mod: "前置模组"\n', "mod_a")
    write_localisation(mod_b, "simp_chinese", 'NAME_Mod: "后置模组"\n', "mod_b")
    dlc = game / "dlc" / "dlc_fixture"
    dlc.mkdir(parents=True)
    (dlc / "dlc_fixture.dlc").write_text(
        'name="Fixture DLC"\narchive="dlc/dlc_fixture/dlc_fixture.zip"\n', encoding="utf-8"
    )
    with zipfile.ZipFile(dlc / "dlc_fixture.zip", "w") as archive:
        archive.writestr("localisation/simp_chinese/names_l_simp_chinese.yml", 'NAME_Dlc: "启用的 DLC"')
    manifest = tmp_path / "dlc_load.json"
    manifest.write_text(json.dumps({"disabled_dlcs": [], "enabled_mods": []}), encoding="utf-8")
    settings = {"enabled_mods": [str(mod_a), str(mod_b)], "dlc_load_path": str(manifest)}
    localized = game_names(name_sources(game, settings, ("Fixture DLC",)), "zh-CN")
    assert localized == {"NAME_Example": "English fallback", "NAME_Dlc": "启用的 DLC", "NAME_Mod": "后置模组"}
    manifest.write_text(json.dumps({"disabled_dlcs": ["dlc/dlc_fixture/dlc_fixture.dlc"], "enabled_mods": []}),
                        encoding="utf-8")
    assert game_names(name_sources(game, settings, ("Fixture DLC",)), "zh-CN")["NAME_Dlc"] == "本体"
    assert game_names(name_sources(game, settings, ()), "zh-CN")["NAME_Dlc"] == "本体"


def test_alias_and_composite_preserve_literal_components():
    name = {"key": "%ADJ%", "variables": {"1": {"key": "Noble", "variables": {
        "1": {"key": "%ADJECTIVE%", "variables": {"adjective": {"key": "SPEC_Varl"},
                                                 "1": {"key": "My_Custom", "literal": True}}}
    }}}}
    labels = {"Noble": "高贵", "SPEC_Varl": "瓦尔", "adj_format": "adj$1$",
              "EMPIRE_DESIGN_test": "$NAME_Realm$", "NAME_Realm": "圣约国"}
    assert resolve_saved_object_name(name, labels.get)[0] == "高贵瓦尔My_Custom"
    assert resolve_saved_object_name({"key": "EMPIRE_DESIGN_test"}, labels.get)[0] == "圣约国"
    assert resolve_saved_object_name({"key": "HUMAN1_FLEET_missing"}, labels.get)[0] is None


def test_2384_empire_templates_resolve_per_key_across_languages_and_content(tmp_path):
    # Name trees from the 2384.01.25 feedback save. The fixture omits the
    # Chinese alias and one adjective to exercise fallback inside a name.
    game, mod = tmp_path / "game", tmp_path / "mod"
    write_localisation(game, "english", """
        EMPIRE_DESIGN_zrobots_machine_age: "$NAME_Extractorate$"
        NAME_Extractorate: "Yorphian Extractorate"
        Great: "Great"
        SPEC_Refusoritor: "Refusoritor"
        Autocracy: "Autocracy"
        adj_format: "adj $1$"
    """)
    write_localisation(game, "simp_chinese", """
        NAME_Extractorate: "约迩伏开采领"
        Great: "伟大"
        Autocracy: "独裁政府"
        adj_format: "adj$1$"
    """)
    write_localisation(mod, "simp_chinese", 'SPEC_Refusoritor: "雷夫索里特"', "species")
    alias = {"key": "EMPIRE_DESIGN_zrobots_machine_age"}
    compound = {"key": "%ADJ%", "variables": {"1": {"key": "Great", "variables": {
        "1": {"key": "%ADJECTIVE%", "variables": {
            "adjective": {"key": "SPEC_Refusoritor"}, "1": {"key": "Autocracy"},
        }},
    }}}}
    literal = {"key": "Great", "literal": True}

    def names(locale, mods):
        layers = name_sources(game, {"enabled_mods": mods}, ())
        catalog = game_names(layers, locale)
        return [name_projection(tree, catalog)["name"] for tree in (alias, compound, literal)]

    assert names("zh-CN", []) == ["约迩伏开采领", "伟大Refusoritor独裁政府", "Great"]
    assert names("zh-CN", [mod]) == ["约迩伏开采领", "伟大雷夫索里特独裁政府", "Great"]
    assert names("en", [mod]) == ["Yorphian Extractorate", "Great Refusoritor Autocracy", "Great"]


def test_ship_name_with_unknown_generated_prefix_still_shows_localized_name_and_suffix():
    tree = {"key": "PREFIX_NAME_FORMAT", "variables": {
        "PREFIX": {"key": "%ACRONYM%", "variables": {"base": {"key": "AUTO_EMPIRE"}}},
        "NAME": {"key": "SUFFIX_NAME_FORMAT", "variables": {
            "NAME": {"key": "FUN2_SHIP_Yehm-Putrieeg"}, "SUFFIX": {"key": "XXIV", "literal": True},
        }},
    }}
    name = name_projection(tree, {"PREFIX_NAME_FORMAT": "$PREFIX$$NAME$",
                                  "SUFFIX_NAME_FORMAT": "$NAME$$SUFFIX$",
                                  "FUN2_SHIP_Yehm-Putrieeg": "普特里格菌舟"})
    assert name == {"name": "普特里格菌舟XXIV", "name_key": "PREFIX_NAME_FORMAT",
                    "saved_name": tree, "name_resolution": "partial"}


def test_language_refreshes_named_projections_without_rebinding(tmp_path, monkeypatch):
    game = tmp_path / "game"
    write_localisation(game, "english", 'NAME_Empire: "Fixture concord"\nNAME_Fleet: "Home Guard"\n')
    write_localisation(game, "simp_chinese", 'NAME_Empire: "测试协约"\nNAME_Fleet: "守备舰队"\n')
    monkeypatch.setattr("iag.platform.observation.detect_game_root", lambda settings: game)
    save = write_fixture(tmp_path / "saves")
    meta, state = fixture.build("2231.04.12", True)
    state = state.replace('name={ key="Synthetic Fixture Concord" }', 'name={ key="NAME_Empire" }')
    state = state.replace('name={ key="Home Guard" }', 'name={ key="NAME_Fleet" }')
    with zipfile.ZipFile(save, "w") as archive:
        archive.writestr("meta", meta)
        archive.writestr("gamestate", state)
    service = PlatformService(tmp_path / "data")
    try:
        service.save_settings({"save_path": str(save), "player_language": "en", "read_launcher_order": False})
        service.observe()
        service.bridge.confirm({"country_id": 0})
        service.select_empires({"manage_player": True, "player_country_id": 0, "ai_country_ids": [1]})
        service.store.put("config/" + service.session_id, "0", {
            "execution_authorized": True, "allowed_actions": ["start_research"]
        })
        before = service.bridge.overview()
        galaxy = service.bridge.galaxy()
        selection = service.empire_selection()
        service.save_settings({"player_language": "zh-CN"})
        after = service.bridge.overview()
        localized = service.bridge.galaxy(galaxy["geometry_key"])
        assert before["identity"]["name"] == "Fixture concord"
        assert after["identity"]["name"] == "测试协约"
        assert before["identity"]["saved_name"] == after["identity"]["saved_name"] == {"key": "NAME_Empire"}
        assert before["identity"]["country_id"] == after["identity"]["country_id"] == 0
        assert before["identity"]["confirmed_at"] == after["identity"]["confirmed_at"]
        assert before["observation"] == after["observation"]
        assert before["governance"] == after["governance"]
        assert service.empire_selection() == selection
        assert any(row["name"] == "守备舰队" for row in localized["dynamic"]["fleets"])
    finally:
        service.close()
