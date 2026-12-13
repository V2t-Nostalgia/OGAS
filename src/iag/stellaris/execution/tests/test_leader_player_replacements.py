"""Real player-click before/after save regressions for occupied-post leader replacement.

Each reference pair under ``shared/player-click-reference/`` was captured while a
player replaced an already occupied post with one click: the game performs the
swap in a single assign command, no explicit fire/dismiss precedes it, and the
previous occupant stays hired inside ``owned_leaders``.

Observed reference facts (recorded 2026-11-29, save date 2207.07.01, country 0):
- ``assign-planet-governor``: colony 3221225472 (planet 3) swaps leader 128 ->
  369098753; leader 128 keeps council seat 23 and leaves the planet post.
- ``assign-council-seat``: council position 23 (councilor_state) swaps leader
  128 -> 369098753; leader 369098753 keeps its planet 3 governorship.
- ``assign-scientist``: science ship 1 (fleet 1) swaps leader 352321541 -> 327;
  leader 352321541 keeps council seat 22 and leaves the ship post.

The whole module skips when the external reference saves are absent so a clean
checkout without ``.ogas-team`` never fails CI.
"""
from pathlib import Path
from types import SimpleNamespace as S

import pytest

from iag.stellaris.state.extract_game_state import load_gamestate
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state import leader_actions as facts
from iag.stellaris.state.fleet_profiles import integer_scalar, optional_section, owned_fleet_ids
from iag.stellaris.state.planet_profiles import parse_numeric_map
from iag.stellaris.execution.windows_department import bindings_for


def _reference_root():
    """Locate .ogas-team/shared/player-click-reference from a worktree or main checkout."""
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        if ancestor.name == ".ogas-team":
            return ancestor / "shared" / "player-click-reference"
        candidate = ancestor / ".ogas-team" / "shared" / "player-click-reference"
        if candidate.is_dir():
            return candidate
    return None


REFERENCE_ROOT = _reference_root()
REFERENCE_DIRS = ("assign-planet-governor", "assign-council-seat", "assign-scientist")

GROUP_ACTION = {
    "assign-planet-governor": "assign_governor",
    "assign-council-seat": "assign_council_leader",
    "assign-scientist": "assign_scientist",
}
POST_KEY = {
    "assign_governor": "planet_id",
    "assign_council_leader": "council_position_id",
    "assign_scientist": "fleet_id",
}
POST_LIST = {
    "assign_governor": "colonies",
    "assign_council_leader": "council_positions",
    "assign_scientist": "science_ships",
}
LOCATION_TYPE = {
    "assign_governor": 7,
    "assign_council_leader": 19,
    "assign_scientist": 13,
}
# Fake named catalog enums only; never copied runtime offsets.
CATALOG = S(leader_location={"planet": 7, "ship": 13, "council_position": 19,
                             "location_assignment": 77, "location_position": 0,
                             "reset_cooldown": 1})

pytestmark = pytest.mark.skipif(
    REFERENCE_ROOT is None or not all((REFERENCE_ROOT / name / "before.sav").is_file()
            and (REFERENCE_ROOT / name / "after.sav").is_file()
            for name in REFERENCE_DIRS),
    reason="external player-click reference saves are not present",
)


def _load(group):
    directory = REFERENCE_ROOT / group
    return (WorldStateIndex(load_gamestate(directory / "before.sav")),
            WorldStateIndex(load_gamestate(directory / "after.sav")))


def _leader_post(index, leader_id):
    raw = index.optional_numeric_map("leaders").get(leader_id) or ""
    return facts.location(raw), facts.location(raw, "council_location")


def _all_council_seats(index):
    manager = index.optional_section("council_positions")
    inner = optional_section(manager, "council_positions") or manager
    return parse_numeric_map(inner.strip()) if inner else {}


def _reference_swap(group):
    """Derive (indexes, owner, action, target, old_leader) from the real post diff."""
    before, after = _load(group)
    owner = before.player_countries()[0]
    action = GROUP_ACTION[group]
    key = POST_KEY[action]
    before_posts = {p[key]: p for p in facts.posts(before, owner, "economy")[POST_LIST[action]]}
    after_posts = {p[key]: p for p in facts.posts(after, owner, "economy")[POST_LIST[action]]}
    changed = [post_id for post_id, post in before_posts.items()
               if post["leader_id"] != after_posts.get(post_id, {}).get("leader_id")]
    assert len(changed) == 1, f"expected exactly one changed post, got {changed}"
    post_id = changed[0]
    old_leader = before_posts[post_id]["leader_id"]
    new_leader = after_posts[post_id]["leader_id"]
    assert not before_posts[post_id]["vacant"] and not after_posts[post_id]["vacant"]
    assert old_leader is not None and new_leader is not None and old_leader != new_leader
    target = {"leader_id": new_leader, key: post_id}
    return before, after, owner, action, target, old_leader


