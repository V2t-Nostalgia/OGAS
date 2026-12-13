"""The save target uses the ordered rules loaded for the chosen playset."""
import json

import pytest

from iag.rules.parser import Node
from iag.rules.service import RuleService


class PolicyParser:
    identity = "policy-order-fixture"

    def parse(self, text, path=""):
        return tuple(Node.from_json(row) for row in json.loads(text))


def write_nodes(root, path, *nodes):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(json.dumps([node.to_dict() for node in nodes]), encoding="utf-8")


def option(key, disabled=False):
    children = (Node("name", value=key),)
    if disabled:
        children += (Node("potential", children=(Node("always", value="no"),)),)
    return Node("option", children=children)


def test_policy_index_follows_effective_mod_order_and_counts_disabled_entries(tmp_path):
    game, mod = tmp_path / "game", tmp_path / "mod"
    group, key = "economic_policy", "civilian"
    file = "common/policies/base.txt"
    write_nodes(game, "common/inline_scripts/disabled_option.txt", option("disabled", disabled=True))
    write_nodes(game, file, Node(group, children=(
        Node("inline_script", value="disabled_option"), option(key), option("balanced"))))
    write_nodes(mod, file, Node(group, children=(option("balanced"), option("military"), option(key))))
    target = {"policy_group_key": group, "policy_option_key": key}
    options_seen = []
    for playset, expected, ordinal in (
        ([], ("disabled", "civilian", "balanced"), 1),
        ([mod], ("balanced", "military", "civilian"), 2),
    ):
        with RuleService(game_root=game, game_version="4.6.0", parser=PolicyParser(),
                         enabled_mods=playset, read_launcher_order=False) as rules:
            saved = rules.saved_department_actions
            assert saved.policy_option_keys(group) == expected
            visible = {"country_id": 0, "snapshot_id": "fixture", "game_version": "4.6.0",
                       "game_date": "2260.01.01", "domains": {}}
            candidates = saved.bind(None, visible, game, "4.6.0")
            candidates.government = {"policies": {group: {"selected": "balanced", "date": None}}}
            row, = candidates.query("set_empire_policy", target=target)["candidates"]
            assert row["parameters"] == {**target, "policy_option_index": ordinal}
            assert row["evidence"]["rule_load_fingerprint"] == rules.load_plan.fingerprint
            options_seen.append(rules.load_plan.fingerprint)
            assert not candidates.query("set_empire_policy", target={**target, "policy_option_index": 0})["candidates"]
            assert not any(row["parameters"]["policy_option_key"] == "disabled"
                           for row in candidates.query("set_empire_policy")["candidates"])
            with pytest.raises(ValueError, match="absent"):
                candidates.policy_target(group, "invented")
    assert len(set(options_seen)) == 2
