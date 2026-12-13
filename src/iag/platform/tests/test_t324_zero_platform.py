"""T324.13: semantic ID zero, using only in-process Native boundary doubles."""

import copy
from dataclasses import replace
from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.military.model import MilitaryWorldView
from iag.military.tests.support import fleet, observation, system
from iag.platform.military_window import paused_military_window
from iag.platform.runtime_military_observation import (
    observe_runtime_military,
    read_native_fleets,
)
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_military_execution import bind_runtime_proof
from iag.platform.tests.test_military_execution import (
    bound as bound,  # noqa: PLC0414 - pytest fixture export
)
from iag.stellaris.execution.action_registry import MoveFleetTarget
from iag.stellaris.execution.broker import CandidateIdentity
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext
from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome
from iag.stellaris.execution.tests.test_windows_fleet import query, rig
from iag.stellaris.execution.windows_fleet import _bound_move, execute_move


def zero_windows(monkeypatch, origin, destination, native_date=100):
    state = rig(monkeypatch, fleet_id=0, outcome=NativeRuntimeOutcome.CONFIRMED)
    state.source["profiles"]["fleets"][0]["movement"]["current_system_id"] = origin
    state.source["profiles"]["systems"] = [
        {"system_id": origin, "hyperlane_neighbors": [destination]},
        {"system_id": destination, "hyperlane_neighbors": [origin]},
    ]
    state.source["fact_sources"] = {
        "0": {
            "movement": {"source": "native_runtime"},
            "owner_country_id": {"source": "native_runtime"},
        }
    }
    state.source["runtime_observation"]["frame"]["native_game_date"] = native_date
    state.frame["game_date"] = native_date
    state.target = {"fleet_id": 0, "destination_system_id": destination}
    return state


@pytest.mark.parametrize("origin,destination", [(0, 1), (1, 0)])
@pytest.mark.parametrize("native_date", [0, 100])
def test_zero_windows_quote_and_native_frame_submit_gate(
    monkeypatch, origin, destination, native_date
):
    state = zero_windows(monkeypatch, origin, destination, native_date)
    assert query(state, state.target)["status"] == "native_valid"
    candidate = state.candidates[0]
    proof = candidate.validation["runtime_evidence"]
    assert proof["country_id"] == proof["fleet_id"] == 0
    assert proof["origin_system_id"] == origin
    assert proof["destination_system_id"] == destination
    assert state.calls == [(state.target, True, origin)]
    action = S(
        candidate=S(candidate_id=candidate.candidate_id),
        target=MoveFleetTarget(**state.target),
        authority=S(actor_country_id=0),
        request_id="zero-submit",
        source_snapshot=S(game_date=str(native_date)),
    )
    state.service.provider.store = S(
        get=lambda _: candidate,
        reserve=lambda *_: None,
        reject_before_post=lambda *args: {"rejected": args[2]},
        finish=lambda *args: args[-1],
    )
    state.service.provider._operator = S(status=lambda: state.frame)
    assert execute_move(state.service.provider, action)["submitted"] is True
    assert state.calls[-1] == (state.target, False, origin)
    before = list(state.calls)
    state.frame["game_date"] += 1
    assert (
        execute_move(state.service.provider, action)["rejected"]
        == "Fleet decision window changed"
    )
    assert state.calls == before


def test_bound_move_keeps_explicit_zero_expected_origin_and_entity_fields():
    calls = []
    provider = S(
        context={"token": "offline-fixture"},
        client=S(bound_move_fleet=lambda **kw: calls.append(kw)),
    )
    _bound_move(
        provider,
        {"country_id": 0, "world_identity": 71, "instance_id": 81, "game_date": 0},
        {"fleet_id": 0, "destination_system_id": 1},
        "zero",
        validate_only=True,
        expected_origin=0,
    )
    assert (
        calls[0]["expected_origin"]
        == calls[0]["country_id"]
        == calls[0]["fleet_id"]
        == 0
    )
    assert calls[0]["game_date"] == 0 and calls[0]["validate_only"] is True


