"""The JSON array transport also supports immutable semantic ID sequences."""
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

from iag.stellaris.execution.action_registry import builtin_action_registry
from iag.stellaris.execution.broker import NativeRuntimeBackend
from iag.stellaris.execution.native_runtime import NativeRuntimeParameter
from iag.stellaris.execution.ship_design_actions_t378 import parameters


def test_ship_upgrade_parameters_are_supported_by_the_real_semantic_model():
    spec = builtin_action_registry().get("set_ship_design_upgrade_target")
    target = spec.target_model.model_validate({"design_id": 8, "ship_ids": [2, 3]})
    assert target.ship_ids == (2, 3)
    assert target.model_dump(mode="json")["ship_ids"] == [2, 3]
    for parameter in parameters("set_ship_design_upgrade_target"):
        assert NativeRuntimeBackend._parameter_compatible(parameter, spec), parameter.name


@pytest.mark.parametrize("annotation,compatible", [
    (list[int], True), (tuple[int, ...], True),
    (tuple[int, int], False), (tuple[str, ...], False), (list[str], False),
])
def test_array_transport_keeps_element_type_and_variadic_sequence_contract(annotation, compatible):
    class Target(BaseModel):
        __annotations__ = {"ship_ids": annotation}
    spec = SimpleNamespace(target_model=Target)
    parameter = NativeRuntimeParameter(name="ship_ids", parameter_type="uint32_array",
                                       required=True, description="Exact owned ship IDs", maximum_items=16)
    assert NativeRuntimeBackend._parameter_compatible(parameter, spec) is compatible
