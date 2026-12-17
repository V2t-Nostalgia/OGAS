"""Backend cohort lifecycle tests; native interception is tested separately."""
from types import SimpleNamespace
import threading
from unittest.mock import Mock

import pytest

from iag.harness.native import NativeHarnessAdapter
from iag.platform.native_ports import NativePorts
from iag.platform.service import PlatformService


def service(country, *, authorized=True):
    actor = SimpleNamespace(campaign_id="galaxy", authority=SimpleNamespace(
        actor_country_id=country, application_id="etc", execution_authorized=authorized),
        control_native_ai=Mock(return_value={"active": True, "country_id": country}),
        observe_native_ai=Mock(return_value={"active": True, "country_id": country}))
    actor.retire_native_ai = Mock(side_effect=lambda *_args, **_kwargs: actor.control_native_ai(release=True))
    return actor


def test_claims_entire_cohort_and_releases_only_removed_empire():
    first, second = service(0), service(1)
    adapter = NativeHarnessAdapter({("galaxy", "0", "etc"): first,
        ("galaxy", "1", "etc"): second}, application_id="etc", domain="economy")
    ports = NativePorts([adapter])
    assert set(ports.synchronize_control("galaxy", [0,1])) == {"0","1"}
    first.control_native_ai.assert_called_once_with()
    second.control_native_ai.assert_called_once_with()
    ports.synchronize_control("galaxy", [1])
    first.control_native_ai.assert_called_with(release=True)
    second.control_native_ai.assert_called_with()
    assert set(ports.controlled) == {("galaxy","1")}


def test_claim_failure_does_not_allow_cohort_submission():
    first, second = service(0), service(1)
    second.control_native_ai.side_effect = ValueError("native queue not empty")
    adapter = NativeHarnessAdapter({("galaxy", "0", "etc"): first,
        ("galaxy", "1", "etc"): second}, application_id="etc", domain="economy")
    ports = NativePorts([adapter])
    with pytest.raises(ValueError, match="queue not empty"):
        ports.synchronize_control("galaxy", [0,1])
    assert set(ports.controlled) == {("galaxy","0")}
    ports.synchronize_control("galaxy", [])
    first.control_native_ai.assert_called_with(release=True)


def test_unauthorized_binding_cannot_claim_native_country():
    actor = service(1, authorized=False)
    adapter = NativeHarnessAdapter({("galaxy","1","etc"):actor}, application_id="etc", domain="economy")
    with pytest.raises(ValueError, match="No authorized"):
        NativePorts([adapter]).synchronize_control("galaxy", [1])
    actor.control_native_ai.assert_not_called()


@pytest.mark.parametrize("actor", [None, 1])
def test_platform_claims_only_enabled_authorized_empires(actor):
    ports = SimpleNamespace(adapters={"etc": object()}, lock=threading.RLock(),
                            controlled={}, synchronize_control=Mock(return_value={}))
    platform = SimpleNamespace(native_ports=ports, session_id="galaxy", errors={}, read_only_planning=False,
        _require_current_autonomy=Mock(),
        empires=lambda: [{"country_id": country} for country in range(4)],
        empire_enabled=lambda country: country != 0,
        execution_config=lambda country: {"execution_authorized": country != 2,
                                          "allowed_actions": ["move_fleet"] if country != 3 else []})
    platform.require_live_game = lambda: PlatformService.require_live_game(platform)
    PlatformService._prepare_native_control(platform, actor)
    platform._require_current_autonomy.assert_called_once_with(actor)
    ports.synchronize_control.assert_called_once_with("galaxy", [1])
