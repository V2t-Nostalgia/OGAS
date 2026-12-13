"""Synthetic semantic-ID fixture, not Stellaris gameplay or Native evidence."""

from copy import deepcopy

import pytest

from iag.military import (
    ArmyGroupSpec,
    MilitaryError,
    MilitaryService,
    MilitaryWorldView,
)
from iag.military.errors import StateError
from iag.military.formation import safe_route
from iag.military.model import (
    CommandKind,
    CommandState,
    GroupOperationalState,
    GroupRole,
    StrategicIntent,
)
from iag.military.planner import OperationPlanner
from iag.military.state import CommandRecord, GroupRuntime
from iag.military.tests.support import (
    fleet,
    observation,
    synthetic_movement_port,
    system,
)
from iag.military.tests.test_service import authority


@pytest.fixture
def zero_world():
    # Explicit zero must differ from auto: only system 1 is controlled.
    return observation(
        systems=[system(0, [1]), system(1, [0], owned=True)], fleets=[fleet(0, 1)]
    )


def group(anchor=1, **overrides):
    value = {
        "group_id": "0",
        "role": "ASSAULT",
        "flagship_fleet_id": 0,
        "member_fleet_ids": [],
        "formation_level": 2,
        "anchor_system_id": anchor,
    }
    value.update(overrides)
    return value


def operation(groups, **overrides):
    value = {
        "operation_id": "0",
        "name": "Semantic zero",
        "start_system_id": 1,
        "endpoint_system_id": 0,
        "required_power": 1,
        "groups": groups,
        "player_directed": True,
    }
    value.update(overrides)
    return value


def test_explicit_anchor_zero_is_returned_persisted_and_reopened(tmp_path, zero_world):
    service = MilitaryService(tmp_path)
    result = service.create_group("session-1", 0, group(0), world=zero_world)
    assert result["group"]["anchor_system_id"] == 0
    assert (
        service.store.load("session-1", 0).group_templates["0"]["anchor_system_id"] == 0
    )
    reopened = MilitaryService(tmp_path).status("session-1", 0)
    assert reopened["groups"][0]["anchor_system_id"] == 0
    assert reopened["groups"][0]["group_id"] == "0"


@pytest.mark.parametrize("missing", [True, False])
def test_new_group_absent_or_null_anchor_auto_resolves_to_one(
    tmp_path, zero_world, missing
):
    payload = group(None)
    if missing:
        del payload["anchor_system_id"]
    result = MilitaryService(tmp_path).create_group(
        "session-1", 0, payload, world=zero_world
    )
    assert result["group"]["anchor_system_id"] == 1
    assert (
        MilitaryService(tmp_path).status("session-1", 0)["groups"][0][
            "anchor_system_id"
        ]
        == 1
    )


def test_explicit_unobserved_anchor_errors_without_state_write(tmp_path, zero_world):
    service = MilitaryService(tmp_path)
    with pytest.raises(MilitaryError, match="anchor.*observed map"):
        service.create_group("session-1", 0, group(99), world=zero_world)
    assert list(tmp_path.glob("military-*.json")) == []
    assert service.store.load("session-1", 0).group_templates == {}


def test_existing_group_anchor_can_be_edited_to_zero_and_reopened(tmp_path, zero_world):
    service = MilitaryService(tmp_path)
    service.create("session-1", 0, operation([group(1)]), zero_world)
    edited = service.edit(
        "session-1",
        0,
        "0",
        world=zero_world,
        group_updates=[{"group_id": "0", "anchor_system_id": 0}],
    )
    assert edited["plan"]["groups"][0]["anchor_system_id"] == 0
    assert edited["groups"]["0"]["anchor_system_id"] == 0
    record = MilitaryService(tmp_path).store.load("session-1", 0).operation("0")
    assert (
        record.plan.groups[0].anchor_system_id
        == record.groups["0"].anchor_system_id
        == 0
    )


