"""Real MovementPort quote composition over fake offers; no transport/game."""

import json
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest

from iag.harness.intent_ledger import IntentLedger
from iag.harness.storage import HarnessStore
from iag.military.broker import MovementPort
from iag.military.model import MilitaryWorldView
from iag.military.tests.support import plan_tree
from iag.military.tests.test_service import authority
from iag.platform.intent_military import (
    execute_move_intent,
    make_military_intent_port,
)
from iag.platform.military_execution import native_movement_port
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests.test_military_execution import FakeNativePlay
from iag.stellaris.execution.action_registry import MoveFleetTarget
from iag.stellaris.execution.broker import CandidateIdentity
from iag.stellaris.execution.intent_contract import freeze_intent
from iag.stellaris.execution.intent_execution import IntentExecutor
from iag.stellaris.execution.intent_ports import ProductionClosedPort, rejection
from iag.stellaris.execution.tests.intent_fixtures import Clock, CountingPort
from iag.stellaris.execution.tests.test_intent_contract import context, frame, proposal


def move_intent(world, *, replace_order=False, origin=True, key="move-1"):
    p = proposal("move_fleet")
    p.update(
        logical_key=key,
        targets=[
            {"kind": "fleet", "id": 11, "generation": 7, "owner_country_id": 0},
            {"kind": "system", "id": 4, "generation": 3},
        ],
        move={
            "expected_origin": {"kind": "system", "id": 1, "generation": 2}
            if origin
            else None,
            "replace_existing_order": replace_order,
        },
    )
    ctx = context()
    ctx.update(
        campaign_id=world.session_id,
        department="military",
        application_id="fleet_operations",
    )
    return freeze_intent(p, context=ctx, decision_frame=frame())


@pytest.fixture
def scene(monkeypatch, tmp_path):
    world = MilitaryWorldView.from_observation(plan_tree())
    grant = authority()
    native = FakeNativePlay(world, grant)
    native.context.sdk_fingerprint = "sdk-0"
    native.context.build_id = "exact462"
    # The real port validates these current Native facts independently of the
    # historical save observation. Neither IsValid nor the save is our fact read.
    native.action = native.action.model_copy(
        update={
            "source_snapshot": native.action.source_snapshot.model_copy(
                update={"game_date": "1040"}
            )
        }
    )
    native.candidate.validation["runtime_evidence"] = {
        "source": "native_runtime",
        "build_id": "exact462",
        "sdk_fingerprint": "sdk-0",
        "world_identity": 71,
        "instance_id": 81,
        "country_id": 0,
        "fleet_id": 11,
        "destination_system_id": 4,
        "native_game_date": 1040,
        "paused": True,
        "single_player": True,
        "authorized": True,
    }
    state = SimpleNamespace(
        world=world,
        grant=grant,
        native=native,
        intent=move_intent(world),
        clock=Clock(),
        ledger=IntentLedger(HarnessStore(tmp_path / "harness.sqlite")),
        native_quotes=0,
        old_submits=0,
        closes=0,
        checks=0,
        reads=0,
        gate=None,
        on_quote=None,
        on_read=None,
        facts=None,
        no_cost=True,
        no_cost_change=None,
        window_change=None,
        last_offer=None,
    )
    p = state.intent.to_dict()
    state.facts = {
        "source": "native_runtime",
        "witness_id": "fleet-facts-462",
        "execution_frame_id": "current-frame-1",
        "game_day": "2201.02.05",
        "fleet_exists": True,
        "targets": deepcopy(p["targets"]),
        "current_origin": deepcopy(p["move"]["expected_origin"]),
        "current_order": {"state": "idle"},
    }

    def query(service, **args):
        assert args["target"] == {"fleet_id": 11, "destination_system_id": 4}
        assert args["allow_pause"] is False
        state.native_quotes += 1
        if state.on_quote:
            state.on_quote()
        return {
            "status": "native_valid",
            "instances": [{"instance_id": native.instance}],
        }

    monkeypatch.setattr("iag.platform.military_execution.query_native_actions", query)

    def legacy_gate():
        if state.gate is not None:
            raise SessionWriteDenied(state.gate["reason"])

    native_ports = SimpleNamespace(
        lock=threading.RLock(),
        adapters={"fleet_operations": SimpleNamespace(service=lambda *_: native)},
    )
    legacy = native_movement_port(
        native_ports,
        current_world=lambda _: state.world,
        current_authority=lambda _: state.grant,
        check_window=legacy_gate,
    )

    def quote(*args, **kwargs):
        result = legacy.quote(*args, **kwargs)
        state.last_offer = result.offer
        return result

    def old_submit(*args, **kwargs):
        state.old_submits += 1
        return legacy.submit(*args, **kwargs)

    state.movement = MovementPort(quote, old_submit)

    def open_window(intent):
        window = {
            "window_id": "window-1",
            "game_day": "2201.02.05",
            "deadline_monotonic": 10.0,
            "scope_binding": deepcopy(intent["origin"]),
            "build_id": "exact462",
            "sdk_fingerprint": "sdk-0",
            "permit_id": "existing-permit",
        }
        if state.window_change:
            state.window_change(window)
        return window

    def check_window(intent, window):
        state.checks += 1
        return state.gate

    def close_window(window):
        state.closes += 1

    def read_current(intent, window):
        state.reads += 1
        if state.on_read:
            state.on_read()
        return deepcopy(state.facts)

    def read_no_cost(intent, window, offer):
        if not state.no_cost:
            return None
        evidence = {
            "source": "native_runtime",
            "witness_id": "move-no-cost-462",
            "execution_frame_id": state.facts["execution_frame_id"],
            "game_day": state.facts["game_day"],
            "candidate_id": offer.action.candidate.candidate_id,
            "targets": deepcopy(intent["targets"]),
            "amount": deepcopy(intent["amount"]),
            "cost_status": "engine_no_cost",
            "debits_fixed": {},
            "credits_fixed": {},
            "monthly_upkeep_fixed": {},
        }
        if state.no_cost_change:
            state.no_cost_change(evidence)
        return evidence

    state.callbacks = {
        "open_window": open_window,
        "check_window": check_window,
        "close_window": close_window,
        "current_world": lambda *_: state.world,
        "current_authority": lambda *_: state.grant,
        "read_current": read_current,
        "read_no_cost": read_no_cost,
        "monotonic": state.clock,
    }
    yield state
    assert state.old_submits == 0
    assert state.native.posts == []


