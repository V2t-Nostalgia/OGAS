"""Real-save regression for special project candidates, measurement and effects (T-231.10).

Corpus (real player clicks on the r730 game instance, captured by Sol S):

- ``r730-evidence/project/before.sav`` / ``after.sav``: the player cancelled
  DPORTAL_PROJECT_SCIENCE (project id 2) and then started it again. The after
  save shows the project occupying the physics_queue head while the displaced
  technology moved to the second position (``project-ui-full-tree-delta.json``).
- ``shared/player-click-reference/build-colony-ship/before.sav``: project 12
  (CARAVAN_HULK_PROJECT) serializes ``days_left=3240`` yet sits in no research
  queue — proof that ``days_left`` is a timeout countdown, not an in-research
  marker.
- ``shared/player-click-reference/build-outpost/before.sav``: the original game
  in which project 2 is already being researched; it must never be offered as
  a start candidate.

These tests read the real save bytes unmodified; they are skipped when the
corpus is absent and never fabricate stand-ins. They verify save-side start
only: no completion-event semantics and no Native execution success.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from iag.stellaris.execution import player_science_actions as actions
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.state_index import WorldStateIndex

BEFORE_SHA256 = "8a2b4495c3812dfd6b7505f2cab3117d380e7fa589361bee5b5c790957775fa3"
AFTER_SHA256 = "889e44684cacea88215934d474cbf9c97f1b4db976aac495fcc7f152d3d784f8"
DPORTAL_PROJECT_ID = 2
CARAVAN_PROJECT_ID = 12
LYSATOR_PROJECT_ID = 10
OWNER = 0


def _s2_root():
    env = os.environ.get("OGAS_T231_PROJECT_EVIDENCE_ROOT")
    candidates = []
    if env:
        candidates.append(Path(env))
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / ".ogas-team" / "theaters" / "actions" / "S-2"
        if (candidate / "r730-evidence" / "project" / "before.sav").exists():
            candidates.append(candidate)
            break
    for root in candidates:
        if (root / "r730-evidence" / "project" / "before.sav").exists():
            return root
    return None


def _shared_root():
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / ".ogas-team" / "shared" / "player-click-reference"
        if candidate.exists():
            return candidate
    return None


@pytest.fixture(scope="module")
def s2_root():
    root = _s2_root()
    if root is None:
        pytest.skip("r730 project evidence corpus is unavailable")
    return root


@pytest.fixture(scope="module")
def shared_root():
    root = _shared_root()
    if root is None:
        pytest.skip("shared player-click reference corpus is unavailable")
    return root


@pytest.fixture(scope="module")
def dportal_before(s2_root):
    return read_save(s2_root / "r730-evidence" / "project" / "before.sav")


@pytest.fixture(scope="module")
def dportal_after(s2_root):
    return read_save(s2_root / "r730-evidence" / "project" / "after.sav")


@pytest.fixture(scope="module")
def colony_ship_save(shared_root):
    return read_save(shared_root / "build-colony-ship" / "before.sav")


@pytest.fixture(scope="module")
def outpost_save(shared_root):
    return read_save(shared_root / "build-outpost" / "before.sav")


def _index(save):
    return WorldStateIndex(save["gamestate"])


def _saved_shell(save, index):
    return SimpleNamespace(
        actor=OWNER,
        same_version=True,
        visible={"snapshot_id": save["name"], "game_date": save["date"]},
        snapshot=SimpleNamespace(index=index),
    )


def _project_candidates(save):
    result = actions.candidates("start_special_project", _saved_shell(save, _index(save)))
    assert result["status"] == "observed"
    return result


class TestCorpusIntegrity:
    def test_r730_pair_hashes_match_task_brief(self, dportal_before, dportal_after):
        assert dportal_before["sha256"] == BEFORE_SHA256
        assert dportal_after["sha256"] == AFTER_SHA256

    def test_saves_are_unmodified_after_indexing(self, dportal_before, dportal_after):
        for save, expected in ((dportal_before, BEFORE_SHA256), (dportal_after, AFTER_SHA256)):
            assert hashlib.sha256(save["path"].read_bytes()).hexdigest() == expected

    def test_ui_delta_documents_the_real_click_transition(self, s2_root):
        delta_path = s2_root / "project-ui-full-tree-delta.json"
        if not delta_path.exists():
            pytest.skip("project-ui-full-tree-delta.json is absent from the corpus")
        delta = json.loads(delta_path.read_text(encoding="utf-8"))
        assert delta["before"]["sha256"] == BEFORE_SHA256
        assert delta["after"]["sha256"] == AFTER_SHA256
        changes = {(row["path"], row["kind"]): row for row in delta["changes"]}
        head = changes[("/country/0/tech_status/physics_queue/__block__#0/special_project", "added")]
        assert head["after"] == "2"
        assert ("/country/0/tech_status/physics_queue/__block__#1", "added") in changes
        status = changes[("/country/0/events/special_project/status", "added")]
        assert status["after"] == "in_progress"


class TestRealMeasure:
    def test_cancelled_project_has_no_research_queue_positions(self, dportal_before):
        measured = actions.measure("start_special_project", {"special_project_id": DPORTAL_PROJECT_ID},
                                   OWNER, _index(dportal_before))
        assert measured is not None
        project = measured["project"]
        assert project["id"] == DPORTAL_PROJECT_ID
        assert project["type"] == "DPORTAL_PROJECT_SCIENCE"
        assert project["scope_type"] == "planet"
        assert project["scope_id"] == 159
        assert measured["research_queue_positions"] == []

    def test_started_project_measures_physics_queue_head(self, dportal_after):
        measured = actions.measure("start_special_project", {"special_project_id": DPORTAL_PROJECT_ID},
                                   OWNER, _index(dportal_after))
        assert measured is not None
        assert measured["research_queue_positions"] == [{"area": "physics", "position": 0}]
        assert measured["project"]["type"] == "DPORTAL_PROJECT_SCIENCE"
        assert measured["project"]["days_left"] is None

    def test_caravan_timeout_project_measures_days_left_without_queue(self, colony_ship_save):
        measured = actions.measure("start_special_project", {"special_project_id": CARAVAN_PROJECT_ID},
                                   OWNER, _index(colony_ship_save))
        assert measured is not None
        assert measured["project"]["type"] == "CARAVAN_HULK_PROJECT"
        assert measured["project"]["days_left"] == 3240
        assert measured["project"]["scope_type"] == "ambient_object"
        assert measured["research_queue_positions"] == []


class TestRealCandidates:
    def test_cancelled_dportal_project_is_a_candidate(self, dportal_before):
        rows = _project_candidates(dportal_before)["candidates"]
        matches = [row for row in rows if row["parameters"] == {"special_project_id": DPORTAL_PROJECT_ID}]
        assert len(matches) == 1
        evidence = matches[0]["evidence"]
        assert evidence["project_type"] == "DPORTAL_PROJECT_SCIENCE"
        assert evidence["availability_basis"] == "absent_from_owned_technology_research_queues"
        assert evidence["eligibility"] == "owned_save_target_requires_current_native_validation"

    def test_in_progress_dportal_project_is_not_a_candidate(self, dportal_after):
        rows = _project_candidates(dportal_after)["candidates"]
        assert all(row["parameters"] != {"special_project_id": DPORTAL_PROJECT_ID} for row in rows)

    def test_outpost_original_save_already_in_progress_not_a_candidate(self, outpost_save):
        """The untouched original reference save already researches project 2 at the
        physics queue head; starting it again must never be offered."""
        index = _index(outpost_save)
        measured = actions.measure("start_special_project", {"special_project_id": DPORTAL_PROJECT_ID},
                                   OWNER, index)
        assert measured["research_queue_positions"] == [{"area": "physics", "position": 0}]
        rows = actions.candidates("start_special_project", _saved_shell(outpost_save, index))["candidates"]
        assert all(row["parameters"] != {"special_project_id": DPORTAL_PROJECT_ID} for row in rows)

    def test_caravan_timeout_days_left_stays_a_candidate(self, colony_ship_save):
        """days_left is a timeout countdown, not an in-research marker: project 12
        carries days_left=3240 but sits in no research queue, so it remains a valid
        start candidate alongside untimed project 10."""
        rows = actions.candidates("start_special_project",
                                  _saved_shell(colony_ship_save, _index(colony_ship_save)))["candidates"]
        parameters = [row["parameters"] for row in rows]
        assert {"special_project_id": CARAVAN_PROJECT_ID} in parameters
        assert {"special_project_id": LYSATOR_PROJECT_ID} in parameters

    def test_candidates_schema_and_authority(self, dportal_before):
        result = _project_candidates(dportal_before)
        assert result["schema"] == "saved_department_candidates.v1"
        assert result["authority"] == "saved_candidate_requires_current_native_validation"
        assert result["truncated"] is False


class TestRealEffects:
    def _read(self, action_save, before_save, target=None):
        target = target or {"special_project_id": DPORTAL_PROJECT_ID}
        before = actions.measure("start_special_project", target, OWNER, _index(before_save))
        assert before is not None
        posted = {"game_date": before_save["date"], "department_effect_basis": {"before": before}}
        return actions.read_effect("start_special_project", target, OWNER, action_save, posted)

    def test_real_click_pair_confirms_project_started(self, dportal_before, dportal_after):
        evidence = self._read(dportal_after, dportal_before)
        assert evidence["verified"] is True
        assert evidence["effect_stage"] == "project_started"
        assert evidence["reason"] == "department_effect_observed"
        assert evidence["save_sha256"] == AFTER_SHA256
        observed = evidence["observed"]
        assert observed["start_evidence"] == "owned_project_added_at_technology_queue_head_real_click_t231"
        assert observed["project_type"] == "DPORTAL_PROJECT_SCIENCE"
        assert observed["research_queue_positions"] == [{"area": "physics", "position": 0}]

    def test_no_click_pair_stays_unconfirmed(self, dportal_before):
        """Reading the unchanged save must never confirm: the project is still
        absent from every research queue."""
        evidence = self._read(dportal_before, dportal_before)
        assert evidence["verified"] is not True
        assert evidence.get("effect_stage") is None

    def test_already_started_project_is_not_a_second_start(self, dportal_after):
        """before/after both taken from the post-click save: the project was
        already at the queue head, so no new start may be confirmed."""
        evidence = self._read(dportal_after, dportal_after)
        assert evidence["verified"] is not True
        assert evidence.get("effect_stage") != "project_started"

    def test_outpost_original_save_is_not_attributable_to_a_new_start(self, outpost_save):
        evidence = self._read(outpost_save, outpost_save)
        assert evidence["verified"] is not True
        assert evidence.get("effect_stage") != "project_started"

    def test_caravan_timeout_pair_stays_unconfirmed(self, colony_ship_save):
        """An unchanged timed project ticking down must never read as a project start."""
        target = {"special_project_id": CARAVAN_PROJECT_ID}
        before = actions.measure("start_special_project", target, OWNER, _index(colony_ship_save))
        posted = {"game_date": colony_ship_save["date"], "department_effect_basis": {"before": before}}
        evidence = actions.read_effect("start_special_project", target, OWNER, colony_ship_save, posted)
        assert evidence["verified"] is not True
        assert evidence.get("effect_stage") is None