@pytest.mark.parametrize(
    "fault",
    [
        "actor",
        "fog",
        "quote",
        "paused",
        "date",
        "sdk",
        "owner",
        "world_zero",
        "instance_zero",
    ],
)
def test_zero_target_wrong_actor_fog_failed_quote_or_frame_never_posts(
    monkeypatch, fault
):
    state = zero_windows(monkeypatch, 1, 0)
    current = state.source["runtime_observation"]["frame"]
    if fault == "actor":
        current["country_id"] = 1
    elif fault == "fog":
        state.source["profiles"]["systems"] = [
            {"system_id": 1, "hyperlane_neighbors": []}
        ]
    elif fault == "quote":

        def reject(*args, **kw):
            state.calls.append((state.target, True, kw["expected_origin"]))
            return S(
                outcome=NativeRuntimeOutcome.REJECTED,
                detail="native_is_valid_false_before_submit",
            )

        monkeypatch.setattr("iag.stellaris.execution.windows_fleet._bound_move", reject)
    elif fault == "paused":
        current["paused"] = False
    elif fault == "date":
        current["native_game_date"] += 1
    elif fault == "sdk":
        state.service.provider.context = {**current, "sdk_fingerprint": "f" * 64}
    elif fault == "world_zero":
        current["world_identity"] = 0
    elif fault == "instance_zero":
        current["instance_id"] = 0
    else:
        state.source["profiles"]["fleets"][0]["owner_country_id"] = 1
    assert query(state, state.target)["status"] != "native_valid"
    assert not state.candidates
    assert all(validate_only for _, validate_only, _ in state.calls)
    assert len(state.calls) == (1 if fault == "quote" else 0)


def zero_bound(bound, monkeypatch, destination):
    bind_runtime_proof(bound)
    origin = 1 if destination == 0 else 0
    raw = observation(
        systems=[system(0, [1]), system(1, [0], owned=True)], fleets=[fleet(0, origin)]
    )
    bound.world = replace(
        MilitaryWorldView.from_observation(raw), source="runtime_military_observation"
    )
    target = MoveFleetTarget(fleet_id=0, destination_system_id=destination)
    bound.native.action = bound.native.action.model_copy(
        update={
            "target": target,
            "candidate": CandidateIdentity.for_target("b" * 64, target),
        }
    )
    bound.native.candidate.validation["runtime_evidence"].update(
        fleet_id=0, origin_system_id=origin, destination_system_id=destination
    )

    def query_zero(service, **arguments):
        assert service is bound.native and arguments["allow_pause"] is False
        assert arguments["target"] == target.model_dump(mode="json")
        bound.queries.append(arguments)
        return bound.report

    monkeypatch.setattr(
        "iag.platform.military_execution.query_native_actions", query_zero
    )
    return target


@pytest.mark.parametrize("destination", [0, 1])
def test_zero_movement_port_binds_full_current_offer_and_replays_once(
    bound, monkeypatch, destination
):
    zero_bound(bound, monkeypatch, destination)
    result = bound.port.quote(
        bound.world,
        fleet_id=0,
        destination_system_id=destination,
        authority=bound.grant,
    )
    assert result.status == "qualified" and bound.native.posts == []
    assert result.offer.action.target.fleet_id == 0
    assert result.offer.action.authority.actor_country_id == 0
    assert result.offer.action.source_snapshot.game_date == "100"
    assert (
        result.offer.observation.game_date != "100"
    )  # Historical save and Native date remain separate.
    first = bound.port.submit(result.offer, request_id="zero-port", intent_id="task")
    assert (
        bound.port.submit(result.offer, request_id="zero-port", intent_id="task")
        == first
    )
    assert bound.native.posts == [(bound.native.instance, "zero-port")]


@pytest.mark.parametrize(
    "fault",
    [
        "country_id",
        "fleet_id",
        "destination_system_id",
        "native_game_date",
        "world_identity",
        "sdk_fingerprint",
    ],
)
def test_zero_offer_wrong_binding_is_not_submit_eligible(bound, monkeypatch, fault):
    zero_bound(bound, monkeypatch, 0)
    bound.native.candidate.validation["runtime_evidence"][fault] = (
        "f" * 64 if fault == "sdk_fingerprint" else 1
    )
    result = bound.port.quote(
        bound.world, fleet_id=0, destination_system_id=0, authority=bound.grant
    )
    assert result.status == "unavailable" and result.offer is None
    assert bound.native.posts == []


def test_zero_offer_closed_window_between_quote_and_submit_is_post_zero(
    bound, monkeypatch
):
    zero_bound(bound, monkeypatch, 0)
    result = bound.port.quote(
        bound.world, fleet_id=0, destination_system_id=0, authority=bound.grant
    )
    assert result.status == "qualified"
    bound.window = False
    with pytest.raises(SessionWriteDenied):
        bound.port.submit(result.offer, request_id="zero-denied", intent_id="task")
    assert bound.native.posts == []