def run(s):
    result = execute_move_intent(s.ledger, s.intent, s.movement, **s.callbacks)
    assert result["send_right_reserved"] is False
    assert result["reservations"] == {}
    assert result["mode"] == "quote_only" and result["write_enabled"] is False
    assert s.closes == 1
    return result


def quote_result(result):
    return [a["payload"] for a in result["audit"] if a["event"] == "quote_result"][-1]


def test_current_move_uses_shared_engine_and_server_mapping(scene):
    result = run(scene)
    assert result["status"] == "quoted"
    assert result["reason"] == "conditional_submit_unqualified"
    assert result["quote_count"] == scene.native_quotes == 1
    q = result["evidence"]["quote"]
    assert q["targets"] == scene.intent.to_dict()["targets"]
    assert q["cost_status"] == "engine_no_cost"
    mapping = quote_result(result)["result"]["server_mapping"]
    assert mapping["prepared_action"] == scene.last_offer.action.model_dump(mode="json")
    assert mapping["candidate"] == scene.last_offer.action.candidate.model_dump(
        mode="json"
    )
    assert mapping["authority"] == scene.grant.model_dump(mode="json")
    assert mapping["intent_request_id"] == scene.intent.request_id
    assert "server_mapping" not in q and "prepared_action" not in q
    again = execute_move_intent(
        scene.ledger, scene.intent, scene.movement, **scene.callbacks
    )
    assert (
        again["status"] == "quoted" and scene.native_quotes == 1 and scene.closes == 1
    )


@pytest.mark.parametrize(
    "fault,status,reason",
    [
        ("gone", "target_gone", "current_fleet_gone"),
        ("owner", "ownership_changed", "current_fleet_owner_changed"),
        ("generation", "target_gone", "move_target_generation_changed"),
        ("origin", "route_invalid", "expected_origin_changed"),
        ("origin_generation", "route_invalid", "expected_origin_changed"),
        ("system", "target_gone", "move_target_id_changed"),
    ],
)
def test_explicit_current_target_changes_never_substitute(scene, fault, status, reason):
    if fault == "gone":
        scene.facts["fleet_exists"] = False
        scene.facts["targets"] = None
    elif fault == "owner":
        scene.facts["targets"][0]["owner_country_id"] = 2
    elif fault == "generation":
        scene.facts["targets"][0]["generation"] += 1
    elif fault in {"origin", "origin_generation"}:
        scene.facts["current_origin"]["id" if fault == "origin" else "generation"] += 1
    else:
        scene.facts["targets"][1]["id"] = 5
        scene.facts["targets"][1]["display_name"] = "Same name"
    result = run(scene)
    assert result["status"] == status and result["reason"] == reason
    assert result["quote_count"] == 1 and scene.native_quotes == 0


