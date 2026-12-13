from types import SimpleNamespace
from pathlib import Path
import os

import pytest

from iag.stellaris.execution import player_construction_actions as actions
from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_460


class Index:
    def __init__(self, *, owner=0, zone=None, queue_owner=0, queued=False, progress=0, level=3):
        self.owner, self.queue_owner, self.zone, self.queued, self.level = owner, queue_owner, zone, queued, level
        self.progress = progress

    def numeric_map(self, name):
        return {
            "colony": {10: "carrier={type=planet reference=100}\ndistricts={20}"},
            "districts": {20: f'type="district_generator"\nlevel={self.level}\nzone_slots=\n{{\n99\n}}'},
            "zone_slots": {99: 'zone_slot="slot_energy"' + (f"\nzone=21" if self.zone else "")},
            "zones": {21: f'type="{self.zone}"'} if self.zone else {},
        }.get(name, {})

    def planets(self):
        return {100: f"owner={self.owner}\ncolony=10\nbuild_queue=30"}

    def optional_section(self, name):
        return "slot_records_present" if name == "zone_slots" else None

    def construction_queues(self):
        return {30: f"owner={self.queue_owner}\ntype=planet\nlocation={{id=100}}\nitems={{{45 if self.queued else ''} }}"}

    def construction_items(self):
        return {45: f'queue=30\npaying_country=0\nprogress={self.progress}\n'
                    'buildable_zone=\n{\nzone="zone_energy"\nplanet=10\ndistrict=20\nzone_slot=99\n}'} if self.queued else {}


def zone_target(**changes):
    return {"colony_id": 10, "district_id": 20, "slot_index": 0, "zone_type": "zone_energy", **changes}


def test_zone_binding_uses_full_slot_object_reference_and_owned_queue():
    values = {row.field: row for row in actions.bindings("build_zone", zone_target(), 0, Index())}
    assert values["buildable"].text_value == "zone.10.20.99.zone_energy"
    assert values["queue"].value == 30
    assert values["country"].value == 0
    assert builtin_action_registry().get("build_zone").validate_target(zone_target()).model_dump(mode="json") == zone_target()


@pytest.mark.parametrize("index,target", [(Index(owner=1), zone_target()), (Index(queue_owner=1), zone_target()),
                                         (Index(), zone_target(slot_index=1)), (Index(), zone_target(district_id=21))])
def test_reject_unowned_or_missing_targets_before_native(index, target):
    with pytest.raises(ValueError):
        actions.bindings("build_zone", target, 0, index)


def test_omitted_zone_is_current_empty_slot_and_existing_zone_is_not_empty():
    assert actions.measure("build_zone", zone_target(), 0, Index())["type"] is None
    assert actions.measure("build_zone", zone_target(), 0, Index(zone="zone_energy"))["type"] == "zone_energy"


def test_receipt_requires_new_owned_queue_item_or_change_at_same_slot(monkeypatch):
    before = actions.measure("build_zone", zone_target(), 0, Index())
    posted = {"game_date": "2205.01.01", "department_effect_basis": {"before": before}}
    save = {"name": "month.sav", "sha256": "test", "date": "2205.02.01", "gamestate": ""}
    for index, expected, stage in ((Index(), None, None), (Index(queued=True), True, "order_recorded"),
                                   (Index(queued=True, progress=30), True, "construction_in_progress"),
                                   (Index(zone="zone_energy"), True, "construction_completed"),
                                   (Index(owner=1, queued=True), None, None), (Index(queue_owner=1, queued=True), None, None)):
        monkeypatch.setattr(actions, "WorldStateIndex", lambda _, index=index: index)
        result = actions.read_effect("build_zone", zone_target(), 0, save, posted)
        assert result["verified"] is expected
        assert result.get("effect_stage") == stage
    monkeypatch.setattr(actions, "WorldStateIndex", lambda _: Index(queued=True))
    assert actions.read_effect("build_zone", zone_target(), 0, {**save, "date": "2204.01.01"}, posted)["verified"] is None
    assert actions.read_effect("build_zone", zone_target(), 0, save, {"game_date": posted["game_date"]})["verified"] is None


def test_preexisting_queued_order_does_not_confirm_a_second_order(monkeypatch):
    index = Index(queued=True)
    monkeypatch.setattr(actions, "WorldStateIndex", lambda _: index)
    posted = {"game_date": "2205.01.01", "department_effect_basis": {"before": actions.measure("build_zone", zone_target(), 0, index)}}
    save = {"name": "same.sav", "sha256": "test", "date": "2205.02.01", "gamestate": ""}
    assert actions.read_effect("build_zone", zone_target(), 0, save, posted)["verified"] is None


def test_product_rows_are_default_off_and_only_reviewed_economic_rows_migrate():
    for action in actions.ACTIONS:
        row = PRODUCT_ACTIONS[action]
        assert row.default_enabled is False
        assert row.managed_migrated is (action in {"build_district", "build_zone"})
        assert row.presets == ()
        assert row.scope_suffix
        assert row.effect_reader.endswith("player_construction_actions:read_effect")


CASES = [
    ("build-district", "build_district", {"colony_id": 3221225472, "district_type": "district_generator"}),
    ("build-zone", "build_zone", {"colony_id": 3221225472, "district_id": 229, "slot_index": 0, "zone_type": "zone_energy"}),
    ("starbase-module", "set_starbase_module", {"starbase_id": 0, "component_id": "starbase_laser_battery", "slot_index": 2}),
    ("starbase-building", "set_starbase_building", {"starbase_id": 0, "component_id": "hydroponics_bay", "slot_index": 1}),
]


@pytest.mark.parametrize("directory,action,target", CASES)
def test_real_player_click_queue_and_completion(directory, action, target):
    root = os.environ.get("OGAS_PLAYER_CLICK_REFERENCES")
    if not root:
        pytest.skip("Set OGAS_PLAYER_CLICK_REFERENCES to the archived real click corpus")
    from iag.stellaris.execution.save_reconciliation import read_save
    from iag.stellaris.state.state_index import WorldStateIndex
    saves = {phase: read_save(Path(root) / directory / (phase + ".sav")) for phase in ("before", "after", "result")}
    before = actions.measure(action, target, 0, WorldStateIndex(saves["before"]["gamestate"]))
    assert before is not None
    posted = {"game_date": saves["before"]["date"], "department_effect_basis": {"before": before}}
    assert actions.read_effect(action, target, 0, saves["before"], posted)["verified"] is None
    assert actions.read_effect(action, target, 0, saves["after"], posted)["effect_stage"] == "order_recorded"
    assert actions.read_effect(action, target, 0, saves["result"], posted)["effect_stage"] == "construction_completed"
