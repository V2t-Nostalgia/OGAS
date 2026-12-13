"""Current frame/Native predicate test doubles; no Native transport."""

from types import SimpleNamespace

import pytest

from iag.applications.native_discovery import ENUMERATION_BUDGET
from iag.stellaris.execution.native_runtime import NativeRuntimeOutcome
from iag.stellaris.execution.windows_fleet import execute_move, query_moves


def rig(monkeypatch, *, fleet_id=3, outcome=NativeRuntimeOutcome.REJECTED):
    current = {
        "build_id": "test-462",
        "sdk_fingerprint": "a" * 64,
        "world_identity": 71,
        "instance_id": 81,
        "country_id": 0,
        "player_country_id": 0,
        "game_date": "2201.01.01",
        "native_game_date": 100,
        "paused": True,
        "authorized": True,
        "single_player": True,
    }
    source = {
        "game_date": "2200.01.01",
        "save_sha256": "b" * 64,
        "profiles": {
            "fleets": [
                {
                    "fleet_id": fleet_id,
                    "ship_class": "shipclass_military",
                    "owner_country_id": 0,
                    "movement": {"current_system_id": 21},
                }
            ],
            "systems": [
                {"system_id": 7, "hyperlane_neighbors": [25]},
                {"system_id": 551, "hyperlane_neighbors": []},
            ],
        },
        "runtime_observation": {
            "status": "native_observation",
            "frame": current,
            "saved_source": {
                "source": "save",
                "snapshot_id": "b" * 64,
                "game_date": "2200.01.01",
            },
        },
        "fact_sources": {
            str(fleet_id): {
                "movement": {"source": "native_runtime"},
                "owner_country_id": {"source": "native_runtime"},
            }
        },
    }
    state = SimpleNamespace(
        source=source,
        calls=[],
        candidates=[],
        frame={
            "world_identity": 71,
            "instance_id": 81,
            "country_id": 0,
            "game_date": 100,
            "paused": True,
        },
    )

    def move(provider, frame, target, request_id, *, validate_only, expected_origin):
        state.calls.append((target, validate_only, expected_origin))
        response_outcome = outcome
        detail = (
            "native_is_valid_false_before_submit"
            if outcome == NativeRuntimeOutcome.REJECTED
            else "move_fleet_native_valid_not_submitted"
        )
        if not validate_only and outcome == NativeRuntimeOutcome.CONFIRMED:
            response_outcome = NativeRuntimeOutcome.PENDING
            detail = "native_posted_awaiting_save_verification"
        return SimpleNamespace(
            outcome=response_outcome,
            detail=detail,
            model_dump=lambda **_: {
                "outcome": response_outcome.value,
                "detail": detail,
            },
        )

    monkeypatch.setattr("iag.stellaris.execution.windows_fleet._bound_move", move)
    monkeypatch.setattr(
        "iag.stellaris.execution.windows_fleet.NativeCapability",
        lambda **kw: SimpleNamespace(**kw),
    )

    def register(candidate, response):
        state.candidates.append(candidate)
        return candidate

    service = SimpleNamespace(
        provider=SimpleNamespace(
            client=SimpleNamespace(
                inspect_campaign_identity=lambda: {
                    "player_country_id": 0,
                    "date": "2201.01.01",
                },
                describe_tools=lambda: SimpleNamespace(get=lambda *_: None),
            ),
            context=current,
        ),
        authority=SimpleNamespace(actor_country_id=0),
        windows_fleet_source=lambda _: state.source,
        store=SimpleNamespace(
            context=SimpleNamespace(model_dump=lambda **_: {}),
            register_windows_move=register,
            pending=list,
        ),
        _frame=lambda: state.frame,
        _record_offer=lambda *args: {"instance_id": "test-offer"},
    )
    state.service = service
    return state


