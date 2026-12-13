from dataclasses import replace
import json
from unittest.mock import patch

import pytest

from iag.stellaris.execution.native_move_conditions import NativeMoveConditions
from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient, NativeRuntimeError, WINDOWS_462_NATIVE_RUNTIME_BUILD_ID,
)


def original():
    return NativeMoveConditions(
        intent_id="intent-" + "0123456789abcdef" * 4,
        fleet_id=8, expected_origin=7, destination_system_id=9,
        allow_replace_order=False, decision_date=100, valid_through_date=130,
        deadline_qpc_ticks=2000,
    )


def proof(conditions, **changes):
    value = dict(
        schema_version="iag.move_intent_check.v1", intent_id=conditions.intent_id,
        fleet_id=conditions.fleet_id, expected_origin=conditions.expected_origin,
        destination_system_id=conditions.destination_system_id,
        allow_replace_order=conditions.allow_replace_order,
        decision_date=conditions.decision_date, valid_through_date=conditions.valid_through_date,
        deadline_qpc_ticks=conditions.deadline_qpc_ticks, native_date=100,
        check_qpc_ticks=1500, current_system_id=7, has_current_order=False,
        queued_order_count=0, current_move_target=None, passed=True,
        already_in_effect=False, reason="",
    )
    return value | changes


def call(client, conditions, **changes):
    return client.bound_move_fleet(**(
        dict(request_id=conditions.request_id, country_id=3, fleet_id=8,
             expected_origin=7, destination_system_id=9, world_identity=10,
             instance_id=11, game_date=100, token="a" * 64, validate_only=False,
             move_conditions=conditions) | changes))


def response(conditions, check=None, *, outcome="pending", detail="native_posted_awaiting_save_verification"):
    value = (f"IAG1\t{conditions.request_id}\tsubmit_bound_move_fleet\t{outcome}\t"
             f"{WINDOWS_462_NATIVE_RUNTIME_BUILD_ID}\t3\t8:9\t{detail}")
    return value if check is None else value + "\t-\t" + json.dumps(check, separators=(",", ":"))


def test_canonical_conditions_and_stable_request_id():
    conditions = original()
    assert conditions.to_wire() == (
        "move_intent_v1;" + conditions.intent_id + ";8;7;9;0;100;130;2000")
    assert replace(conditions, deadline_qpc_ticks=1999).request_id == conditions.request_id
    assert replace(conditions, allow_replace_order=True).to_wire().endswith(";1;100;130;2000")


@pytest.mark.parametrize("changes", [
    {"fleet_id": True}, {"expected_origin": 0xFFFFFFFF}, {"fleet_id": -1},
    {"destination_system_id": 7}, {"allow_replace_order": 1},
    {"decision_date": 131}, {"valid_through_date": -1},
    {"deadline_qpc_ticks": 0}, {"deadline_qpc_ticks": 1 << 63},
    {"intent_id": "intent-" + "A" * 64},
])
def test_invalid_original_conditions_refused(changes):
    with pytest.raises(ValueError, match="invalid_move_intent_conditions"):
        replace(original(), **changes)


def test_optional_wire_and_correlated_final_comparison():
    conditions = original()
    client = NativeRuntimeClient("ignored")
    with patch.object(client, "_exchange", return_value=response(conditions, proof(conditions))) as exchange:
        result = call(client, conditions)
    assert result.move_condition_check.passed
    exchange.assert_called_once_with((
        "IAG1\t" + conditions.request_id + "\tsubmit_bound_move_fleet\t3\t8\t9\t10\t11\t100\t"
        + "a" * 64 + "\t7\t" + conditions.to_wire() + "\n").encode("ascii"))


@pytest.mark.parametrize("changes", [
    {"expected_origin": None}, {"fleet_id": 4}, {"destination_system_id": 5},
    {"request_id": "request-" + "f" * 64},
])
def test_semantic_or_request_mismatch_is_pre_transport(changes):
    client = NativeRuntimeClient("ignored")
    with patch.object(client, "_exchange") as exchange:
        with pytest.raises(ValueError, match="move_intent_"):
            call(client, original(), **changes)
    exchange.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"intent_id": "intent-" + "f" * 64}, {"deadline_qpc_ticks": 2001},
    {"allow_replace_order": True}, {"expected_origin": 6},
    {"native_date": 131}, {"check_qpc_ticks": 2000}, {"passed": False},
])
def test_unproven_success_is_unknown_and_never_retried(changes):
    conditions, client = original(), NativeRuntimeClient("ignored")
    with patch.object(client, "_exchange", return_value=response(conditions, proof(conditions, **changes))) as exchange:
        with pytest.raises(NativeRuntimeError, match="Invalid native response contract"):
            call(client, conditions)
    assert exchange.call_count == 1


def test_missing_final_comparison_is_unknown_and_never_retried():
    conditions, client = original(), NativeRuntimeClient("ignored")
    with patch.object(client, "_exchange", return_value=response(conditions)) as exchange:
        with pytest.raises(NativeRuntimeError, match="missing successful move intent comparison"):
            call(client, conditions)
    assert exchange.call_count == 1


def test_explicit_prepost_rejection_does_not_require_comparison_payload():
    conditions, client = original(), NativeRuntimeClient("ignored")
    with patch.object(client, "_exchange", return_value=response(
            conditions, outcome="rejected", detail="multiplayer_session_locked")):
        assert call(client, conditions).outcome.value == "rejected"


def test_expiry_rejection_retains_original_conditions():
    conditions, client = original(), NativeRuntimeClient("ignored")
    check = proof(conditions, passed=False, reason="move_intent_window_expired", check_qpc_ticks=2001)
    with patch.object(client, "_exchange", return_value=response(
            conditions, check, outcome="rejected", detail="move_intent_window_expired")):
        result = call(client, conditions)
    assert not result.move_condition_check.passed
    assert result.move_condition_check.deadline_qpc_ticks == 2000


def test_already_in_effect_is_a_correlated_zero_post_result():
    conditions, client = original(), NativeRuntimeClient("ignored")
    check = proof(conditions, already_in_effect=True, has_current_order=True, current_move_target=9)
    with patch.object(client, "_exchange", return_value=response(
            conditions, check, outcome="confirmed", detail="move_intent_already_in_effect")):
        result = call(client, conditions)
    assert result.move_condition_check.already_in_effect
