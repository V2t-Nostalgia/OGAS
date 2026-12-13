"""Optional real T-114 Windows captures, kept outside the source checkout."""
import os
from pathlib import Path

import pytest

from iag.stellaris.execution.department_save_effects import capture_department_effect_basis
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS, read_save
from iag.stellaris.state.state_index import WorldStateIndex


@pytest.mark.parametrize("action, capture, target", (
    ("upgrade_starbase", "r01_starbase", {"starbase_id": 0, "target_level": "starbase_level_starhold", "queue": 2}),
    ("upgrade_building", "r03_building_upgrade", {"colony_id": 3221225472, "zone_id": 229,
        "building_object_id": 16777223, "target_building_id": "building_engineering_facility_2", "queue": 3221225472}),
))
def test_real_windows_upgrade_pair(action, capture, target):
    root = os.environ.get("OGAS_T114_EVIDENCE")
    if root is None:
        pytest.skip("Set OGAS_T114_EVIDENCE to the T-114 live capture directory.")
    path = Path(root) / capture / "out"
    before = read_save(path / "acc_breadth_before_2.sav")
    after = read_save(path / "acc_breadth_after_2.sav")
    index = WorldStateIndex(before["gamestate"])

    def settle(parameters):
        basis = capture_department_effect_basis(action, parameters, 0, index)
        return EFFECT_READERS[action](parameters, 0, after, {
            "game_date": before["date"], "department_effect_basis": basis,
        })

    assert before["date"] == after["date"]
    result = settle(target)
    assert result["verified"] is True
    assert result["reason"] == "department_effect_observed"
    assert result["observed"]["before"]["items"] == []
    assert result["observed"]["after"]["items"] == [1509949440]
    assert settle({**target, "queue": 3})["verified"] is None
    if action == "upgrade_building":
        assert settle({**target, "zone_id": 228})["verified"] is None
        assert settle({**target, "colony_id": 3})["verified"] is None
