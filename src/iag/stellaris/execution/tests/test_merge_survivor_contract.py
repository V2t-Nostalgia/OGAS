"""A merge selects two participants; old directed receipts keep their promise."""
import pytest
from pydantic import ValidationError

from iag.stellaris.execution.action_registry import MergeFleetsTarget
from iag.stellaris.execution.department_actions import windows_breadth_bindings
from iag.stellaris.execution.department_save_effects import (
    capture_department_effect_basis, read_department_effect,
)
from iag.stellaris.state.state_index import WorldStateIndex


def state(a, b, *, wrong_ship_fleet=None, reverse_order=False):
    def fleet(ident, members, other):
        order = f"current_order={{\nmerge_fleet_order={{ target={other} }}\n}}" if not members else ""
        if reverse_order and not members:
            order = "current_order={\nmerge_fleet_order={ target=999 }\n}"
        return f"{ident}=\n{{\n\tships={{ {' '.join(map(str, members))} }}\n{order}\n}}\n"

    ship_rows = []
    for ident, members in ((668, a), (1362, b)):
        ship_rows.extend(f"{ship}={{ fleet={wrong_ship_fleet or ident} }}" for ship in members)
    return ("date=\"2260.12.01\"\ncountry={\n0=\n{\nfleets_manager={\n"
            "owned_fleets={ { fleet=668 } { fleet=1362 } }\n}\n}\n}\nfleet={\n"
            + fleet(668, a, 1362) + fleet(1362, b, 668) + "}\nships={\n"
            + "\n".join(ship_rows) + "\n}")


def settle(target, after, *, before=None):
    before = before or state([1, 2, 3], [4])
    basis = capture_department_effect_basis(
        "merge_fleets", target, 0, WorldStateIndex(before))
    return read_department_effect("merge_fleets", target, 0, {
        "gamestate": after, "date": "2260.12.01", "sha256": "after", "name": "after.sav",
    }, {"game_date": "2260.12.01", "department_effect_basis": basis})


@pytest.mark.parametrize("survivor", [668, 1362])
def test_each_survivor_is_reported_with_exact_members_and_ship_links(survivor):
    all_ships = [1, 2, 3, 4]
    after = state(all_ships if survivor == 668 else [], all_ships if survivor == 1362 else [])
    result = settle({"fleet_id": 668, "other_fleet_id": 1362}, after)
    assert result["verified"] is True
    assert result["surviving_fleet_id"] == survivor
    assert result["consumed_fleet_ids"] == ([1362] if survivor == 668 else [668])


@pytest.mark.parametrize("after", [
    state([1, 2, 3], [4]),       # still separate
    state([1, 2, 3], []),        # a declared member was lost
    state([1, 2, 3, 4], [], wrong_ship_fleet=999),
    state([1, 2, 3, 4], [], reverse_order=True),
])
def test_incomplete_or_misdirected_ship_records_do_not_confirm(after):
    assert settle({"fleet_id": 668, "other_fleet_id": 1362}, after)["verified"] is None


def test_old_directed_receipt_does_not_turn_into_undirected_confirmation():
    target = {"fleet_id": 668, "target_fleet_id": 1362}
    # The product already distinguishes a proven reversal from an unresolved order.
    reversed_order = settle(target, state([1, 2, 3, 4], []))
    assert reversed_order["verified"] is False
    assert reversed_order["reason"] == "fleet_merge_reversed"
    assert "surviving_fleet_id" not in reversed_order
    assert settle(target, state([1, 2], [3, 4]))["verified"] is None
    assert settle(target, state([], [1, 2, 3, 4]))["verified"] is True


def test_directional_target_cannot_be_newly_quoted():
    with pytest.raises(ValidationError):
        MergeFleetsTarget.model_validate({"fleet_id": 668, "target_fleet_id": 1362})
    with pytest.raises(ValidationError):
        MergeFleetsTarget.model_validate({"fleet_id": 668, "other_fleet_id": 668})


def test_participant_order_is_canonical_and_does_not_promise_a_survivor():
    a = windows_breadth_bindings("merge_fleets", {"fleet_id": 668, "other_fleet_id": 1362}, 0, None)
    b = windows_breadth_bindings("merge_fleets", {"fleet_id": 1362, "other_fleet_id": 668}, 0, None)
    assert a == b
    assert a["fleets"] == [668, 1362]
    assert MergeFleetsTarget(fleet_id=1362, other_fleet_id=668).model_dump() == {
        "fleet_id": 668, "other_fleet_id": 1362}
