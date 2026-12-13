# Survey candidates on the real 2200.01.01 player-click reference save.
#
# The player issued the survey order fleet 1 -> system 130 at game start even
# though system 130 is absent from galactic_object.discovery: frontier systems
# live under country.terra_incognita.systems.  Candidates must therefore follow
# the player's known strategic map, not the discovered_systems list alone.
from pathlib import Path

import pytest

from iag.rules.saved_expansion import SavedExpansionCandidates
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.fleet_profiles import extract_fleet_profiles
from iag.stellaris.state.state_index import WorldStateIndex


def _reference_save():
    for parent in Path(__file__).resolve().parents:
        path = parent / ".ogas-team/shared/player-click-reference/survey-system/before.sav"
        if path.exists():
            return path
    pytest.skip("External player-click-reference survey-system fixture is not installed")


@pytest.fixture(scope="module")
def reference():
    save = read_save(_reference_save())
    index = WorldStateIndex(save["gamestate"])
    profile = extract_fleet_profiles(save["gamestate"], owner=0, state_index=index)
    return save, index, profile


class MutatedIndex:
    """WorldStateIndex with per-row overrides for negative-control replays."""

    def __init__(self, index, overrides):
        self._index = index
        self._overrides = {name: dict(rows) for name, rows in overrides.items()}

    def _table(self, name):
        return {**self._index.numeric_map(name), **self._overrides.get(name, {})}

    def numeric_map(self, name):
        return self._table(name)

    def optional_numeric_map(self, name):
        return self._table(name)

    def __getattr__(self, name):
        return getattr(self._index, name)


def _candidates(index, profile):
    provider = SavedExpansionCandidates(index, 0, {"military": profile}, dict)
    return provider.candidates("survey_system"), provider


def test_player_click_pair_is_a_saved_candidate(reference):
    """Fleet 1 -> system 130 is the exact pair the player clicked at 2200.01.01."""
    save, index, profile = reference
    assert save["date"] == "2200.01.01"
    rows, provider = _candidates(index, profile)
    pairs = [row[0] for row in rows]
    assert {"fleet_id": 1, "system_id": 130} in pairs
    # Only terra-incognita frontier systems are selectable; surveyed home system
    # 0 and every hidden galactic_object row stay out of the candidate list.
    assert pairs == [{"fleet_id": 1, "system_id": system} for system in (110, 130, 287, 365)]
    for _, evidence in rows:
        assert evidence["survey_progress"] == "incomplete"
        assert evidence["hyperlane_jumps"] == 1
    assert provider.unstaffed == []


def test_unreachable_known_system_is_not_a_candidate(reference):
    """Removing every recorded edge to 130 must drop it while others remain."""
    _, index, profile = reference
    galactic = index.numeric_map("galactic_object")
    overrides = {"galactic_object": {
        system: block.replace("to=130", "to=4294967295")
        for system, block in galactic.items() if block and "to=130" in block
    }}
    assert set(overrides["galactic_object"]) == {0, 87, 287}
    systems = [dict(row) for row in profile["systems"]]
    for row in systems:
        row["hyperlane_neighbors"] = [n for n in row.get("hyperlane_neighbors", ()) if n != 130]
    domain = {"military": {**profile, "systems": systems}}
    provider = SavedExpansionCandidates(MutatedIndex(index, overrides), 0, domain, dict)
    pairs = [row[0] for row in provider.candidates("survey_system")]
    assert {"fleet_id": 1, "system_id": 130} not in pairs
    assert {"fleet_id": 1, "system_id": 287} in pairs


def test_foreign_fleet_cannot_survey(reference):
    """Fleet 1 outside the country's owned_fleets produces no candidates."""
    _, index, profile = reference
    country = index.numeric_map("country")[0]
    mutated = country.replace("\t\t\t\t\tfleet=1\n", "\t\t\t\t\tfleet=4294967295\n", 1)
    assert mutated != country
    rows, _ = _candidates(MutatedIndex(index, {"country": {0: mutated}}), profile)
    assert rows == []


def test_unstaffed_science_fleet_is_excluded(reference):
    """A ready science fleet without a scientist lands in needs_scientist only."""
    _, index, profile = reference
    fleets = [dict(row) for row in profile["fleets"]]
    science = next(row for row in fleets if row["fleet_id"] == 1)
    science["leader_ids"] = []
    domain = {"military": {**profile, "fleets": fleets}}
    provider = SavedExpansionCandidates(index, 0, domain, dict)
    assert provider.candidates("survey_system") == []
    assert provider.unstaffed == [1]


def test_fully_surveyed_system_is_excluded(reference):
    """Recording every body of 130 in surveyed_deposit_holders removes it."""
    _, index, profile = reference
    country = index.numeric_map("country")[0]
    holder = "\n\t\t\t{\n\t\t\t\ttype=0\n\t\t\t\tid=%d\n\t\t\t}\n"
    anchor = "\n\t\t\t{\n\t\t\t\ttype=0\n\t\t\t\tid=1\n\t\t\t}\n"
    added = "".join(holder % planet for planet in range(150, 163))
    mutated = country.replace(anchor, added + anchor, 1)
    assert mutated != country
    rows, _ = _candidates(MutatedIndex(index, {"country": {0: mutated}}), profile)
    pairs = [row[0] for row in rows]
    assert {"fleet_id": 1, "system_id": 130} not in pairs
    assert {"fleet_id": 1, "system_id": 110} in pairs
