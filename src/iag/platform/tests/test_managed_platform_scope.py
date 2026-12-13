"""Managed-empire scope on the desktop path: selection, grants and actor readiness.

Covered semantics (T194): ordinary desktop builds reject AI participation and
clear the projected ``ai_country_ids``; an owned test-instance context accepts
and preserves the selection; selecting an AI empire alone creates no desired
managed claim and no execution grant; revoking a managed country's grant keeps
the local player's grants; an action that is not ``managed_migrated`` cannot be
granted to a managed country; and ``_managed_actor_ready`` fails closed without
an acknowledged claim or a complete capability handshake.
"""
from types import SimpleNamespace
import sys
from zipfile import ZipFile

import pytest

from iag.platform import campaign_binding
from iag.platform.managed_empires import ManagedEmpireController
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_managed_empires import Client as ManagedClient
from iag.stellaris.execution.product_actions import WINDOWS_460

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows desktop scope contract")

PLAYER = 0
MANAGED = 9

COUNTRIES = [
    {"country_id": PLAYER, "name": "Player", "normal": True,
     "human_player": True, "ai_selectable": False},
    {"country_id": MANAGED, "name": "Managed", "normal": True,
     "human_player": False, "ai_selectable": True},
]

PIPE = r"\\.\pipe\iag-stellaris-native-4242"

GUARD = {
    "schema": "ogas.multiplayer_guard.v1",
    "installed": True,
    "sticky_locked": False,
    "write_allowed": True,
    "reason": "single player session",
    "process_id": 4242,
    "process_start_ticks": "133900000000000000",
}


def _stub_observations(service, save):
    service.observations = SimpleNamespace(
        snapshot=SimpleNamespace(path=save),
        original=None,
        countries=lambda: [dict(row) for row in COUNTRIES],
    )


def _stub_player_bridge(service):
    service.bridge = SimpleNamespace(
        require_player=lambda: PLAYER,
        player_country_id=lambda: PLAYER,
        is_player=lambda country: int(country) == PLAYER,
        identity=lambda: {"verified": True, "country_id": PLAYER},
    )


@pytest.fixture
def desktop(tmp_path):
    service = PlatformService(tmp_path / "platform", windows_desktop=True)
    assert service._desktop_native, "desktop scope regression requires win32"
    save = tmp_path / "managed.sav"
    with ZipFile(save, "w") as archive:
        archive.writestr("meta", 'version="4.6.0"\n')
        archive.writestr("gamestate", "")
    _stub_observations(service, save)
    _stub_player_bridge(service)
    yield service
    service.store.db.close()


def _test_instance_launch():
    return {
        "status": "launched",
        "test_instance": True,
        "pipe": PIPE,
        "process": {"pid": 4242, "process_creation_time": "133900000000000000"},
        "preflight": {"edition_selection": {"selected": {
            "game_version": "4.6.0",
            "actions": ["start_research", "activate_tradition", "market_buy_resource"],
        }}},
    }


def _managed_controller(service, client, tmp_path):
    return ManagedEmpireController(
        client=client,
        store=service.store,
        campaign_id=service.session_id,
        controller_context=lambda: {
            "pid": 4242,
            "start_ticks": "133900000000000000",
            "country_id": PLAYER,
            "world_identity": 111,
            "build_id": WINDOWS_460,
            "sdk_fingerprint": "a" * 64,
        },
        root=tmp_path / "managed-native" / "controller",
    )


def test_desktop_rejects_ai_selection_and_projection_stays_clear(desktop):
    with pytest.raises(ValueError, match="AI empire participation is disabled"):
        desktop.select_empires({"ai_country_ids": [MANAGED]})
    assert desktop.store.get("selection", desktop.session_id) is None

    # Even stale stored selection data never leaks AI ids into the projection.
    desktop.store.put("selection", desktop.session_id, {
        "manage_player": False, "player_country_id": None, "ai_country_ids": [MANAGED],
    })
    assert desktop.empire_selection()["ai_country_ids"] == []

    # Selecting only the local player still works and registers that empire.
    result = desktop.select_empires({"manage_player": True, "player_country_id": PLAYER})
    assert result["selection"]["ai_country_ids"] == []
    assert desktop.empire_enabled(PLAYER)


def test_test_instance_selection_accepts_and_preserves_ai_empires(desktop):
    desktop._session_launch = _test_instance_launch()
    result = desktop.select_empires({
        "manage_player": True,
        "player_country_id": PLAYER,
        "ai_country_ids": [MANAGED],
    })
    assert result["selection"]["ai_country_ids"] == [MANAGED]
    assert result["selection"]["manage_player"] is True
    assert desktop.empire_selection()["ai_country_ids"] == [MANAGED]
    assert desktop.empire_enabled(PLAYER)
    assert desktop.empire_enabled(MANAGED)


