"""Real-save regression for the cross-country construction item id collision.

In the t223zone01 monthly save, construction item 83886084 is AI country 8's
city district, not the player's order. Effect attribution must not confirm the
player's build_district/build_zone from that id. This test reads the real save
bytes; it is skipped when the corpus is absent and never fabricates a stand-in.
"""
from __future__ import annotations

import os
from pathlib import Path

import pytest

from iag.stellaris.execution import player_construction_actions as pca
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.department_action_facts import (
    owned_colony_construction_queue,
    owned_queue_items,
)
from iag.stellaris.state.state_index import WorldStateIndex

AI_COLLISION_ITEM_ID = 83886084
PLAYER_ITEM_ID = 16777218
ZONE_TARGET = {"colony_id": 3221225472, "district_id": 229, "slot_index": 0, "zone_type": "zone_energy"}
DISTRICT_TARGET = {"colony_id": 3221225472, "district_type": "district_city"}
GENERATOR_DISTRICT_TARGET = {"colony_id": 3221225472, "district_type": "district_generator"}


def _corpus_root():
    env = os.environ.get("OGAS_T223_EVIDENCE_ROOT")
    candidates = []
    if env:
        candidates.append(Path(env))
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / ".ogas-team" / "theaters" / "actions" / "S-1"
        if (candidate / "desktop-evidence").exists():
            candidates.append(candidate)
            break
    for root in candidates:
        if (root / "desktop-evidence" / "t223zone01").exists():
            return root
    return None


@pytest.fixture(scope="module")
def monthly_save():
    root = _corpus_root()
    if root is None:
        pytest.skip("t223zone01 desktop evidence corpus is unavailable")
    path = (root / "desktop-evidence" / "t223zone01" / "runs" / "t223zone01"
            / "out" / "monthly_build_zone.sav")
    if not path.exists():
        pytest.skip("monthly build_zone save is absent at %s" % path)
    return read_save(path)


@pytest.fixture(scope="module")
def index(monthly_save):
    return WorldStateIndex(monthly_save["gamestate"])


def test_corpus_facts_collision_id_belongs_to_ai_country(index):
    """Raw corpus fact check: id 83886084 is a foreign city-district item."""
    from iag.stellaris.state.fleet_profiles import integer_scalar
    items = index.construction_items()
    collision = items.get(AI_COLLISION_ITEM_ID)
    assert collision is not None, "corpus expectation: item 83886084 exists in the monthly save"
    assert integer_scalar(collision, "paying_country") == 8
    assert integer_scalar(collision, "queue") != 3221225472
    player = items.get(PLAYER_ITEM_ID)
    assert player is not None, "corpus expectation: player zone item exists in the monthly save"
    assert integer_scalar(player, "paying_country") == 0
    assert integer_scalar(player, "queue") == 3221225472


def test_owned_queue_items_excludes_collision_id(index):
    """paying_country and queue constraints: the foreign item never enters the owned list."""
    queue = owned_colony_construction_queue(index, 0, 3221225472)
    assert queue == 3221225472
    items = owned_queue_items(index, 0, queue)
    assert items is not None
    ids = [row["item_id"] for row in items]
    assert AI_COLLISION_ITEM_ID not in ids
    assert PLAYER_ITEM_ID in ids


def test_measure_zone_target_matches_player_item_not_collision(index):
    measured = pca.measure("build_zone", ZONE_TARGET, 0, index)
    assert measured is not None
    assert measured["queue_items"] == [PLAYER_ITEM_ID]
    assert AI_COLLISION_ITEM_ID not in measured["queue_items"]
    assert AI_COLLISION_ITEM_ID not in measured["pending_target_items"]


def test_measure_build_district_cannot_confirm_from_collision_id(index):
    """The foreign city-district item must never satisfy a player build_district target."""
    measured = pca.measure("build_district", DISTRICT_TARGET, 0, index)
    assert measured is not None
    assert AI_COLLISION_ITEM_ID not in measured["queue_items"]
    assert measured["queue_items"] == []


def test_read_effect_zone_under_construction_without_collision_attribution(monthly_save, index):
    before = pca.measure("build_zone", ZONE_TARGET, 0, index)
    assert before is not None
    basis_before = dict(before)
    basis_before["queue_items"] = []
    basis_before["pending_target_items"] = []
    posted = {"game_date": "2205.01.01", "department_effect_basis": {"before": basis_before}}
    evidence = pca.read_effect("build_zone", ZONE_TARGET, 0, monthly_save, posted)
    assert evidence["verified"] is True
    assert evidence["effect_stage"] == "construction_in_progress"
    after = evidence["observed"]["after"]
    assert after["orders"][0]["item_id"] == PLAYER_ITEM_ID
    assert after["orders"][0]["progress"] > 0
    assert after["queue_items"] == [PLAYER_ITEM_ID]
    assert AI_COLLISION_ITEM_ID not in after["queue_items"]


def test_read_effect_build_district_not_confirmed_in_collision_monthly(monthly_save, index):
    """A build_district request measured against this monthly save must not be
    confirmed as order_recorded: no player district order exists there."""
    before = pca.measure("build_district", GENERATOR_DISTRICT_TARGET, 0, index)
    assert before is not None
    basis_before = dict(before)
    basis_before["queue_items"] = []
    basis_before["pending_target_items"] = []
    posted = {"game_date": "2205.01.01", "department_effect_basis": {"before": basis_before}}
    evidence = pca.read_effect("build_district", GENERATOR_DISTRICT_TARGET, 0, monthly_save, posted)
    after = evidence["observed"]["after"]
    assert AI_COLLISION_ITEM_ID not in after["queue_items"]
    assert evidence.get("effect_stage") != "order_recorded"