def query(state, target=None):
    return query_moves(
        state.service,
        state.frame,
        {},
        target or {"fleet_id": 3, "destination_system_id": 551},
        {},
        {},
        1,
        {"coverage": {}, "rejected": [], "instances": [], "ranking": {"order_by": []}},
    )


def test_old_save_date_quotes_exact_nonadjacent_target_from_current_origin(monkeypatch):
    state = rig(monkeypatch)
    result = query(state)
    assert state.calls == [({"fleet_id": 3, "destination_system_id": 551}, True, 21)]
    assert result["status"] == "rule_not_satisfied"
    assert result["rejected"][0]["reason"] == "native_is_valid_false_before_submit"
    assert result["rejected"][0]["native_rule_false"] is True


@pytest.mark.parametrize("exact", [True, False])
def test_transport_move_reaches_current_native_quote(monkeypatch, exact):
    state = rig(monkeypatch, fleet_id=1362, outcome=NativeRuntimeOutcome.CONFIRMED)
    profiles = state.source["profiles"]
    profiles["fleets"][0].update(
        ship_class="shipclass_transport", movement={"current_system_id": 217}
    )
    profiles["systems"] = [{"system_id": 217, "hyperlane_neighbors": [87]}]
    target = {"fleet_id": 1362, "destination_system_id": 87}
    result = query_moves(
        state.service, state.frame, {}, target if exact else None, {}, {}, 1,
        {"coverage": {}, "rejected": [], "instances": [], "ranking": {"order_by": []}},
    )
    assert state.calls == [(target, True, 217)]
    assert result["status"] == "native_valid"
    assert len(result["instances"]) == 1


def test_transport_move_does_not_override_actor_or_native_rejection(monkeypatch):
    state = rig(monkeypatch)
    fleet = state.source["profiles"]["fleets"][0]
    fleet.update(ship_class="shipclass_transport", owner_country_id=1)
    assert query(state)["reason"] == "runtime_military_fleet_actor_mismatch"
    assert not state.calls
    fleet["owner_country_id"] = 0
    result = query(state)
    assert result["status"] == "rule_not_satisfied"
    assert result["instances"] == []
    assert state.calls == [({"fleet_id": 3, "destination_system_id": 551}, True, 21)]


def test_exact_fleet_target_after_large_save_prefix_is_not_dropped(monkeypatch):
    fleet_id = ENUMERATION_BUDGET + 1
    state = rig(monkeypatch, fleet_id=fleet_id)
    state.source["profiles"]["fleets"][:0] = [
        {"fleet_id": n, "ship_class": "shipclass_starbase"} for n in range(fleet_id)
    ]
    query(state, {"fleet_id": fleet_id, "destination_system_id": 551})
    assert state.calls == [
        ({"fleet_id": fleet_id, "destination_system_id": 551}, True, 21)
    ]


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("denied", "runtime_military_authorized_single_player_pause_required"),
        ("actor", "runtime_military_actor_mismatch"),
        ("frame", "runtime_military_actor_or_frame_mismatch"),
        ("fog", "destination_not_in_authorized_observation"),
    ],
)
def test_missing_or_denied_current_facts_keep_target_and_make_zero_calls(
    monkeypatch, fault, reason
):
    state = rig(monkeypatch)
    runtime = state.source["runtime_observation"]
    if fault == "denied":
        runtime["frame"]["authorized"] = False
    elif fault == "actor":
        runtime["frame"]["country_id"] = 1
    elif fault == "frame":
        runtime["frame"]["native_game_date"] += 1
    elif fault == "fog":
        state.source["profiles"]["systems"] = []
    result = query(state)
    assert result["status"] == "capability_gap"
    assert result["reason"] == reason
    assert result["requested_target"] == {"fleet_id": 3, "destination_system_id": 551}
    assert state.calls == []