@pytest.mark.parametrize("replace_order", [False, True])
def test_different_order_requires_explicit_replacement(scene, replace_order):
    scene.intent = move_intent(scene.world, replace_order=replace_order)
    scene.facts["current_order"] = {
        "state": "moving",
        "targets": deepcopy(scene.facts["targets"]),
        "amount": scene.intent.to_dict()["amount"],
    }
    scene.facts["current_order"]["targets"][1]["id"] = 5
    result = run(scene)
    assert result["status"] == (
        "quoted" if replace_order else "existing_order_conflict"
    )
    assert result["quote_count"] == 1
    assert scene.native_quotes == int(replace_order)


@pytest.mark.parametrize("replace_order", [False, True])
def test_same_current_order_is_neutral_and_never_posts(scene, replace_order):
    scene.intent = move_intent(scene.world, replace_order=replace_order)
    scene.facts["current_order"] = {
        "state": "moving",
        "targets": deepcopy(scene.facts["targets"]),
        "amount": scene.intent.to_dict()["amount"],
    }
    scene.facts["existing_request_id"] = "previous-request"
    result = run(scene)
    assert (
        result["status"] == "already_in_effect"
        and result["reason"] == "already_en_route"
    )
    assert result["evidence"]["current_order"] == scene.facts["current_order"]
    assert result["evidence"]["existing_request_id"] == "previous-request"
    assert result["evidence"]["source"] == "native_runtime"
    assert result["quote_count"] == 1 and scene.native_quotes == 0


@pytest.mark.parametrize(
    "fault", ["absent", "saved", "order", "generation", "owner", "origin"]
)
def test_incomplete_current_facts_keep_readonly_quote_as_unknown(scene, fault):
    scene.no_cost = False
    if fault == "absent":
        scene.callbacks["read_current"] = None
    elif fault == "saved":
        scene.facts["source"] = "save"
    elif fault == "order":
        scene.facts["current_order"] = None
    elif fault == "generation":
        del scene.facts["targets"][0]["generation"]
    elif fault == "owner":
        del scene.facts["targets"][0]["owner_country_id"]
    else:
        scene.facts["current_origin"] = None
    result = run(scene)
    assert result["status"] == "quote_unavailable"
    assert result["quote_count"] == scene.native_quotes == 1
    q = result["evidence"]["quote"]
    assert q["targets"] == [] and q["cost_status"] == "unknown"
    assert q["debits_fixed"] is None
    assert q["evidence"]["native_is_valid"] is True
    assert q["evidence"]["current_facts_status"] == "unknown"
    assert (
        quote_result(result)["result"]["server_mapping"]["offer_id"]
        == scene.native.instance
    )


@pytest.mark.parametrize(
    "fault",
    ["absent", "saved", "candidate", "frame", "amount", "target", "nonzero", "bool"],
)
def test_empty_money_is_not_a_no_cost_witness(scene, fault):
    if fault == "absent":
        scene.no_cost = False
    else:

        def change(w):
            if fault == "saved":
                w["source"] = "save"
            elif fault == "candidate":
                w["candidate_id"] = "old-candidate"
            elif fault == "frame":
                w["execution_frame_id"] = "saved-frame"
            elif fault == "amount":
                w["amount"]["quantity_fixed"] *= 2
            elif fault == "target":
                w["targets"][1]["generation"] += 1
            else:
                w["debits_fixed"] = {"energy": False if fault == "bool" else 1}

        scene.no_cost_change = change
    result = run(scene)
    assert (
        result["status"] == "quote_unavailable" and result["reason"] == "unknown_cost"
    )
    q = result["evidence"]["quote"]
    assert q["cost_status"] == "unknown" and q["monthly_upkeep_fixed"] is None
    assert "qualification_witness" not in q["evidence"]
    assert result["quote_count"] == scene.native_quotes == 1


@pytest.mark.parametrize("when", ["before", "after"])
def test_revocation_is_checked_before_and_after_quote(scene, when):
    def revoke():
        scene.grant = scene.grant.model_copy(update={"execution_authorized": False})

    if when == "before":
        revoke()
    else:
        scene.on_quote = revoke
    result = run(scene)
    assert result["status"] == "scope_denied"
    assert result["quote_count"] == scene.native_quotes == int(when == "after")


