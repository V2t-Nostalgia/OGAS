import json

from iag.rules.parser import Node, nodes_to_json
from iag.rules.service import RuleService


class Parser:
    identity = "events-ordered-ast-fixture"

    def parse(self, text, path=""):
        return tuple(Node.from_json(row) for row in json.loads(text))


def write(root, relative, material):
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(material, encoding="utf-8")


def test_options_keep_effective_order_conditions_and_localized_keys(tmp_path):
    base, mod = tmp_path / "base", tmp_path / "mod"
    n = Node
    first = n("option", children=(n("name", value="event.accept"),
        n("allow", children=(n("has_resource", children=(n("energy", operator=">=", value="50"),)),)),
        n("if", children=(n("limit", children=(n("has_authority", value="auth_democratic"),)),
            n("add_resource", children=(n("energy", value="100"),)),
            n("country_event", children=(n("id", value="sample.2"),)),
            n("set_country_flag", value="accepted")))))
    second = n("option", children=(n("name", value="event.decline"),
        n("add_modifier", children=(n("modifier", value="temporary_cost"), n("days", value="30")))))

    def definition(*options):
        return nodes_to_json((n("country_event", children=(n("id", value="sample.1"),
                              n("title", value="event.name"), *options)),))

    write(base, "events/event.txt", definition(first, second))
    write(mod, "events/event.txt", definition(second, first))
    write(base, "localisation/english/event_l_english.yml", 'l_english:\n event.name:0 "Message"\n event.accept: "Agree"\n'
          ' event.hint: "§GQuiet§!"\n event.dynamic: "Encounter in [This.System.GetName]"\n')
    write(base, "localisation/simp_chinese/event_l_simp_chinese.yml", 'l_simp_chinese:\n event.name:0 "原版标题"\n event.accept: "接受"\n')
    write(mod, "localisation/simp_chinese/mod_l_simp_chinese.yml", 'l_simp_chinese:\n event.name:0 "模组标题"\n')
    write(base, "common/situations/situation.txt", nodes_to_json((n("situation_sample", children=(
        n("approach", children=(n("name", value="event.accept"), n("potential", children=(n("always", value="yes"),)))),
    )),)))
    fingerprints = []
    for mods, ordinal, label in (([], 0, "原版标题"), ([mod], 1, "模组标题")):
        with RuleService(game_root=base, enabled_mods=mods, read_launcher_order=False,
                         game_version="4.6.0", parser=Parser()) as service:
            rules = service.event_choices
            result = rules.event("sample.1", "zh-CN")
            assert result["title"]["text"] == label
            assert rules.event("sample.1", "en")["title"]["text"] == "Message"
            assert rules.event("sample.1", None)["title"] is None
            kind, title, display = rules.event_labels("sample.1", "zh-CN")
            assert kind == "country_event"
            assert title == label
            assert display[ordinal]["labels"][0]["key"] == "event.accept"
            assert display[ordinal]["labels"][0]["text"] != "event.accept"
            assert display[1 - ordinal]["labels"] == [{"key": "event.decline", "text": "event.decline"}]
            assert all(option["available"] is None for option in display)
            assert rules.display_label("$event.accept$", "en") == "Agree"
            assert rules.display_label("$event.missing$", "en") == "event.missing"
            assert rules.display_label("event.hint", "en") == "Quiet"
            assert rules.display_label("$event.dynamic$", "en") == "event.dynamic"
            assert rules.event_labels("missing.1", "en") == (None, None, [])
            option = result["options"][ordinal]
            assert option["definition_ordinal"] == ordinal
            assert option["text_keys"] == ["event.accept"]
            assert option["labels"][0]["text"] == "接受"
            assert option["conditions"] == ["allow = { has_resource = { energy >= 50 } }"]
            assert [item["kind"] for item in option["effects"]] == ["resources", "followup_event", "flag"]
            assert all(effect["context_path"] == ["if"] for effect in option["effects"])
            assert result["options"][1 - ordinal]["effects"][0]["kind"] == "modifier"
            assert "limit = { has_authority = auth_democratic }" in option["effect_script"][0]
            assert result["availability"] is None
            assert rules.situation("situation_sample", "zh-CN")[0]["available"] is None
            assert rules.event("missing.1", "en") is None
            fingerprints.append(result["effective_ast_sha256"])
    assert len(set(fingerprints)) == 2



def test_event_presentation_translates_known_effects_and_preserves_safety_reasons(tmp_path):
    n = Node
    options = (
        n("option", children=(n("name", value="accept"),
              n("add_resource", children=(n("minerals", value="50"),)),
              n("remove_resource", children=(n("energy", value="5"),)),
              n("if", children=(n("limit", children=(n("always", value="yes"),)),
                    n("add_modifier", children=(n("modifier", value="temporary"), n("days", value="10"))))))),
        n("option", children=(n("name", value="deny"), n("country_event", children=(n("id", value="next.3"),)))),
        n("option", children=(n("name", value="deny"), n("hidden_effect", children=(
            n("declare_war", children=(n("target", value="from"),)),)),)),
        n("option", children=(n("name", value="accept"), n("custom_scripted_effect", value="yes"))),
    )
    body = (n("country_event", children=(n("id", value="colony.5"), n("title", value="title"),
                                       n("desc", value="description"), *options)),
            n("country_event", children=(n("id", value="colony.7"), n("desc", value="dynamic"),
                                       n("after", children=(n("destroy_colony", value="yes"),)), *options[:1])))
    write(tmp_path, "events/event.txt", nodes_to_json(body))
    write(tmp_path, "localisation/english/event_l_english.yml", 'l_english:\n'
          ' title: "Settlement hearing"\n description: "The $title$ begins."\n'
          ' minerals: "Minerals"\n energy: "Energy"\n temporary: "Prosperity"\n'
          ' dynamic: "In [Root.GetName]"\n next.3: "The following day"\n')
    write(tmp_path, "localisation/simp_chinese/event_l_simp_chinese.yml", 'l_simp_chinese:\n'
          ' title: "定居点听证会"\n description: "即将举行$title$。"\n'
          ' minerals: "矿物"\n energy: "能量币"\n temporary: "繁荣"\n next.3: "翌日"\n')
    with RuleService(game_root=tmp_path, game_version="4.6.0", parser=Parser(), read_launcher_order=False) as service:
        rules = service.event_choices
        zh = rules.event_presentation("colony.5", "zh-CN")
        en = rules.event_presentation("colony.5", "en")
        assert zh["body"] == "即将举行定居点听证会。"
        assert en["body"] == "The Settlement hearing begins."
        safe = zh["options"][0]
        assert safe["effect_lines"] == ["获得50 矿物。", "扣除5 能量币。", "按事件条件，可能添加修正「繁荣」（10 天）。"]
        assert safe["hold_reasons"] == []
        assert zh["options"][1]["effect_lines"] == ["触发后续事件「翌日」。", "效果未知。"]
        assert "major_irreversible_effect" in zh["options"][2]["hold_reasons"]
        assert "脚本包含战争动作。" in zh["options"][2]["effect_lines"]
        assert zh["options"][3]["hold_reasons"] == ["unknown_effect"]
        after = rules.event_presentation("colony.7", "en")
        assert after["body_status"] == "runtime_text_unavailable"
        assert "major_irreversible_effect" in after["options"][0]["hold_reasons"]
