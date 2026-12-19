from unittest.mock import Mock
import pytest
from iag.platform.tests.test_player_event_windows import pause, option_wire, option, choices
from iag.platform.player_event_windows import paired_event_state, prepare_event_window, validate_prepared_event_choice, revalidate_prepared_event_choice
from iag.platform.session_policy import SessionWriteDenied

def test_category_and_effect_rules_rechecked_before_native_and_no_writer_is_exposed():
    held = pause()
    state = paired_event_state(held, option_wire(option(0,"safe")), held)
    ctx = dict(rules=choices(), locale="zh-CN", country=0, categories=["colony"], role="economy")
    prepared, = prepare_event_window(state, **ctx)[1]
    native = dict(game_date=state["game_date"], human=1, native_is_valid=True, native_reason="", sdk_fingerprint="a"*64)
    client = Mock()
    client.validate_player_event_option.return_value = native
    quote = validate_prepared_event_choice(client, {}, state, **ctx, quoted=prepared)
    assert quote["department"] == "economy" and quote["execution_available"] is False
    assert revalidate_prepared_event_choice(client, {}, state, **ctx, quote=quote) == quote
    assert client.validate_player_event_option.call_count == 2
    client.select_player_event_option.assert_not_called()
    for change in (dict(categories=[]), dict(role="military"), dict(categories=["exploration"])):
        with pytest.raises(SessionWriteDenied):
            revalidate_prepared_event_choice(client, {}, state, **(ctx|change), quote=quote)
    assert client.validate_player_event_option.call_count == 2
    # In running play the game date may advance. The fresh validation must
    # replace the date on the proof without changing the selected option.
    client.validate_player_event_option.return_value = native | dict(game_date="2200.01.03")
    with pytest.raises(SessionWriteDenied):
        revalidate_prepared_event_choice(client, {}, state, **ctx, quote=quote)
    running = {**state, "paused": False, "paused_by": "none"}
    fresh = revalidate_prepared_event_choice(client, {}, running, **ctx, quote=quote)
    assert fresh["proof"]["game_date"] == fresh["native_validation"]["game_date"] == "2200.01.03"
    assert fresh["target"] == quote["target"]
    for change in (dict(native_is_valid=False, native_reason="Game refusal"), dict(human=2), dict(sdk_fingerprint="b"*64)):
        client.validate_player_event_option.return_value = native|change
        with pytest.raises(SessionWriteDenied):
            revalidate_prepared_event_choice(client, {}, state, **ctx, quote=quote)
    client.select_player_event_option.assert_not_called()
