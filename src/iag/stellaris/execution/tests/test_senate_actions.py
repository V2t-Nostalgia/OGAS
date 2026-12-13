from types import SimpleNamespace as S

import pytest

from iag.stellaris.execution import senate_actions as senate
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.state.state_index import WorldStateIndex


def state(queue="2", floor="14", failed="", extra="", proposer=37):
    return f"""galactic_community=
{{
members={{ 0 2 37 }}
proposed={{ {queue} }}
voting={floor}
failed={{ {failed} }}
}}
resolution=
{{
2=
{{
type="resolution_tiyanki_conservation_act"
country={proposer}
{extra}
}}
}}
"""


def saved(game, actor=2):
    return S(snapshot=S(index=WorldStateIndex(game)), actor=actor)


@pytest.mark.parametrize("action,kind", senate.OPERATIONS.items())
def test_queue_membership_and_binding(action, kind):
    descriptor = PRODUCT_ACTIONS[action]
    assert not descriptor.default_enabled and not descriptor.presets
    current = saved(state())
    target = {"resolution_id": 2}
    row, = senate.candidates(action, current, limit=1)["candidates"]
    assert row["parameters"] == target
    binding, = senate.bindings(action, target, 2, current.snapshot.index)
    assert binding.text_value == f"senate.{kind}.2"
    for context in (saved(state(), 9), saved(state(queue="")), saved(state(floor="2"))):
        assert not senate.candidates(action, context, limit=1, target=target)["candidates"]
        with pytest.raises(ValueError):
            senate.bindings(action, target, context.actor, context.snapshot.index)


def test_early_end_only_targets_the_current_floor():
    current = saved(state(queue="", floor="2"))
    target = {"resolution_id": 2}
    row, = senate.candidates(senate.END, current, limit=1)["candidates"]
    assert row["parameters"] == target
    binding, = senate.bindings(senate.END, target, 2, current.snapshot.index)
    assert binding.text_value == "senate.end.2"
    with pytest.raises(ValueError):
        senate.bindings(senate.END, target, 2, saved(state()).snapshot.index)
    before = senate.effect_basis(senate.END, target, 2, current)
    for last, expected in [(2, True), (3, False)]:
        raw = state(queue="").replace("voting=14", f"last={last}")
        result = senate.read_effect(senate.END, target, 2,
            dict(name="after", date="2262.02.14", sha256="a"*64, gamestate=raw),
            dict(game_date="2262.02.14", department_effect_basis=before))
        assert bool(result["verified"]) == expected


def receipt(kind, after):
    action = kind + "_galactic_proposal"
    target = {"resolution_id": 2}
    basis = senate.effect_basis(action, target, 2, saved(state()))
    return senate.read_effect(action, target, 2, {
        "gamestate": after, "date": "2270.07.05", "name": "test", "sha256": "synthetic"},
        {"game_date": "2270.07.05", "department_effect_basis": basis})["verified"]


def test_only_the_targeted_queued_resolution_counts():
    assert receipt("veto", state(queue="", failed="2"))
    assert not receipt("veto", state(queue="", failed="3"))
    assert not receipt("veto", state(queue="", failed="2", proposer=1))
    assert not receipt("freeze", state())
    assert receipt("freeze", state(extra='freeze_date="2270.07.05"'))
    assert not receipt("freeze", state(extra='freeze_date="2270.06.05"'))


def test_borrowing_tracks_the_lender_and_floor_on_the_actor_country():
    def game(count, borrowed="", floor=2):
        return state(queue="", floor=floor) + f"""country=
{{
2=
{{
relations_manager={{relation={{country=37 num_favors={count}}}}}
borrowed_diplomatic_weight_array={{{borrowed}}}
}}
}}
"""
    current = saved(game(2))
    action = senate.BORROW
    rows = senate.candidates(action, current, limit=10)["candidates"]
    assert [r["parameters"]["favors"] for r in rows] == [1, 2]
    target = rows[0]["parameters"]
    assert senate.bindings(action, target, 2, current.snapshot.index)[0].text_value == "borrow.2.37.1"
    with pytest.raises(ValueError):
        senate.bindings(action, target, 2, WorldStateIndex(game(0)))
    with pytest.raises(ValueError):
        senate.bindings(action, target, 2, WorldStateIndex(game(2, floor=4)))
    basis = senate.effect_basis(action, target, 2, current)
    entry = "{resolution=2 favors={country=37 num_favors=1}}"
    for borrowed, expected in [(entry, True), ("", None), (entry.replace("37", "7"), None),
                               (entry.replace("resolution=2", "resolution=5"), None)]:
        evidence = senate.read_effect(action, target, 2, {
            "gamestate": game(1, borrowed), "date": "2270.07.05", "name": "test", "sha256": "fixture"},
            {"game_date": "2270.07.05", "department_effect_basis": basis})
        assert evidence["verified"] is expected