@pytest.mark.parametrize("anchor", [None, 0])
@pytest.mark.parametrize("attached", [False, True])
def test_embedded_and_attached_groups_share_anchor_resolution(
    tmp_path, zero_world, anchor, attached
):
    service = MilitaryService(tmp_path)
    if attached:
        zero_world["domains"]["military"]["fleets"].append(fleet(1, 1))
        service.create(
            "session-1",
            0,
            operation([group(1, group_id="other", flagship_fleet_id=1)]),
            zero_world,
        )
        result = service.create_group(
            "session-1", 0, group(anchor), operation_id="0", world=zero_world
        )
        selected = result["group"]
    else:
        result = service.create("session-1", 0, operation([group(anchor)]), zero_world)
        selected = result["plan"]["groups"][0]
    expected = 1 if anchor is None else 0
    assert selected["anchor_system_id"] == expected
    record = MilitaryService(tmp_path).store.load("session-1", 0).operation("0")
    assert record.groups["0"].anchor_system_id == expected
    assert (
        next(g for g in record.plan.groups if g.group_id == "0").anchor_system_id
        == expected
    )


def test_edit_omission_preserves_zero_null_resolves_auto_and_unknown_is_atomic(
    tmp_path, zero_world
):
    service = MilitaryService(tmp_path)
    service.create("session-1", 0, operation([group(0)]), zero_world)
    unchanged = service.edit(
        "session-1",
        0,
        "0",
        world=zero_world,
        group_updates=[{"group_id": "0", "formation_level": 1}],
    )
    assert unchanged["groups"]["0"]["anchor_system_id"] == 0
    path = next(tmp_path.glob("military-*.json"))
    before = path.read_bytes()
    with pytest.raises(MilitaryError, match="anchor.*observed map"):
        service.edit(
            "session-1",
            0,
            "0",
            world=zero_world,
            group_updates=[{"group_id": "0", "anchor_system_id": 99}],
        )
    assert path.read_bytes() == before
    reset = service.edit(
        "session-1",
        0,
        "0",
        world=zero_world,
        group_updates=[{"group_id": "0", "anchor_system_id": None}],
    )
    assert reset["groups"]["0"]["anchor_system_id"] == 1
    assert (
        MilitaryService(tmp_path)
        .store.load("session-1", 0)
        .operation("0")
        .groups["0"]
        .anchor_system_id
        == 1
    )


def test_unresolved_anchor_is_input_only_and_runtime_zero_stays_resolved(zero_world):
    unresolved = ArmyGroupSpec("0", GroupRole.ASSAULT, 0, (), 2, None)
    assert ArmyGroupSpec("0", GroupRole.ASSAULT, 0, (), 2) == unresolved
    view = MilitaryWorldView.from_observation(zero_world)
    resolved = OperationPlanner()._validate_groups((unresolved,), view)[0]
    assert unresolved.anchor_system_id is None
    assert resolved.anchor_system_id == 1
    with pytest.raises(StateError, match="resolved anchor"):
        GroupRuntime.from_spec(unresolved)
    zero = GroupRuntime.from_spec(ArmyGroupSpec.from_mapping(group(0)))
    assert GroupRuntime.from_dict(zero.to_dict()).anchor_system_id == 0
    for missing in (True, False):
        payload = zero.to_dict()
        if missing:
            del payload["anchor_system_id"]
        else:
            payload["anchor_system_id"] = None
        with pytest.raises(StateError, match="resolved anchor"):
            GroupRuntime.from_dict(payload)


def test_auto_can_resolve_zero_and_is_not_reinterpreted_on_reopen(tmp_path, zero_world):
    no_control = deepcopy(zero_world)
    no_control["visibility_evidence"] = {"controlled_system_ids": []}
    result = MilitaryService(tmp_path).create_group(
        "session-1", 0, group(None), world=no_control
    )
    assert result["group"]["anchor_system_id"] == 0
    # The next view controls 1; stored resolved 0 is not an unresolved input.
    assert (
        MilitaryService(tmp_path).status("session-1", 0, world=zero_world)["groups"][0][
            "anchor_system_id"
        ]
        == 0
    )