@pytest.mark.parametrize(
    "field,status",
    [
        ("timeline_id", "scope_denied"),
        ("actor_country_id", "scope_denied"),
        ("scope_generation", "scope_denied"),
        ("build_id", "build_unqualified"),
        ("sdk_fingerprint", "build_unqualified"),
    ],
)
def test_common_window_binding_stays_enforced(scene, field, status):
    def change(w):
        target = w if field in {"build_id", "sdk_fingerprint"} else w["scope_binding"]
        target[field] = "changed"

    scene.window_change = change
    result = run(scene)
    assert (
        result["status"] == status and result["quote_count"] == scene.native_quotes == 0
    )


def test_multiplayer_gate_is_not_relaxed(scene):
    scene.gate = rejection("multiplayer_locked", "multiplayer_guard_locked")
    result = run(scene)
    assert result["status"] == "multiplayer_locked"
    assert result["quote_count"] == scene.native_quotes == 0


@pytest.mark.parametrize("always_expired", [False, True])
def test_check_expiry_uses_only_common_bounded_requote(scene, always_expired):
    def read():
        if scene.reads == 3 or (always_expired and scene.reads == 6):
            scene.facts["execution_frame_id"] += "-next"

    scene.on_read = read
    result = run(scene)
    assert result["status"] == (
        "quote_refresh_exhausted" if always_expired else "quoted"
    )
    assert result["quote_count"] == scene.native_quotes == 2


def test_historical_saved_day_current_native_offer_and_decision_remain_separate(scene):
    result = run(scene)
    q = result["evidence"]["quote"]
    assert result["intent"]["origin"]["decision_game_day"] == "2201.01.30"
    assert result["intent"]["valid_through_game_day"] == "2201.02.30"
    assert q["game_day"] == "2201.02.05"
    assert q["evidence"]["observation_source"]["source_kind"] == "save"
    assert q["evidence"]["observation_source"]["game_date"] == scene.world.game_date
    assert q["evidence"]["native_source"]["source_kind"] == "native_state"
    assert q["evidence"]["native_source"]["game_date"] == "1040"
    assert result["status"] == "quoted"


def test_expired_intent_never_obtains_a_quote(scene):
    scene.window_change = lambda w: w.update(game_day="2201.03.01")
    result = run(scene)
    assert result["status"] == "intent_expired"
    assert result["quote_count"] == scene.native_quotes == 0


def test_production_port_independently_rejects_direct_submit(scene):
    port = make_military_intent_port(scene.movement, **scene.callbacks)
    assert isinstance(port, ProductionClosedPort) and port.write_enabled is False
    assert not port.proof_registry
    assert port.submit_if({"enabled": True, "proof": True}) == rejection(
        "build_unqualified", "conditional_submit_unqualified"
    )


@pytest.mark.parametrize("fault", ["source", "witness", "target", "amount"])
def test_common_core_rejects_mismatched_already_en_route_proof(scene, fault):
    p = scene.intent.to_dict()
    evidence = {
        "source": "native_runtime",
        "witness_id": "current-order-proof",
        "current_order": {
            "state": "moving",
            "targets": p["targets"],
            "amount": p["amount"],
        },
    }
    if fault == "source":
        evidence["source"] = "save"
    elif fault == "witness":
        del evidence["witness_id"]
    elif fault == "target":
        evidence["current_order"]["targets"][1]["generation"] += 1
    else:
        evidence["current_order"]["amount"]["quantity_fixed"] *= 2
    port = CountingPort(
        scene.intent,
        quotes=[
            {
                "status": "already_in_effect",
                "reason": "already_en_route",
                "evidence": evidence,
            }
        ],
    )
    result = IntentExecutor(scene.ledger, port, monotonic=port.clock).execute(
        scene.intent
    )
    assert result["status"] == "quote_unavailable"
    assert port.quote_calls == 1 and port.posts == port.submit_calls == 0
    assert not result["send_right_reserved"] and result["reservations"] == {}


def test_offer_target_changed_even_same_name_is_not_rebound(scene):
    target = MoveFleetTarget(fleet_id=11, destination_system_id=5)
    scene.native.action = scene.native.action.model_copy(
        update={
            "target": target,
            "candidate": CandidateIdentity.for_target("other", target),
        }
    )
    result = run(scene)
    assert result["status"] == "quote_unavailable"
    assert result["quote_count"] == scene.native_quotes == 1


