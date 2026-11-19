from iag.rules.constraints import Evaluator, Scope, World
from iag.rules.decision_facts import RuleSourceBinding
from iag.rules.load_order import build_load_plan
from iag.rules.parser import Node, ParseError
from iag.rules.store import RuleIndex
import pytest


class FixtureParser:
    """Explicit test ASTs; production still uses the existing parser."""

    identity = "decision-fact-fixture-v1"

    def parse(self, text, path=""):
        if text == "invalid":
            raise ParseError("fixture parse failure")
        if path.endswith(".mod"):
            return (Node("name", value="fixture"), Node("path", value=text))
        return (Node("factory", children=(Node("cost", value=text),)),)


def build(tmp_path, duplicate=False, mod=True):
    game = tmp_path / "game"
    folder = game / "common" / "buildings"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "base.txt").write_text("100", encoding="utf-8")
    mods = []
    if mod:
        content = tmp_path / "mod"
        (content / "common" / "buildings").mkdir(parents=True, exist_ok=True)
        (content / "common" / "buildings" / "override.txt").write_text(
            "200", encoding="utf-8"
        )
        if duplicate:
            (content / "common" / "buildings" / "other.txt").write_text(
                "300", encoding="utf-8"
            )
        descriptor = tmp_path / "test.mod"
        descriptor.write_text(content.as_posix(), encoding="utf-8")
        mods.append(descriptor)
    parser = FixtureParser()
    return RuleIndex(
        load_plan=build_load_plan(
            game,
            parser,
            enabled_mods=mods,
            read_launcher_order=False,
            game_version="4.5.2",
        ),
        parser=parser,
    )


def test_real_rule_index_override_and_version_binding(tmp_path):
    index = build(tmp_path)
    try:
        binding = RuleSourceBinding.from_index(index, key="factory", family="buildings")
        assert binding.resolution == "resolved"
        assert binding.correspondence == "unknown"
        assert binding.condition == "unknown"
        assert binding.evidence[0].path.startswith("common/buildings/override.txt:")
        assert binding.overrides[0]["certainty"] == "load_order"
        assert (
            index.definition_nodes(binding.definition_ids[0])[0].children[0].value
            == "200"
        )
        matched = RuleSourceBinding.from_index(
            index,
            key="factory",
            family="buildings",
            recorded_package=index.package.fingerprint,
            recorded_game_version="4.5.2",
        )
        assert matched.correspondence == "matched_recorded_identity"
        mismatch = RuleSourceBinding.from_index(
            index,
            key="factory",
            family="buildings",
            recorded_package=index.package.fingerprint,
            recorded_game_version="4.4",
        )
        assert mismatch.correspondence == "conflict"
        assert "engine_loaded" not in matched.model_dump()
    finally:
        index.close()


def test_same_layer_ambiguity_is_not_hidden_by_winner(tmp_path):
    index = build(tmp_path, duplicate=True)
    try:
        result = RuleSourceBinding.from_index(index, key="factory", family="buildings")
        assert result.resolution == "conflict"
        assert result.warnings
        assert len(result.overrides) == 2
        assert (
            RuleSourceBinding.from_index(
                index, key="missing", family="buildings"
            ).resolution
            == "unknown"
        )
    finally:
        index.close()


def test_content_change_invalidates_package_at_same_path(tmp_path):
    index = build(tmp_path)
    before = index.package.fingerprint
    index.close()
    path = tmp_path / "mod/common/buildings/override.txt"
    path.write_text("250", encoding="utf-8")
    parser = FixtureParser()
    index = RuleIndex(
        load_plan=build_load_plan(
            tmp_path / "game",
            parser,
            enabled_mods=[tmp_path / "test.mod"],
            read_launcher_order=False,
            game_version="4.5.2",
        ),
        parser=parser,
    )
    try:
        assert index.package.fingerprint != before
        result = RuleSourceBinding.from_index(
            index,
            key="factory",
            family="buildings",
            recorded_package=before,
            recorded_game_version="4.5.2",
        )
        assert result.correspondence == "conflict"
    finally:
        index.close()


def test_existing_evaluator_unknown_preserved(tmp_path):
    index = build(tmp_path)
    try:
        evaluation = Evaluator(World()).evaluate(
            (Node("unrecovered_trigger", value="yes"),), Scope(None)
        )
        binding = RuleSourceBinding.from_index(
            index, key="factory", family="buildings", evaluation=evaluation
        )
        assert binding.condition == "unknown"
        assert binding.condition_unknowns == evaluation.unknown
        assert binding.condition_unknowns
    finally:
        index.close()


def test_parse_errors_preserve_unknown_resolution(tmp_path):
    original = build(tmp_path)
    original.close()
    (tmp_path / "mod/common/buildings/override.txt").write_text(
        "invalid", encoding="utf-8"
    )
    parser = FixtureParser()
    index = RuleIndex(
        load_plan=build_load_plan(
            tmp_path / "game",
            parser,
            enabled_mods=[tmp_path / "test.mod"],
            read_launcher_order=False,
            game_version="4.5.2",
        ),
        parser=parser,
    )
    try:
        binding = RuleSourceBinding.from_index(index, key="factory", family="buildings")
        assert binding.resolution == "unknown"
        assert binding.parse_errors
    finally:
        index.close()


@pytest.mark.parametrize("path,expected", [
    ("events/biogenesis_events.txt", "resolved"),
    ("common/edicts/99_README_EDICTS.txt", "resolved"),
    ("common/HOW_TO_MAKE_NEW_SHIPS.txt", "resolved"),
    ("common/scripted_effects/shroud.txt", "resolved"),
    ("common/buildings/missing_override.txt", "unknown"),
    ("common/inline_scripts/missing.txt", "unknown"),
    ("common/scripted_variables/missing.txt", "unknown"),
])
def test_definition_resolution_scopes_parse_failures_without_discarding_evidence(tmp_path, path, expected):
    original = build(tmp_path, mod=False)
    original.close()
    bad = tmp_path / "game" / path
    bad.parent.mkdir(parents=True, exist_ok=True)
    bad.write_text("invalid", encoding="utf-8")
    index = build(tmp_path, mod=False)
    try:
        result = RuleSourceBinding.from_index(index, key="factory", family="buildings")
        assert result.resolution == expected
        assert result.correspondence == "unknown"
        assert len(result.parse_errors) == 1
        assert result.parse_errors[0]["relative_path"] == path
        assert index.package.status == "degraded"
    finally:
        index.close()