@pytest.mark.parametrize("origin,target", [(0, None), (1, 0)])
def test_runtime_reader_and_source_keep_fleet_owner_origin_target_zero(
    monkeypatch, origin, target
):
    from iag.platform.tests.test_runtime_military_observation import inputs

    saved, frame, _ = inputs()
    saved["domains"]["military"]["fleets"] = [fleet(0, 1)]

    def member(key_name, kind, **kw):
        return {"key": {"name": key_name}, "value": {"kind": kind, **kw}}

    movement = [
        member(
            "coordinate",
            "scope",
            entries=[member("origin", "integer_bits", value_uint=origin)],
        ),
        member("state", "token", name="move_idle"),
    ]
    if target is not None:
        movement.append(
            member(
                "target",
                "scope",
                entries=[
                    member(
                        "coordinate",
                        "scope",
                        entries=[member("origin", "integer_bits", value_uint=target)],
                    )
                ],
            )
        )
    monkeypatch.setattr(
        "iag.platform.runtime_military_observation.decode_native_members",
        lambda *args: {
            "content": [
                {"members": [member("movement_manager", "scope", entries=movement)]}
            ]
        },
    )
    batch = S(
        completed_count=1,
        world_identity=71,
        instance_id=81,
        actor_country_id=0,
        game_date=100,
        sdk_fingerprint=frame["sdk_fingerprint"],
        objects=[
            S(reference=0, qualified_accessors=[S(accessor="owner_ref", value=0)])
        ],
        model_dump=lambda **kw: {"synthetic": True},
    )
    calls = []
    grants = []
    client = S(bind_native_read=lambda **kw: grants.append(kw),
               inspect_native_objects=lambda **kw: (calls.append(kw), batch)[1])
    catalog = S(
        build_id=frame["build_id"],
        sdk_fingerprint=frame["sdk_fingerprint"],
        instance_id=81,
        native_object_query_types=("CFleet",),
        native_object_query_max_bytes=8192,
        native_object_frozen_time_budget_us=2000000,
    )
    read = read_native_fleets(
        client,
        catalog=catalog,
        context={"token": "offline-fixture"},
        frame=frame,
        fleet_ids=(0,),
        sdk={},
    )
    assert calls[0]["objects"] == (("CFleet", 0),) and calls[0]["country_id"] == 0
    assert grants[0]["country_id"] == grants[0]["controller_country_id"] == 0
    records = []
    result = observe_runtime_military(
        saved, frame=frame, read_fleets=lambda ids: read, sink=records.append
    )
    row = result["domains"]["military"]["fleets"][0]
    assert row["fleet_id"] == row["owner_country_id"] == 0
    assert row["movement"]["current_system_id"] == origin
    assert row["movement"]["target_system_id"] == target
    assert (
        result["domains"]["military"]["runtime_observation"]["status"]
        == "native_observation"
    )


def test_existing_paused_window_preserves_country_controller_and_native_date_zero():
    scopes = []
    session = {
        "country_id": 0,
        "pid": 7,
        "start_ticks": "8",
        "world_identity": 71,
        "instance_id": 81,
        "token": "offline-fixture",
        "build_id": "test-462",
        "sdk_fingerprint": "a" * 64,
        "decision_actor_identity": [0, 1, 1],
    }
    service = S(
        session_id="s",
        require_live_game=lambda: None,
        require_scope=lambda *args: scopes.append(args),
        _require_current_autonomy=lambda: None,
        _windows_native_session=session,
        _session_launch={"pipe": "offline-only"},
        automatic_turn=S(external_permit=None),
        _platform_native_status=lambda: {
            **session,
            "game_date": 0,
            "paused": True,
            "authorized": True,
            "single_player": True,
            "authorized_country_ids": [0],
        },
        _live_campaign_identity=lambda **kw: {
            "player_country_id": 0,
            "date": "2201.01.01",
        },
    )
    endpoint, context, status = paused_military_window(service, 0)
    frame = status(endpoint, context, "status")[2]["runtime_frame"]
    assert (
        frame["country_id"]
        == frame["player_country_id"]
        == frame["native_game_date"]
        == 0
    )
    assert scopes and all(country == 0 for _, country in scopes)


