import pytest
from pydantic import ValidationError

from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.broker import NativeRuntimeBackend
from iag.stellaris.execution.navigation_actions_t378 import parameters
from iag.stellaris.execution.navigation_actions_t378_targets import target_data
from iag.stellaris.execution.native_runtime import NativeRuntimeParameter


def test_cancel_selected_order_broker_accepts_the_existing_nullable_bounded_serial():
    spec = builtin_action_registry().get("cancel_fleet_orders", 1)
    assert all(NativeRuntimeBackend._parameter_compatible(parameter, spec)
               for parameter in parameters("cancel_fleet_orders"))
    assert target_data("cancel_fleet_orders", {"fleet_id": 384, "order_id": 67})["order_id"] == 67
    assert target_data("cancel_fleet_orders", {"fleet_id": 384})["order_id"] is None
    for value in (-1, 0x80000000, True, "67"):
        with pytest.raises(ValidationError):
            target_data("cancel_fleet_orders", {"fleet_id": 384, "order_id": value})


def test_annotation_unwrapping_does_not_admit_the_wrong_transport_kind():
    spec = builtin_action_registry().get("cancel_fleet_orders", 1)
    wrong = NativeRuntimeParameter(name="order_id", type="string", required=False,
                                   maximum_length=160, description="wrong transport kind")
    assert not NativeRuntimeBackend._parameter_compatible(wrong, spec)
