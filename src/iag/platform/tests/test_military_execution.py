from __future__ import annotations

import threading
from dataclasses import replace
from types import SimpleNamespace

import pytest

from iag.military.broker import NativeBrokerAdapter
from iag.military.model import MilitaryWorldView
from iag.military.tests.support import plan_tree
from iag.military.tests.test_service import authority
from iag.platform.military_execution import native_movement_port
from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import MoveFleetTarget
from iag.stellaris.execution.broker import (
    CandidateIdentity,
    PreparedAction,
    SourceSnapshot,
)


class FakeNativePlay:
    """Explicit Native offer/ledger boundary. No transport or game process."""

    def __init__(self, world, grant):
        self.world, self.authority = world, grant
        self.campaign_id = world.session_id
        self.context = SimpleNamespace(
            world_identity=71, instance_id=81, build_id="fake-exact-build"
        )
        self.instance = "a" * 32
        target = MoveFleetTarget(fleet_id=11, destination_system_id=4)
        self.action = PreparedAction(
            request_id="play-" + self.instance,
            action_intent_id=self.instance,
            application_id="fleet_operations",
            action_type="move_fleet",
            target=target,
            candidate=CandidateIdentity.for_target("b" * 64, target),
            authority=grant,
            source_snapshot=SourceSnapshot(
                campaign_id=world.session_id,
                revision=1,
                source_kind="native_state",
                native_state_sha256="c" * 64,
                world_identity=71,
                runtime_instance_id=81,
                game_date=world.game_date,
            ),
        )
        self.candidate = SimpleNamespace(
            actor_country_id=0,
            context=self.context,
            validation={
                "native_is_valid": True,
                "submitted": False,
                "save_evidence": {"save_sha256": world.snapshot_id},
            },
        )
        self.results = {}
        self.posts = []
        self.unknown = False
        self.store = SimpleNamespace(
            get=lambda _: self.candidate,
            context=self.context,
            broker_result=lambda request_id, fingerprint: (
                request_id in self.results,
                self.results.get(request_id),
            ),
        )
        self.broker = SimpleNamespace(
            _execution_fingerprint=lambda action: action.candidate.target_sha256
        )

    def _offer_action(self, instance, request_id=None):
        assert instance == self.instance
        return self.action.model_copy(
            update={"request_id": request_id or self.action.request_id}
        )

    def execute_instance(self, instance, *, request_id):
        self.posts.append((instance, request_id))
        result = {
            "status": "unknown" if self.unknown else "provisional_pending_save",
            "evidence": {"test_double": True, "offer": instance},
        }
        self.results[request_id] = result
        if self.unknown:
            raise TimeoutError("fake uncertain post")
        return result

    def execute_recorded_instance(self, instance, *, request_id):
        return self.results[request_id]


@pytest.fixture
def bound(monkeypatch):
    world = MilitaryWorldView.from_observation(plan_tree())
    grant = authority()
    native = FakeNativePlay(world, grant)
    state = SimpleNamespace(
        world=world,
        grant=grant,
        window=True,
        native=native,
        queries=[],
        report={
            "status": "native_valid",
            "instances": [{"instance_id": native.instance}],
        },
    )
    ports = SimpleNamespace(
        lock=threading.RLock(),
        adapters={"fleet_operations": SimpleNamespace(service=lambda *_: native)},
    )

    def query(service, **arguments):
        assert arguments["allow_pause"] is False
        assert arguments["target"] == {"fleet_id": 11, "destination_system_id": 4}
        state.queries.append(arguments)
        return state.report

    monkeypatch.setattr("iag.platform.military_execution.query_native_actions", query)

    def window():
        if not state.window:
            raise SessionWriteDenied("read_only_planning_or_window_closed")

    state.port = native_movement_port(
        ports,
        current_world=lambda _: state.world,
        current_authority=lambda _: state.grant,
        check_window=window,
    )
    return state


def qualified(state):
    return state.port.quote(
        state.world, fleet_id=11, destination_system_id=4, authority=authority()
    )


