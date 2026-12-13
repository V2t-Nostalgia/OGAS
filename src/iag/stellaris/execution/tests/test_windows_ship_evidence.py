"""Optional integration replay against T-124's owned shipyard captures."""
import os
from pathlib import Path

import pytest

from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize("action, capture, run, target", (
    ("build_ship", "r01_ship", 2, {"shipyard_starbase_id": 0, "design_id": 67111039,
                                 "source_ship": 1, "queue": 3, "quantity": 1}),
    ("build_colony_ship", "r03_colony", 1, {"shipyard_starbase_id": 321, "design_id": 4908,
                                          "source_ship": 67112030, "queue": 6688, "species_id": 541}),
))
def test_windows_ship_queue_witness(action, capture, run, target):
    root = os.environ.get("OGAS_WINDOWS_SHIP_SAVE_PAIRS")
    if root is None:
        pytest.skip("Set OGAS_WINDOWS_SHIP_SAVE_PAIRS to the Windows ship capture directory.")
    path = Path(root) / capture / "out"
    before, after = (read_save(path / f"acc_breadth_{suffix}_{run}.sav") for suffix in ("before", "after"))
    index = WorldStateIndex(before["gamestate"])

    def settle(parameters):
        basis = capture_department_effect_basis(action, parameters, 0, index)
        return EFFECT_READERS[action](parameters, 0, after, {
            "game_date": before["date"], "department_effect_basis": basis,
        })

    assert before["date"] == after["date"]
    receipt = settle(target)
    assert receipt["verified"] is True
    assert len(set(receipt["observed"]["after"]["items"]) - set(receipt["observed"]["before"]["items"])) == 1
    for field, wrong in (("shipyard_starbase_id", 3557), ("queue", target["queue"] + 1),
                         ("design_id", target["design_id"] + 1), ("source_ship", 0)):
        assert settle({**target, field: wrong})["verified"] is None
    if action == "build_colony_ship":
        assert settle({**target, "species_id": 542})["verified"] is None
