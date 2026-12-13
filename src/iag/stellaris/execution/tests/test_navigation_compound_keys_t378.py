import pytest
from pydantic import ValidationError

from iag.stellaris.execution.navigation_actions_t378_targets import target_data
from iag.stellaris.execution.navigation_actions_t378 import parameters
from iag.stellaris.execution.native_runtime import NativeRuntimeError
from iag.stellaris.execution.empire_remainder_t378_targets import civic_wire


def codec():
    return next(p for p in parameters("set_fleet_automation") if p.name == "keys")


def test_recovered_collector_compound_shape_survives_the_complete_transport():
    # Shape fixture only: these are not claimed actual game-menu keys.
    keys = ["fixture_action", "fixture_action/fixture_suboption"]
    target = target_data("set_fleet_automation", {"automation_group": 3, "keys": keys})
    assert target["keys"] == keys
    assert codec().encode(keys) == ",".join(keys)


@pytest.mark.parametrize("key", ["/suboption", "action/", "action//option",
                               "action/option/third", "action,other", "action\nother"])
def test_only_the_recovered_compound_shape_is_accepted(key):
    with pytest.raises(ValidationError):
        target_data("set_fleet_automation", {"automation_group": 3, "keys": [key]})
    with pytest.raises(NativeRuntimeError):
        codec().encode([key])


def test_mission_and_civic_key_domains_remain_separate():
    with pytest.raises(ValidationError):
        target_data("switch_fleet_mission", {"fleet_id": 1, "mission": "action/option"})
    with pytest.raises(ValueError):
        civic_wire(["action/option"])
    assert civic_wire(["civic_environmentalist"]) == "civ1|civic_environmentalist"
