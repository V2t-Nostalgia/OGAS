"""Historical packet evidence neither qualifies nor enables queued Native targets."""
import pytest
from pydantic import ValidationError

from iag.stellaris.execution.action_registry import (
    BackendId, VerificationState, builtin_action_registry,
)
from iag.stellaris.execution.navigation_actions_t378_targets import COMMANDS
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
from iag.stellaris.execution.protocol_compatibility import COMMAND_SPECS


@pytest.mark.parametrize("action,target,old_semantic,old_wire", [
    ("move_fleet_to_coordinate",
     {"fleet_id": 17, "system_id": 42, "x": 1.25, "y": -2.5, "queue": "last"},
     {"fleet_id": 17, "system_id": 42, "x": 1, "y": -2},
     {"source_fleet_object": 17, "x_fixed": 125000, "y_fixed": -250000, "system_origin": 42}),
    ("land_armies",
     {"fleet_id": 17, "colony_id": 42, "queue": "replace"},
     {"army_fleet_id": 17, "target_colony_id": 42},
     {"source_fleet_object": 17, "target_colony_object": 42}),
])
def test_old_packet_evidence_stays_backend_specific(action, target, old_semantic, old_wire):
    spec = builtin_action_registry().get(action)
    protocol = next(row for row in COMMAND_SPECS if row.action == action)
    assert spec.verification_for(BackendId.SESSION_PROXY) == VerificationState.PAIRED_CAPTURE
    assert protocol.verification_state == "paired_capture"
    assert spec.risk_class.value == protocol.risk
    assert spec.verification_for(BackendId.NATIVE_RUNTIME) == VerificationState.BUILD_VALIDATION_PENDING
    assert spec.verification_state == VerificationState.BUILD_VALIDATION_PENDING
    assert spec.broker_enabled_backends == ()
    assert spec.validate_target(target).model_dump(mode="json") == target
    for historical in (old_semantic, old_wire):
        with pytest.raises(ValidationError):
            spec.validate_target(historical)
    missing_queue = {key: value for key, value in target.items() if key != "queue"}
    with pytest.raises(ValidationError):
        spec.validate_target(missing_queue)
    assert PRODUCT_ACTIONS[action].default_enabled is False
    assert PRODUCT_ACTIONS[action].managed_migrated is False


def test_only_actual_navigation_protocol_overlaps_retain_history():
    overlaps = set(COMMANDS) & {row.action for row in COMMAND_SPECS}
    assert overlaps == {"move_fleet_to_coordinate", "land_armies"}
    for action in COMMANDS:
        spec = builtin_action_registry().get(action)
        assert spec.broker_enabled_backends == ()
        assert spec.verification_for(BackendId.NATIVE_RUNTIME) == VerificationState.BUILD_VALIDATION_PENDING
        if action not in overlaps:
            assert spec.supported_backends == (BackendId.NATIVE_RUNTIME,)
            assert PRODUCT_ACTIONS[action].historical_backend_verification == ()
