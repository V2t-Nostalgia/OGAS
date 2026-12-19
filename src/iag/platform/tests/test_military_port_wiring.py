"""Platform ArmyGroup wiring uses exact current Native offers, never raw movement."""

from types import SimpleNamespace as S

import pytest

from iag.military.model import MilitaryWorldView
from iag.military.tests.support import plan_tree
from iag.military.tests.test_service import authority
from iag.platform.service import PlatformService
from iag.platform.tests.test_military_execution import FakeNativePlay


@pytest.fixture
def wired(tmp_path, monkeypatch):
    raw = plan_tree()
    raw["domains"]["military"]["fleets"] = [
        f for f in raw["domains"]["military"]["fleets"] if f["fleet_id"] == 11
    ]
    raw["domains"]["military"]["systems"] = [
        {"system_id": 1, "hyperlane_neighbors": [4], "owned_by_owner": True},
        {"system_id": 4, "hyperlane_neighbors": [1], "owned_by_owner": False},
    ]
    world = MilitaryWorldView.from_observation(raw)
    native = FakeNativePlay(world, authority())
    state = S(
        raw=raw,
        native=native,
        queries=[],
        open=True,
        config={
            "execution_authorized": True,
            "allowed_actions": ["move_fleet"],
            "permission_revision": 1,
        },
    )
    service = PlatformService(tmp_path / "data", read_only_planning=True)
    service._operator_read_only = False
    service._desktop_native = True
    service.store.put("settings", "global", {"session_id": world.session_id})
    service.require_scope = lambda sid, country: None
    service._require_current_autonomy = lambda: None
    service.empire_enabled = lambda country: True
    service.visible = lambda country: state.raw
    service._synchronize_military_observation = lambda country: state.raw
    service.execution_config = lambda country: dict(state.config)
    service.gate.check = lambda *a, **kw: None
    service.executor.authority = lambda *a: authority().model_copy(
        update={"execution_authorized": False}
    )
    service.executor.submit_prepared = lambda *_: pytest.fail(
        "Movement reached generic executor"
    )
    service.native_ports.adapters = {"fleet_operations": S(service=lambda *a: native)}
    service.executor.broker.refresh_native_capabilities = lambda: None
    service.executor.broker.capabilities = lambda: None

    def window(*_):
        if not state.open:
            from iag.platform.session_policy import SessionWriteDenied

            raise SessionWriteDenied("military_window_closed")

    monkeypatch.setattr("iag.platform.military_window.paused_military_window", window)

    def quote(play, **kwargs):
        assert play is native and kwargs["allow_pause"] is False
        assert kwargs["target"] == {"fleet_id": 11, "destination_system_id": 4}
        state.queries.append(kwargs)
        return {
            "status": "native_valid",
            "instances": [{"instance_id": native.instance}],
        }

    monkeypatch.setattr("iag.platform.military_execution.query_native_actions", quote)
    state.service = service
    yield state
    # The Native port here is a deliberately in-process ledger double.
    service.native_ports.adapters = {}
    service._desktop_native = False
    service._operator_read_only = True
    service.close()


def order(**extra):
    return {
        "operation": "create_operation",
        "operation_id": "page-order",
        "name": "Advance",
        "start_system_id": 1,
        "endpoint_system_id": 4,
        "attack_line": [1, 4],
        "required_power": 1,
        **extra,
    }


def create_legacy(service, *, player_directed=True, plan_only=False):
    # Existing ArmyGroup operations still have a movement port. New desktop plans use Fronts.
    args = order(player_directed=player_directed)
    args.pop("operation")
    return service.military().create(
        service.session_id, 0, args, service._military_world(0),
        authority=service.military_authority(0),
        executor=None if plan_only else service.executor.submit_prepared,
        movement_port=service._military_movement_port(0))


def test_desktop_imports_legacy_operations_as_drafts_only(wired):
    with pytest.raises(ValueError, match="导入为草案"):
        wired.service.military_action(0, order())
    assert not wired.native.posts


def test_trusted_page_flagship_uses_current_grant_and_same_offer(wired):
    service = wired.service
    grant = service.military_authority(0)
    assert grant.execution_authorized and grant.granted_action_types == ("move_fleet",)
    result = create_legacy(service)
    assert result["plan"]["player_directed"] is True
    assert wired.native.posts == []
    tick = service._tick_military(0)
    assert wired.queries and len(wired.native.posts) == 1, tick
    assert wired.native.posts[0][0] == wired.native.instance
    service._tick_military(0)
    assert len(wired.native.posts) == 1


def test_autonomous_create_cannot_take_player_directed_from_payload(wired, tmp_path):
    from iag.platform.tests.test_autonomy18 import rig
    service = wired.service
    service.fronts, _, _ = rig(tmp_path)
    result = service.military_action(
        0, dict(operation="front", op="save", kind="guard", fleet_ids=[3],
                waypoints=[1], player_directed=True), player_directed=False, plan_only=True
    )
    assert result["controller"] == "military" and result["state"] == "draft"
    assert not wired.native.posts


@pytest.mark.parametrize("revoke", ["config", "native", "window", "readonly"])
def test_revoked_or_closed_context_never_posts_a_movement(wired, revoke):
    service = wired.service
    create_legacy(service)
    if revoke == "config":
        wired.config.update(execution_authorized=False, allowed_actions=[])
    elif revoke == "native":
        wired.native.authority = wired.native.authority.model_copy(
            update={"execution_authorized": False}
        )
    elif revoke == "window":
        wired.open = False
    else:
        service._operator_read_only = True
    service._tick_military(0)
    assert wired.native.posts == []


def test_status_projects_current_authorized_fleet_metadata(wired):
    service = wired.service
    service.observations.snapshot = S(identity=S(sha256=wired.raw["snapshot_id"]))
    service.observations.galaxy_map = lambda _, *, snapshot=None: {"systems": [], "edges": []}
    service.observations.ship_names = lambda _, *, snapshot=None: {}
    result = service.military_status(0)
    assert len(result["fleets"]) == 1
    fleet = result["fleets"][0]
    assert fleet["fleet_id"] == 11 and "combat_group_eligibility" in fleet
    assert "can_move" in fleet and "can_attack" in fleet