def test_full_internal_offer_keeps_distinct_save_and_native_bindings(bound):
    result = qualified(bound)
    assert result.status == "qualified"
    offer = result.offer
    assert offer.action is bound.native.action or offer.action == bound.native.action
    assert offer.observation.save_sha256 == bound.world.snapshot_id
    assert offer.action.source_snapshot.source_kind == "native_state"
    assert offer.evidence["submitted"] is False
    assert bound.native.posts == []
    out = bound.port.submit(
        offer, request_id="army-stable-1", intent_id="military-task"
    )
    assert out["status"] == "provisional_pending_save"
    assert bound.native.posts == [(bound.native.instance, "army-stable-1")]
    assert (
        bound.port.submit(offer, request_id="army-stable-1", intent_id="military-task")
        == out
    )
    assert len(bound.native.posts) == 1


@pytest.mark.parametrize("fault", ["actor", "target", "source", "context", "proof"])
def test_mismatched_internal_offer_never_becomes_effectful(bound, fault):
    if fault == "actor":
        bound.native.candidate.actor_country_id = 1
    elif fault == "target":
        bound.native.action = bound.native.action.model_copy(
            update={"target": MoveFleetTarget(fleet_id=11, destination_system_id=5)}
        )
    elif fault == "source":
        bound.native.candidate.validation["save_evidence"]["save_sha256"] = "d" * 64
    elif fault == "context":
        bound.native.candidate.context = SimpleNamespace(
            world_identity=71, instance_id=81, build_id="other-build"
        )
    else:
        bound.native.candidate.validation = {
            "native_is_valid": True
        }  # cropped public data isn't a binding
    result = qualified(bound)
    assert result.status == "unavailable"
    assert result.offer is None
    assert bound.native.posts == []


@pytest.mark.parametrize(
    "status,rejected",
    [("rule_not_satisfied", True), ("capability_gap", False), ("native_valid", False)],
)
def test_negative_or_missing_current_quote_has_zero_submission(bound, status, rejected):
    bound.report = {
        "status": status,
        "reason": "specific_native_reason",
        "instances": [],
        "rejected": [
            {
                "target": {"fleet_id": 11, "destination_system_id": 4},
                "native_rule_false": rejected,
                "reason": "specific_native_reason",
            }
        ],
    }
    result = qualified(bound)
    assert result.status == ("rejected" if rejected else "unavailable")
    assert result.reason == "specific_native_reason"
    assert bound.native.posts == []


@pytest.mark.parametrize("fault", ["readonly", "authority", "snapshot"])
def test_current_platform_gate_denies_before_quote(bound, fault):
    if fault == "readonly":
        bound.window = False
    elif fault == "authority":
        bound.grant = authority().model_copy(update={"execution_authorized": False})
    else:
        bound.world = replace(bound.world, snapshot_id="e" * 64)
    result = bound.port.quote(
        MilitaryWorldView.from_observation(plan_tree()),
        fleet_id=11,
        destination_system_id=4,
        authority=authority(),
    )
    assert result.status == "unavailable"
    assert bound.queries == bound.native.posts == []


def test_window_or_authority_change_after_quote_denies_before_submit(bound):
    offer = qualified(bound).offer
    bound.window = False
    with pytest.raises(SessionWriteDenied):
        bound.port.submit(offer, request_id="army-denied", intent_id="task")
    assert bound.native.posts == []


def test_unknown_native_outcome_retains_request_truth_without_resend(bound):
    adapter = NativeBrokerAdapter(movement_port=bound.port)
    action = adapter.prepare_move(
        bound.world,
        fleet_id=11,
        destination_system_id=4,
        request_id="army-unknown",
        intent_id="task",
        authority=authority(),
    )
    bound.native.unknown = True
    assert adapter.execute(action).unknown
    assert adapter.execute(action).unknown
    assert len(bound.native.posts) == 1


def test_upper_bound_native_grant_need_not_equal_narrow_platform_grant(bound):
    bound.grant = authority().model_copy(
        update={"granted_action_types": ("move_fleet",)}
    )
    result = bound.port.quote(
        bound.world, fleet_id=11, destination_system_id=4, authority=bound.grant
    )
    assert result.status == "qualified"
    assert result.offer.authority != result.offer.action.authority


def test_changed_native_build_after_quote_never_reaches_effectful_callback(bound):
    offer = qualified(bound).offer
    bound.native.store.context = SimpleNamespace(
        world_identity=71, instance_id=81, build_id="other-build"
    )
    with pytest.raises(SessionWriteDenied, match="build_or_frame_changed"):
        bound.port.submit(offer, request_id="changed-build", intent_id="task")
    assert bound.native.posts == []