def test_selection_alone_creates_no_desired_claims_or_grants(desktop):
    desktop._session_launch = _test_instance_launch()
    desktop.select_empires({"ai_country_ids": [MANAGED]})

    assert desktop.store.items("managed_empires/" + desktop.session_id) == {}
    assert desktop._desktop_grants(MANAGED) == []
    # Without a desired claim row the actor cannot be ready, so selection alone
    # cannot authorize managed writes.
    assert desktop._managed_actor_ready(MANAGED) is False


def test_revoking_managed_action_grant_keeps_local_player_grant(desktop):
    desktop._session_launch = _test_instance_launch()
    desktop.select_empires({"ai_country_ids": [MANAGED]})
    desktop.store.put("managed_empires/" + desktop.session_id, str(MANAGED), {
        "desired": True, "state": "decision_paused", "pending_operation": None,
    })
    desktop.store.put("desktop_grants/" + desktop.session_id, str(PLAYER),
                      ["start_research"])
    desktop.store.put("desktop_grants/" + desktop.session_id, str(MANAGED),
                      ["market_buy_resource"])

    view = desktop.save_desktop_execution({
        "session_id": desktop.session_id,
        "country_id": MANAGED,
        "action_type": "market_buy_resource",
        "enabled": False,
    })

    assert view["granted_actions"] == []
    assert desktop._desktop_grants(MANAGED) == []
    assert desktop._desktop_grants(PLAYER) == ["start_research"]


def test_nonmigrated_action_cannot_be_granted_to_managed_country(desktop, tmp_path):
    client = ManagedClient()
    desktop._session_launch = _test_instance_launch()
    desktop._desktop_qualification = True
    desktop._campaign_binding = {"state": campaign_binding.BOUND,
                                 "source": campaign_binding.SOURCE_RUNTIME}
    desktop._campaign_runtime_cache = (0.0, None, {"player_country_id": PLAYER})
    desktop._windows_native_session = {"pid": 4242, "country_id": PLAYER}
    desktop._guard_probe = lambda _pipe: dict(GUARD)
    desktop._refresh_campaign_binding = lambda **_: desktop._campaign_binding
    desktop._managed_controller = lambda: _managed_controller(desktop, client, tmp_path)
    desktop.save_settings({"native_endpoint": PIPE})

    desktop.select_empires({"ai_country_ids": [MANAGED]})
    controller = desktop._managed_controller()
    controller.change(MANAGED, "claim", galaxy_uuid="galaxy")
    assert desktop._managed_actor_ready(MANAGED) is True

    with pytest.raises(SessionWriteDenied, match="managed_action_not_migrated"):
        desktop.save_desktop_execution({
            "session_id": desktop.session_id,
            "country_id": MANAGED,
            "action_type": "upgrade_starbase",
            "enabled": True,
        })
    assert desktop._desktop_grants(MANAGED) == []

    # A migrated action passes the managed-scope check on the same fixture.
    desktop.save_desktop_execution({
        "session_id": desktop.session_id,
        "country_id": MANAGED,
        "action_type": "start_research",
        "enabled": True,
    })
    assert desktop._desktop_grants(MANAGED) == ["start_research"]


def test_actor_not_ready_without_capability_or_acknowledged_claim(desktop, tmp_path):
    client = ManagedClient()
    desktop._session_launch = _test_instance_launch()
    desktop._campaign_binding = {"state": campaign_binding.BOUND}
    desktop._windows_native_session = {"pid": 4242, "country_id": PLAYER}
    desktop._managed_controller = lambda: _managed_controller(desktop, client, tmp_path)

    desktop.store.put("managed_empires/" + desktop.session_id, str(MANAGED), {
        "desired": True, "state": "released", "pending_operation": None,
    })
    # Desired intent exists but no acknowledged claim: fail closed.
    assert desktop._managed_actor_ready(MANAGED) is False

    # Desired intent exists but the capability handshake is unavailable.
    client.available = False
    with pytest.raises(ValueError, match="handshake"):
        desktop._managed_actor_ready(MANAGED)
    client.available = True

    # An acknowledged active claim flips readiness under the same context.
    desktop._managed_controller().change(MANAGED, "claim", galaxy_uuid="galaxy")
    assert desktop._managed_actor_ready(MANAGED) is True
