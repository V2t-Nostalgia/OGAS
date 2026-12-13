"""A Native event quote constructs and validates; it is not a selection."""
import json
from unittest.mock import Mock
import pytest
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeError, NativeRuntimeResponse, NativeRuntimeOutcome

SESSION = dict(country_id=0, world_identity=123, instance_id=456, token="a"*64)

def payload():
    return dict(schema="ogas.player_event_quote.v1", country_id=0, world_identity=123, instance_id=456,
                open_event_id=17, option_index=2, human=1, game_date="2200.01.02",
                native_is_valid=True, native_reason="", sdk_fingerprint="b"*64, post_invoked=False)

def client(data):
    c = NativeRuntimeClient.__new__(NativeRuntimeClient)
    c._request = Mock(return_value=NativeRuntimeResponse(request_id="quote", action="validate_player_event_option",
        outcome=NativeRuntimeOutcome.CONFIRMED, build_id="sha256:fixture", country_id=0, target_echo=json.dumps(data), detail="quote"))
    return c

def test_guarded_selection_carries_the_frozen_date_human_and_keys():
    c = client(payload())
    binding = dict(payload(), event_key="colony.5", option_key="colony.5.option.safe")
    c.select_player_event_option(request_id="select", **SESSION, open_event_id=17, option_index=2, expected_binding=binding)
    assert c._request.call_args.kwargs["target_fields"] == (
        "123", "456", "a"*64, "17", "2", "2200.01.02", "1", "colony.5", "colony.5.option.safe")
    for changed in ({"human":None}, {"game_date":"yesterday"}, {"event_key":"bad\tkey"}, {"option_key":None}):
        c._request.reset_mock()
        with pytest.raises(NativeRuntimeError):
            c.select_player_event_option(request_id="select", **SESSION, open_event_id=17, option_index=2,
                expected_binding={**binding, **changed})
        assert not c._request.called


def test_quote_uses_read_action_and_retains_human_selector_and_refusal():
    c = client(payload())
    assert c.validate_player_event_option(request_id="quote", **SESSION, open_event_id=17, option_index=2) == payload()
    args = c._request.call_args.kwargs
    assert args["action"] == "validate_player_event_option"
    assert args["target_fields"] == ("123", "456", "a"*64, "17", "2")
    refused = dict(payload(), native_is_valid=False, native_reason="Cannot select now")
    assert client(refused).validate_player_event_option(request_id="quote", **SESSION, open_event_id=17, option_index=2)["native_reason"] == "Cannot select now"

@pytest.mark.parametrize("change", [
    dict(post_invoked=True), dict(country_id=1), dict(world_identity=124), dict(instance_id=457),
    dict(open_event_id=18), dict(option_index=3), dict(human=-1), dict(native_is_valid=None),
    dict(sdk_fingerprint=""), dict(game_date=""), dict(native_reason=None)])
def test_quote_does_not_accept_a_write_or_different_binding(change):
    with pytest.raises(NativeRuntimeError):
        client(dict(payload(), **change)).validate_player_event_option(request_id="quote", **SESSION, open_event_id=17, option_index=2)
