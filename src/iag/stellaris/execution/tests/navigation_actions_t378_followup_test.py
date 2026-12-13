"""Prepared receipt-only cases. NOT executed by the T378.39 worker."""
from iag.stellaris.execution.navigation_actions_t378_followup import (
    mission_key, mission_declared_match,
)


def test_nested_selected_mission_exact_literal_key():
    # Synthetic serializer-shape fixture, not a real runtime scene/key.
    saved = [("mission", "fixture.selected_key"), ("progress", "123.000")]
    assert mission_key(saved) == "fixture.selected_key"
    assert mission_declared_match(
        {"mission": "fixture.selected_key"}, {"mission": saved}) is True


def test_progress_and_other_fields_are_not_declared_effects():
    for progress in ("0", "19", "12345"):
        assert mission_declared_match(
            {"mission": "fixture.selected_key"},
            {"mission": [("mission", "fixture.selected_key"), ("progress", progress)],
             "unrelated": "changed"}) is True


def test_missing_different_or_ambiguous_key_remains_unconfirmed():
    for value in (None, "", "fixture.selected_key", [],
                  [("progress", "1")],
                  [("mission", "fixture.other_key")],
                  [("mission", [])],
                  [("mission", "fixture.selected_key"),
                   ("mission", "fixture.selected_key")]):
        assert mission_declared_match(
            {"mission": "fixture.selected_key"}, {"mission": value}) is None


def test_no_after_save_is_unknown():
    assert mission_declared_match({"mission": "fixture.selected_key"}, None) is None


def test_retained_462_observation_station_selected_key():
    """Actual t373a02 fixture; never a request or claim of a new save effect."""
    import os
    import zipfile
    from pathlib import Path
    import pytest
    from iag.stellaris.state.state_index import WorldStateIndex
    from iag.stellaris.game_knowledge import parse_clausewitz

    path = os.environ.get("OGAS_T378_MISSION_SAVE")
    if not path:
        pytest.skip("parent supplies the retained t373a02 after-save")
    with zipfile.ZipFile(Path(path)) as z:
        index = WorldStateIndex(z.read("gamestate").decode("utf-8-sig"))
    # Both fullref and key are observations in RETAINED_GROUPS_2220.json.
    row = parse_clausewitz(index.optional_numeric_map("fleet")[825],
                           preserve_anonymous=True)
    saved = [v for k, v in row if k == "mission"]
    assert len(saved) == 1
    assert mission_key(saved[0]) == "passive_observation"