def test_server_evidence_is_not_copied_to_public_quote(scene):
    scene.native.candidate.validation["internal_test_marker"] = "server-private-marker"
    result = run(scene)
    assert "server-private-marker" not in json.dumps(result["evidence"]["quote"])
    mapping = quote_result(result)["result"]["server_mapping"]
    assert mapping["native_evidence"]["internal_test_marker"] == "server-private-marker"


def test_current_world_saved_location_is_never_used_for_origin(scene):
    assert scene.world.fleet(11).system_id != 4
    scene.facts["current_origin"] = {"kind": "system", "id": 4, "generation": 3}
    result = run(scene)
    assert (
        result["status"] == "route_invalid"
        and result["reason"] == "expected_origin_changed"
    )
    assert scene.native_quotes == 0


def test_no_origin_constraint_does_not_invent_an_origin(scene):
    scene.intent = move_intent(scene.world, origin=False)
    scene.facts["current_origin"] = None
    result = run(scene)
    assert result["status"] == "quoted" and scene.native_quotes == 1


@pytest.mark.parametrize("fault", ["target_generation", "amount", "saved", "witness"])
def test_incomplete_or_historical_same_order_never_claims_already_en_route(
    scene, fault
):
    scene.facts["current_order"] = {
        "state": "moving",
        "targets": deepcopy(scene.facts["targets"]),
        "amount": scene.intent.to_dict()["amount"],
    }
    if fault == "target_generation":
        del scene.facts["current_order"]["targets"][1]["generation"]
    elif fault == "amount":
        scene.facts["current_order"]["amount"] = {}
    elif fault == "saved":
        scene.facts["source"] = "save"
    else:
        del scene.facts["witness_id"]
    scene.no_cost = False
    result = run(scene)
    assert result["status"] == "quote_unavailable"
    assert result["quote_count"] == scene.native_quotes == 1
    assert result["evidence"]["quote"]["evidence"]["current_facts_status"] == "unknown"


def test_generation_reuse_with_different_owner_is_still_a_different_fleet(scene):
    scene.facts["targets"][0].update(generation=8, owner_country_id=2)
    result = run(scene)
    assert result["status"] == "target_gone"
    assert result["reason"] == "move_target_generation_changed"
    assert scene.native_quotes == 0


def test_same_name_different_current_order_does_not_match_target(scene):
    scene.facts["current_order"] = {
        "state": "moving",
        "targets": deepcopy(scene.facts["targets"]),
        "amount": scene.intent.to_dict()["amount"],
    }
    scene.facts["targets"][1]["display_name"] = "Same name"
    scene.facts["current_order"]["targets"][1].update(id=5, display_name="Same name")
    result = run(scene)
    assert result["status"] == "existing_order_conflict" and scene.native_quotes == 0


@pytest.mark.parametrize("when", ["after_quote", "last_check"])
def test_current_owner_changed_after_quote_or_at_last_check(scene, when):
    def change():
        if scene.reads == (2 if when == "after_quote" else 3):
            scene.facts["targets"][0]["owner_country_id"] = 2

    scene.on_read = change
    result = run(scene)
    assert result["status"] == "ownership_changed"
    assert result["quote_count"] == scene.native_quotes == 1


def test_last_check_revocation_stops_preview(scene):
    def gate(intent, window):
        if scene.reads == 2:
            return rejection("scope_denied", "grant_revoked_before_preview")
        return None

    scene.callbacks["check_window"] = gate
    result = run(scene)
    assert result["status"] == "scope_denied"
    assert result["reason"] == "grant_revoked_before_preview"
    assert result["quote_count"] == scene.native_quotes == 1


def test_late_readonly_quote_is_audited_and_never_posted(scene):
    scene.on_quote = lambda: setattr(scene.clock, "now", 2.1)
    result = run(scene)
    assert result["status"] == "quote_refresh_exhausted"
    assert result["reason"] == "late_readonly_quote"
    assert result["quote_count"] == scene.native_quotes == 1
    assert (
        quote_result(result)["result"]["server_mapping"]["offer_id"]
        == scene.native.instance
    )


def test_independent_no_cost_witness_cannot_fill_missing_current_facts(scene):
    scene.callbacks["read_current"] = None
    result = run(scene)
    assert result["status"] == "quote_unavailable"
    q = result["evidence"]["quote"]
    assert q["targets"] == [] and q["cost_status"] == "unknown"
    assert "qualification_witness" not in q["evidence"]
    assert result["quote_count"] == scene.native_quotes == 1
