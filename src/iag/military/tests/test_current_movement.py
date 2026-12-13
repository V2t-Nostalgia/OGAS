from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from iag.military import MilitaryService
from iag.military.broker import MovementPort, MoveQualification
from iag.military.model import MilitaryWorldView, OperationPlan
from iag.military.tests.support import intent, plan_tree, synthetic_movement_port
from iag.military.tests.test_service import FakeExecutor, authority

SAVES = json.loads(
    (Path(__file__).parent / "fixtures/user_movement_461.json").read_text(
        encoding="utf-8"
    )
)["saves"]


def saved_world(row):
    systems = [
        s for s in row["systems"] if s["owned_by_owner"] or s["discovered_by_owner"]
    ]
    known = {s["system_id"] for s in systems}
    return MilitaryWorldView.from_observation(
        {
            "session_id": "user-save",
            "country_id": 0,
            "snapshot_id": row["sha256"],
            "game_date": row["game_date"],
            "domains": {
                "military": {
                    "owner_country_id": 0,
                    "fleets": row["fleets"],
                    "systems": [
                        {
                            **s,
                            "hyperlane_neighbors": [
                                n for n in s["hyperlane_neighbors"] if n in known
                            ],
                        }
                        for s in systems
                    ],
                }
            },
        }
    )


def test_three_real_profiles_preserve_unknown_and_correct_fog_scope():
    for index, row in enumerate(SAVES):
        world = saved_world(row)
        assert world.fleet(3).can_move is None
        assert world.fleet(3).ship_class == "shipclass_military"
        assert (551 in world.graph.nodes) == (index > 0)


@pytest.mark.parametrize("save", SAVES[1:], ids=lambda r: r["game_date"])
@pytest.mark.parametrize("emergency", [False, True])
def test_actual_unknown_selected_flagship_quotes_then_submits_and_does_not_resend(
    tmp_path, save, emergency
):
    world = saved_world(save)
    executor = FakeExecutor("provisional_pending_save")
    events = []
    proof = synthetic_movement_port(
        lambda action: (events.append("submit"), executor(action))[1]
    )

    def quote(*args, **kwargs):
        events.append("quote")
        return proof.quote(*args, **kwargs)

    service = MilitaryService(
        tmp_path / "military.sqlite",
        authority=authority(),
        movement_port=MovementPort(quote, proof.submit),
    )
    request = {
        "operation_id": "user-order",
        "name": "Advance",
        "start_system_id": 20,
        "endpoint_system_id": 551,
        "required_power": 100,
        "player_directed": not emergency,
        "emergency": emergency,
        "allow_flagship_emergency": emergency,
    }
    created = service.create("user-save", 0, request, world)
    assert created["plan"]["player_directed"] is (not emergency)
    result = service.tick("user-save", 0, world=world)["operations"][0]
    assert events == ["quote", "submit"]
    assert result["commands"][0]["state"] == "ACCEPTED_PENDING"
    assert result["arrived"] == {}
    assert world.fleet(3).can_move is None
    service.tick("user-save", 0, world=world)
    assert events == ["quote", "submit"]


@pytest.mark.parametrize("status", ["rejected", "unavailable"])
@pytest.mark.parametrize("emergency", [False, True])
def test_declined_quote_blocks_ordinary_and_emergency_effects(
    tmp_path, status, emergency
):
    world = saved_world(SAVES[-1])
    effects = []
    port = MovementPort(
        lambda *a, **k: MoveQualification(status, "native-specific-denial"),
        lambda *a, **k: effects.append(k),
    )
    service = MilitaryService(
        tmp_path / "military.sqlite", authority=authority(), movement_port=port
    )
    service.create(
        "user-save",
        0,
        {
            "operation_id": "denied",
            "name": "Advance",
            "start_system_id": 20,
            "endpoint_system_id": 551,
            "player_directed": not emergency,
            "emergency": emergency,
            "allow_flagship_emergency": emergency,
        },
        world,
    )
    result = service.tick("user-save", 0, world=world)["operations"][0]
    assert effects == []
    assert result["commands"] == [] and result["reserved"] == {}
    assert "native-specific-denial" in " ".join(result["warnings"])


def test_generic_executor_is_never_a_movement_fallback(tmp_path):
    executor = FakeExecutor()
    service = MilitaryService(
        tmp_path / "military.sqlite", authority=authority(), executor=executor
    )
    service.create("session-1", 0, intent(player_directed=True), plan_tree())
    result = service.tick("session-1", 0, world=plan_tree())["operations"][0]
    assert executor.calls == []
    assert "current_move_offer_provider_unavailable" in " ".join(result["warnings"])


def test_autonomous_reserve_and_explicit_player_reserve_choice_remain(tmp_path):
    for player, reserve in [(False, None), (True, True)]:
        world = saved_world(SAVES[-1])
        effects = FakeExecutor()
        service = MilitaryService(
            tmp_path / f"{player}-{reserve}.sqlite",
            authority=authority(),
            movement_port=synthetic_movement_port(effects),
        )
        group = {
            "group_id": "solo",
            "role": "ASSAULT",
            "flagship_fleet_id": 3,
            "member_fleet_ids": [],
            "anchor_system_id": 20,
            "reserve_flagship": reserve,
        }
        service.create(
            "user-save",
            0,
            {
                "operation_id": "reserve",
                "name": "Advance",
                "start_system_id": 20,
                "endpoint_system_id": 551,
                "player_directed": player,
                "groups": [group],
            },
            world,
        )
        result = service.tick("user-save", 0, world=world)["operations"][0]
        assert effects.calls == []
        assert result["desired"]["3"] is None
        plan = OperationPlan.from_dict(result["plan"])
        assert plan.player_directed is player
        assert plan.groups[0].reserve_flagship is reserve