def test_current_noncombat_fleet_never_requests_a_quote(bound):
    row = replace(bound.world.fleet(11), ship_class="shipclass_science_ship")
    bound.world = replace(bound.world, fleets={11: row})
    assert qualified(bound).status == "unavailable"
    assert bound.queries == bound.native.posts == []


def test_nonadjacent_native_rejection_keeps_its_actual_reason(bound):
    bound.report = {
        "status": "rule_not_satisfied",
        "instances": [],
        "reason": "no_native_valid_runtime_target",
        "rejected": [
            {
                "target": {"fleet_id": 11, "destination_system_id": 4},
                "native_rule_false": True,
                "reason": "native_is_valid_false_before_submit",
            }
        ],
    }
    result = qualified(bound)
    assert result.status == "rejected"
    assert result.reason == "native_is_valid_false_before_submit"
    assert bound.native.posts == []


def bind_runtime_proof(bound):
    bound.native.context.sdk_fingerprint = "a" * 64
    bound.world = replace(
        bound.world, source="runtime_military_observation", game_date="2205.01.01"
    )
    bound.native.action = bound.native.action.model_copy(
        update={
            "source_snapshot": bound.native.action.source_snapshot.model_copy(
                update={"game_date": "100"}
            )
        }
    )
    bound.native.candidate.validation["runtime_evidence"] = {
        "source": "native_runtime",
        "build_id": "fake-exact-build",
        "sdk_fingerprint": "a" * 64,
        "world_identity": 71,
        "instance_id": 81,
        "country_id": 0,
        "player_country_id": 0,
        "game_date": "2205.01.01",
        "native_game_date": 100,
        "fleet_id": 11,
        "destination_system_id": 4,
        "origin_system_id": 1,
        "authorized": True,
        "single_player": True,
        "paused": True,
    }


def test_runtime_proof_replaces_save_date_identity_gate_but_not_native_binding(bound):
    old_world = bound.world
    bind_runtime_proof(bound)
    bound.native.candidate.validation["save_evidence"]["save_sha256"] = "d" * 64
    result = bound.port.quote(
        old_world, fleet_id=11, destination_system_id=4, authority=authority()
    )
    assert result.status == "qualified"
    assert result.offer.observation.game_date == old_world.game_date
    assert result.offer.action.source_snapshot.game_date == "100"
    assert bound.native.posts == []
    out = bound.port.submit(result.offer, request_id="runtime-offer", intent_id="task")
    assert out["status"] == "provisional_pending_save"
    assert len(bound.native.posts) == 1


@pytest.mark.parametrize(
    "field,value",
    [
        ("native_game_date", 101),
        ("country_id", 1),
        ("world_identity", 72),
        ("sdk_fingerprint", "f" * 64),
        ("destination_system_id", 5),
        ("authorized", False),
    ],
)
def test_runtime_proof_mismatch_makes_zero_effectful_callbacks(bound, field, value):
    bind_runtime_proof(bound)
    bound.native.candidate.validation["runtime_evidence"][field] = value
    result = qualified(bound)
    assert result.status == "unavailable"
    assert result.reason == "current_move_offer_binding_mismatch"
    assert bound.native.posts == []


def test_runtime_observation_does_not_bypass_campaign_identity(bound):
    original = bound.world
    bind_runtime_proof(bound)
    bound.world = replace(bound.world, session_id="other-campaign")
    result = bound.port.quote(
        original, fleet_id=11, destination_system_id=4, authority=authority()
    )
    assert result.reason == "military_campaign_changed"
    assert bound.queries == bound.native.posts == []


def test_unknown_dated_fleet_can_execute_only_the_exact_current_native_offer(bound):
    bind_runtime_proof(bound)
    row = replace(
        bound.world.fleet(11), can_move=None, mobile=None, valid_for_combat=None
    )
    bound.world = replace(bound.world, fleets={11: row})
    bound.native.candidate.validation["runtime_evidence"].update(
        origin_system_id=None,
        fleet_facts_status="dated_save_fallback",
        fleet_facts_reason="runtime_military_reader_unavailable",
        qualification_source="current_native_target_validation",
    )
    result = qualified(bound)
    assert result.status == "qualified"
    assert bound.world.fleet(11).can_move is None
    assert bound.native.posts == []
    assert (
        bound.port.submit(result.offer, request_id="dated-exact", intent_id="task")[
            "status"
        ]
        == "provisional_pending_save"
    )
    assert len(bound.native.posts) == 1