@pytest.mark.parametrize("accepted", [False, True])
@pytest.mark.parametrize("fault", ["absent", "saved_position"])
def test_dated_fallback_exact_target_uses_native_proof_never_saved_origin(
    monkeypatch, accepted, fault
):
    state = rig(
        monkeypatch,
        outcome=NativeRuntimeOutcome.CONFIRMED
        if accepted
        else NativeRuntimeOutcome.REJECTED,
    )
    if fault == "absent":
        state.source["runtime_observation"].update(
            status="unavailable", reason="runtime_military_reader_unavailable"
        )
    else:
        state.source["fact_sources"]["3"]["movement"]["source"] = "save"
    result = query(state)
    assert state.calls == [({"fleet_id": 3, "destination_system_id": 551}, True, None)]
    assert result["status"] == ("native_valid" if accepted else "rule_not_satisfied")
    if accepted:
        proof = state.candidates[0].validation["runtime_evidence"]
        assert proof["origin_system_id"] is None
        assert proof["fleet_facts_status"] == "dated_save_fallback"
        assert proof["fleet_facts_reason"]
        assert proof["qualification_source"] == "current_native_target_validation"
    else:
        assert result["instances"] == []
        assert result["rejected"][0]["reason"] == "native_is_valid_false_before_submit"
    assert state.source["profiles"]["fleets"][0]["movement"]["current_system_id"] == 21
    assert all(
        call[1] for call in state.calls
    )  # No Post with absent/declined reader alone.


def test_dated_fallback_cannot_enumerate_from_saved_origin(monkeypatch):
    state = rig(monkeypatch)
    state.source["runtime_observation"].update(
        status="unavailable", reason="runtime_military_reader_unavailable"
    )
    result = query_moves(
        state.service,
        state.frame,
        {},
        None,
        {},
        {},
        1,
        {"coverage": {}, "rejected": [], "instances": [], "ranking": {"order_by": []}},
    )
    assert result["reason"] == "runtime_military_reader_unavailable"
    assert state.calls == []


def test_accepted_quote_keeps_runtime_and_save_evidence_separate(monkeypatch):
    state = rig(monkeypatch, outcome=NativeRuntimeOutcome.CONFIRMED)
    assert query(state)["status"] == "native_valid"
    proof = state.candidates[0].validation
    assert proof["runtime_evidence"]["game_date"] == "2201.01.01"
    assert proof["save_evidence"]["game_date"] == "2200.01.01"
    assert proof["submitted"] is False
    assert all(call[1] for call in state.calls)


@pytest.mark.parametrize("runtime_origin", [True, False])
def test_execute_uses_current_origin_and_still_checks_native_date(
    monkeypatch, runtime_origin
):
    state = rig(monkeypatch, outcome=NativeRuntimeOutcome.CONFIRMED)
    if not runtime_origin:
        state.source["runtime_observation"].update(
            status="unavailable", reason="runtime_military_reader_unavailable"
        )
    query(state)
    candidate = state.candidates[0]
    target = {"fleet_id": 3, "destination_system_id": 551}
    action = SimpleNamespace(
        candidate=SimpleNamespace(candidate_id=candidate.candidate_id),
        target=SimpleNamespace(model_dump=lambda **_: target),
        authority=SimpleNamespace(actor_country_id=0),
        request_id="post-1",
        source_snapshot=SimpleNamespace(game_date="100"),
    )
    state.service.provider.store = SimpleNamespace(
        get=lambda _: candidate,
        reserve=lambda *_: None,
        reject_before_post=lambda *args: {"rejected": args[2]},
        finish=lambda *args: args[-1],
    )
    state.service.provider._operator = SimpleNamespace(status=lambda: state.frame)
    result = execute_move(state.service.provider, action)
    assert result["submitted"] is True
    assert (
        result["native_runtime_result"]["outcome"] == NativeRuntimeOutcome.PENDING.value
    )
    assert state.calls[-1] == (target, False, 21 if runtime_origin else None)
    before = list(state.calls)
    state.frame["game_date"] = 101
    assert (
        execute_move(state.service.provider, action)["rejected"]
        == "Fleet decision window changed"
    )
    assert state.calls == before