def test_player_directed_multi_fleet_group_includes_flagship_and_honors_edit(tmp_path):
    executor = FakeExecutor("pending")
    service = MilitaryService(
        tmp_path / "group.sqlite",
        authority=authority(),
        movement_port=synthetic_movement_port(executor),
    )
    created = service.create("session-1", 0, intent(player_directed=True), plan_tree())
    restored = OperationPlan.from_dict(created["plan"])
    assert restored.player_directed is True
    edited = service.edit(
        "session-1",
        0,
        "op-1",
        world=plan_tree(),
        group_updates=[{"group_id": "assault", "reserve_flagship": True}],
    )
    assert edited["plan"]["groups"][0]["reserve_flagship"] is True
    service.edit(
        "session-1",
        0,
        "op-1",
        world=plan_tree(),
        group_updates=[{"group_id": "assault", "reserve_flagship": False}],
    )
    result = service.tick("session-1", 0, world=plan_tree())["operations"][0]
    assert "10" in result["reserved"]
    assert any(action.target.fleet_id == 10 for action in executor.calls)


def test_explicit_player_reserve_is_not_overridden_by_emergency(tmp_path):
    world = saved_world(SAVES[-1])
    executor = FakeExecutor()
    service = MilitaryService(
        tmp_path / "reserve-emergency.sqlite",
        authority=authority(),
        movement_port=synthetic_movement_port(executor),
    )
    service.create(
        "user-save",
        0,
        {
            "operation_id": "reserve",
            "name": "Advance",
            "start_system_id": 20,
            "endpoint_system_id": 551,
            "player_directed": True,
            "emergency": True,
            "groups": [
                {
                    "group_id": "solo",
                    "role": "ASSAULT",
                    "flagship_fleet_id": 3,
                    "member_fleet_ids": [],
                    "anchor_system_id": 20,
                    "reserve_flagship": True,
                    "allow_emergency_reserve": True,
                }
            ],
        },
        world,
    )
    service.tick("user-save", 0, world=world)
    assert executor.calls == []


def test_unknown_effect_outcome_is_locked_across_ticks_and_reopen(tmp_path):
    world = saved_world(SAVES[-1])
    executor = FakeExecutor()
    executor.raise_error = True
    path = tmp_path / "unknown.sqlite"
    port = synthetic_movement_port(executor)
    service = MilitaryService(path, authority=authority(), movement_port=port)
    service.create(
        "user-save",
        0,
        {
            "operation_id": "unknown",
            "name": "Advance",
            "start_system_id": 20,
            "endpoint_system_id": 551,
            "player_directed": True,
        },
        world,
    )
    first = service.tick("user-save", 0, world=world)["operations"][0]
    assert first["commands"][0]["state"] == "UNKNOWN"
    assert "current_move_offer" in first["commands"][0]["evidence"]
    reopened = MilitaryService(path, authority=authority(), movement_port=port)
    reopened.tick("user-save", 0, world=world)
    assert len(executor.calls) == 1


@pytest.mark.parametrize("status", ["qualified", "rejected", "unavailable"])
def test_anchor_move_uses_same_quote_before_submission(tmp_path, status):
    world = MilitaryWorldView.from_observation(plan_tree())
    # Fleet 10 is at safe system 1; safe system 3 is the only anchor in radius 1 of endpoint 4.
    group = {
        "group_id": "anchor",
        "role": "ASSAULT",
        "flagship_fleet_id": 10,
        "member_fleet_ids": [],
        "anchor_system_id": 1,
        "formation_level": 1,
    }
    world = replace(
        world,
        controlled_systems=frozenset({1, 2, 3}),
        graph=type(world.graph)({1: (2,), 2: (1, 3), 3: (2, 4), 4: (3,)}),
    )
    events = []
    proof = synthetic_movement_port(
        lambda action: (
            events.append(("submit", action.target.destination_system_id))
            or {"status": "pending"}
        )
    )

    def quote(*args, **kwargs):
        events.append(("quote", kwargs["destination_system_id"]))
        if status != "qualified":
            return MoveQualification(status, "anchor-specific-qualification-denial")
        return proof.quote(*args, **kwargs)

    service = MilitaryService(
        tmp_path / "anchor.sqlite",
        authority=authority(),
        movement_port=MovementPort(quote, proof.submit),
    )
    service.create(
        "session-1",
        0,
        intent(groups=[group], flank_system_ids=[], attack_line=[1, 2, 3, 4]),
        world,
    )
    result = service.tick("session-1", 0, world=world)["operations"][0]
    if status == "qualified":
        assert events == [("quote", 3), ("submit", 3)]
        assert result["commands"][0]["anchor_move"] is True
    else:
        assert events == [("quote", 3)]
        assert result["commands"] == []
        assert result["reserved"] == {}
        assert "anchor-specific-qualification-denial" in " ".join(result["warnings"])