@pytest.mark.parametrize("group", REFERENCE_DIRS)
def test_player_click_reference_is_an_occupied_post_replacement(group):
    """Each real pair replaces an occupied post; candidates carry the exact target."""
    before, _, owner, action, target, old_leader = _reference_swap(group)
    candidates = [(t, p) for t, p in facts.candidates(before, owner, action)]
    assert any(t == target for t, _ in candidates)
    proof = next(p for t, p in candidates if t == target)
    assert proof["post_empty"] is False
    assert proof["replaces_leader_id"] == old_leader
    assert proof["destination"]["occupant"] == old_leader


@pytest.mark.parametrize("group", REFERENCE_DIRS)
def test_bindings_resolve_semantic_target_to_real_native_post(group):
    """planet -> colony record, council seat -> position id, fleet -> first ship."""
    before, _, owner, action, target, _ = _reference_swap(group)
    bindings = {b.field: b for b in bindings_for(action, target, owner, before, CATALOG)}
    post = facts.destination(before, owner, facts.LEADER_ACTIONS[action], target)
    assert (bindings["location_type"].value, bindings["location_target"].value) == \
        (LOCATION_TYPE[action], post["id"])
    assert bindings["location_type"].storage_kind == "u8"
    assert bindings["location_target"].storage_kind == "u32"
    assert bindings["leader"].reference_type == "CLeader"
    assert bindings["leader"].value == target["leader_id"]
    assert bindings["location_assignment"].value == 77
    assert bindings["location_position"].value == 0
    assert bindings["reset_cooldown"].value == 1
    assert facts.LEADER_ACTIONS[action].command == "assign_leader_command"


@pytest.mark.parametrize("group", REFERENCE_DIRS)
def test_real_after_save_confirms_replacement_transition(group):
    """The saved diff is an attributable transition; the old leader stays hired."""
    before, after, owner, action, target, old_leader = _reference_swap(group)
    m_before = facts.measure(action, target, owner, before)
    m_after = facts.measure(action, target, owner, after)
    assert m_before["destination"]["occupant"] == old_leader
    assert m_after["destination"]["occupant"] == target["leader_id"]
    assert facts.transition(action, target, m_before, m_after) is True
    assert facts.transition(action, target, m_before, m_before) is None
    assert facts.transition(action, target, m_after, m_after) is None
    assert old_leader in facts.owned_leaders(before, owner)
    assert old_leader in facts.owned_leaders(after, owner)
    old_loc, old_seat = _leader_post(after, old_leader)
    if action == "assign_council_leader":
        assert old_seat is None
    else:
        assert old_loc is None or old_loc["id"] != m_after["destination"]["id"]


def test_council_appointee_keeps_planet_governorship():
    """The council-seat pair shows the new councilor retains its governor post."""
    _, after, _, _, target, _ = _reference_swap("assign-council-seat")
    new_loc, new_seat = _leader_post(after, target["leader_id"])
    assert new_loc == {"type": "planet", "id": 3221225472, "assignment": "none", "position": "0"}
    assert new_seat == {"type": "council_position", "id": 23, "assignment": "none", "position": "0"}


@pytest.mark.parametrize("group", REFERENCE_DIRS)
def test_own_post_and_foreign_posts_are_not_candidated(group):
    """A leader is never candidated for its own post; foreign posts refuse."""
    before, _, owner, action, target, _ = _reference_swap(group)
    key = POST_KEY[action]
    posts = facts.posts(before, owner, "economy")[POST_LIST[action]]
    occupied = [(post[key], post["leader_id"]) for post in posts if not post["vacant"]]
    assert occupied
    assert all((t[key], t["leader_id"]) not in occupied
               for t, _ in facts.candidates(before, owner, action))
    own_fleets = set(owned_fleet_ids(before.numeric_map("country").get(owner) or ""))
    foreign = {
        "assign_governor": next((pid for pid, raw in before.planets().items()
                                 if integer_scalar(raw, "owner") not in (None, owner)), None),
        "assign_council_leader": next((pid for pid, raw in _all_council_seats(before).items()
                                       if integer_scalar(raw, "country") not in (None, owner)), None),
        "assign_scientist": next((fid for fid in before.numeric_map("fleet")
                                  if fid not in own_fleets), None),
    }[action]
    if foreign is None:
        pytest.skip("no foreign post of this kind in the reference save")
    foreign_target = {"leader_id": target["leader_id"], key: foreign}
    assert facts.measure(action, foreign_target, owner, before) is None
    with pytest.raises(ValueError):
        bindings_for(action, foreign_target, owner, before, CATALOG)