@pytest.mark.parametrize("origin,destination", [(0, 1), (1, 0)])
def test_platform_fleet_source_keeps_country_fleet_system_and_edge_zero(
    origin, destination
):
    from iag.platform.tests.test_runtime_military_observation import inputs

    _, frame, _ = inputs()
    saved = observation(
        game_date="2200.01.01",
        systems=[system(origin, [destination]), system(destination, [origin])],
        fleets=[fleet(0, origin)],
    )
    source = observe_runtime_military(
        saved,
        frame=frame,
        sink=lambda _: None,
        read_fleets=lambda ids: {
            "status": "native_observation",
            "frame": frame,
            "fleets": [
                {
                    "fleet_id": 0,
                    "owner_country_id": 0,
                    "movement": {
                        "current_system_id": origin,
                        "target_system_id": None,
                        "state": "move_idle",
                    },
                }
            ],
        },
    )
    countries = []

    def fleet_profile(*, owner):
        countries.append(owner)
        return saved["domains"]["military"]

    snapshot = S(
        identity=S(sha256=saved["snapshot_id"]),
        fleet_profile=fleet_profile,
        index=S(
            numeric_map=lambda name: {0: ""} if name == "country" else {0: "", 1: ""}
        ),
    )
    service = S(
        session_id=saved["session_id"],
        require_scope=lambda *args: None,
        _campaign_binding={"state": "bound"},
        observations=S(snapshot=snapshot),
        _desktop_native=True,
        read_only_planning=False,
        _military_world=lambda _: source,
    )
    result = PlatformService._windows_fleet_observation(service, 0)
    assert countries == [0]
    assert result["profiles"]["fleets"][0]["fleet_id"] == 0
    systems = {row["system_id"]: row for row in result["profiles"]["systems"]}
    assert set(systems) == {0, 1} and systems[origin]["hyperlane_neighbors"] == [
        destination
    ]
    assert result["runtime_observation"]["frame"]["country_id"] == 0


@pytest.mark.parametrize(
    "operation,arguments",
    [
        (
            "create_group",
            {"group_id": "0", "flagship_fleet_id": 0, "anchor_system_id": 0},
        ),
        (
            "create_operation",
            {"group_id": "0", "start_system_id": 0, "endpoint_system_id": 1},
        ),
        (
            "create_operation",
            {"group_id": "0", "start_system_id": 1, "endpoint_system_id": 0},
        ),
        (
            "create_operation",
            {
                "start_system_id": 1,
                "endpoint_system_id": 2,
                "flank_system_ids": [0],
                "left_flank_system_ids": [0],
                "right_flank_system_ids": [],
            },
        ),
        (
            "edit_operation",
            {
                "operation_id": "0",
                "group_updates": [{"group_id": "0", "anchor_system_id": 0}],
                "endpoint": 0,
                "flank_system_ids": [0],
            },
        ),
    ],
)
def test_platform_military_delegation_does_not_replace_semantic_zero(
    operation, arguments
):
    calls = []

    def capture(*args, **kwargs):
        calls.append((args, kwargs))
        return {"delegated": True}

    military = S(create_group=capture, create=capture, edit=capture)
    service = S(
        session_id="s",
        require_live_game=lambda: None,
        require_scope=lambda *args: None,
        _require_current_autonomy=lambda: None,
        empire_enabled=lambda _: True,
        military=lambda: military,
        visible=lambda _: {},
        _military_world=lambda _: {},
        military_authority=lambda _: None,
        _military_movement_port=lambda _: None,
        executor=S(submit_prepared=None),
    )
    result = PlatformService.military_action(
        service, 0, {"operation": operation, **copy.deepcopy(arguments)}
    )
    assert result == {"delegated": True} and calls[0][0][:2] == ("s", 0)
    forwarded = calls[0][0][2] if operation != "edit_operation" else calls[0][1]
    for key, value in arguments.items():
        if key == "operation_id":
            assert calls[0][0][2] == value
        else:
            assert forwarded[key] == value


@pytest.mark.parametrize("key", ["world_identity", "instance_id"])
def test_runtime_identity_zero_is_not_a_semantic_entity_id(key):
    context = {
        "build_id": "test-462",
        "sdk_fingerprint": "a" * 64,
        "process_id": 7,
        "process_start_ticks": "8",
        "world_identity": 71,
        "instance_id": 81,
        "country_id": 0,
    }
    context[key] = 0
    with pytest.raises(ValidationError):
        NativeCapabilityContext(**context)