def test_anchor_arrival_at_zero_updates_runtime_and_survives_reopen(
    tmp_path, zero_world
):
    service = MilitaryService(tmp_path)
    service.create("session-1", 0, operation([group(1)]), zero_world)
    with service.store.transaction("session-1", 0) as state:
        record = state.operation("0")
        record.groups["0"].operational_state = GroupOperationalState.MANEUVERING
        record.groups["0"].anchor_target_system_id = 0
        record.commands.append(
            CommandRecord(
                command_id="anchor-0",
                fleet_id=0,
                task_id=None,
                group_id="0",
                kind=CommandKind.MOVE,
                destination_system_id=0,
                target_fleet_id=None,
                route=(1, 0),
                state=CommandState.ACCEPTED_PENDING,
                request_id="synthetic-existing-command",
                anchor_move=True,
            )
        )
    arrived = deepcopy(zero_world)
    arrived["domains"]["military"]["fleets"][0]["movement"]["current_system_id"] = 0
    service.tick("session-1", 0, world=arrived)
    record = MilitaryService(tmp_path).store.load("session-1", 0).operation("0")
    assert record.commands[0].state is CommandState.ARRIVED
    assert record.groups["0"].anchor_system_id == 0
    assert record.groups["0"].anchor_target_system_id is None
    assert record.groups["0"].operational_state is GroupOperationalState.READY


def test_zero_fleet_country_target_route_allocator_and_broker_keep_identity(
    tmp_path, zero_world
):
    posts = []
    port = synthetic_movement_port(
        lambda action: posts.append(action) or {"status": "provisional_pending_save"}
    )
    service = MilitaryService(tmp_path, authority=authority(0), movement_port=port)
    service.create("session-1", 0, operation([group(0)]), zero_world)
    result = service.tick("session-1", 0, world=zero_world)["operations"][0]
    assert result["plan"]["trunk"] == [1, 0]
    assert result["desired"] == {"0": "assault:0"}
    assert len(posts) == 1
    assert posts[0].target.fleet_id == posts[0].target.destination_system_id == 0
    assert posts[0].authority.actor_country_id == 0
    assert result["commands"][0]["state"] == "ACCEPTED_PENDING"
    assert result["commands"][0]["destination_system_id"] == 0


def test_zero_start_endpoint_flank_and_target_fleet_are_not_absence(zero_world):
    planner = OperationPlanner()
    view = MilitaryWorldView.from_observation(zero_world)
    plan = planner.plan(
        StrategicIntent.from_mapping(
            operation([group(0)], start_system_id=0, endpoint_system_id=1)
        ),
        view,
    )
    assert plan.trunk == (0, 1)
    reverse = planner.plan(
        StrategicIntent.from_mapping(operation([group(0)], endpoint_system_id=1)), view
    )
    edited = planner.edit(reverse, view, endpoint=0, replace_endpoint=True)
    assert edited.trunk == (1, 0)
    flank = planner.plan(
        StrategicIntent.from_mapping(
            operation(
                [group(0)],
                endpoint_system_id=1,
                left_flank_system_ids=[0],
                attack_targets={0: 0},
            )
        ),
        view,
    )
    task = next(t for t in flank.tasks if t.system_id == 0)
    assert task.target_fleet_id == 0
    assert flank.left_flank_system_ids == (0,)
    controlled = deepcopy(zero_world)
    controlled["visibility_evidence"] = {"controlled_system_ids": [0, 1]}
    assert safe_route(MilitaryWorldView.from_observation(controlled), 1, 0) == (1, 0)
    with pytest.raises(MilitaryError, match="group_id"):
        ArmyGroupSpec.from_mapping(group(0, group_id=0))


def test_explicit_flagship_zero_beats_automatic_nonzero_choice(zero_world):
    zero_world["domains"]["military"]["fleets"].append(fleet(2, 1, power=200))
    view = MilitaryWorldView.from_observation(zero_world)
    plan = OperationPlanner().plan(
        StrategicIntent.from_mapping(operation([], flagship_fleet_id=0)), view
    )
    assert plan.groups[0].flagship_fleet_id == 0
    assert plan.groups[0].member_fleet_ids == (2,)
