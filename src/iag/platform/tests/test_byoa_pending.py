from types import SimpleNamespace as S
from unittest.mock import Mock
import pytest
from iag.platform.byoa import BYOAService, BYOADenied

@pytest.mark.parametrize("record", [
    {"country_id": 0, "mode": "empire_governor"},
    {"country_id": 9, "controller_country_id": 0, "mode": "department_delegate"},
])
def test_pending_inbox_is_only_for_managed_governor(record):
    service = Mock()
    api = BYOAService(service)
    with pytest.raises(BYOADenied) as error:
        api._pending_observation(record, {"section": "pending"})
    assert error.value.code == "managed_empire_governor_required"
    service._managed_controller.assert_not_called()

def test_pending_inbox_cannot_override_its_country():
    api = BYOAService(Mock())
    with pytest.raises(BYOADenied) as error:
        api._pending_observation({"country_id": 9, "mode": "empire_governor", "controller_country_id": 0},
                                 {"section": "pending", "country_id": "0"})
    assert error.value.code == "unexpected_query_parameters"

def test_pending_inbox_uses_bound_actor_for_every_native_lane(monkeypatch):
    from iag.stellaris.execution import windows_managed_pending
    context = {"country_id": 9, "world_identity": 20, "instance_id": 30, "token": "f"*64,
               "execution_scope": {"kind": "managed_empire"}}
    native = Mock()
    native.player_events.return_value = {"country_id": 9, "events": []}
    service = Mock()
    service._managed_controller.return_value.bind.return_value = (context, {})
    service.executor.native_client.return_value = native
    route = Mock()
    route.enumerate.side_effect = lambda operation: S(model_dump=lambda **kw: {"country_id": 9, "operation": operation})
    factory = Mock(return_value=route)
    monkeypatch.setattr(windows_managed_pending, "PendingRoute", factory)
    api = BYOAService(service)
    api._require_managed = Mock()
    reply = api._pending_observation({"country_id": 9, "controller_country_id": 0, "mode": "empire_governor"}, {"section": "pending"})
    api._require_managed.assert_called_once_with(9, 0, read_only=True)
    service._managed_controller.return_value.bind.assert_called_once_with(9, read_only=True)
    factory.assert_called_once_with(native, context)
    assert reply["country_id"] == 9 and reply["source"] == "bound_managed_runtime"
    assert set(reply["data"]) == {"respond_to_diplomatic_action", "vote_on_diplomatic_action",
                                  "cast_galactic_vote", "select_event_option"}
    assert native.player_events.call_args.kwargs["country_id"] == 9


@pytest.mark.parametrize("paused,code", [(False,409),(True,403),(None,403)])
def test_running_rejection_survives_native_status_unavailability(paused,code):
    service = Mock()
    service.read_only_planning = False
    service._desktop_native = True
    service._windows_native_session = {"bound": True}
    service._platform_native_status.side_effect = RuntimeError("status unavailable")
    service._live_campaign_identity.return_value = {"paused": paused}
    api = BYOAService(service)
    api.windows = Mock()
    with pytest.raises(BYOADenied) as error:
        api._action_window({"country_id": 9})
    assert error.value.status == code
    assert error.value.code == ("game_not_paused" if paused is False else "execution_unavailable")
    assert api.windows.close.call_count == (1 if paused is False else 0)


def test_paused_managed_claim_is_readonly_for_pending_observation():
    service = Mock()
    service._session_launch = {"test_instance": True}
    service.empire_enabled.return_value = True
    service._managed_actor_ready.return_value = False
    api = BYOAService(service)
    api._require_managed(9, 0, read_only=True)
    service._managed_controller.return_value.bind.assert_called_once_with(9, read_only=True)
    with pytest.raises(BYOADenied) as error:
        api._require_managed(9, 0)
    assert error.value.code == "managed_empire_control_unavailable"

