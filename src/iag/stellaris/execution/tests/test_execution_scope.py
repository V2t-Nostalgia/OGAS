from __future__ import annotations

import hashlib
import json
from dataclasses import replace

import pytest

from iag.stellaris.execution.action_registry import ActionRisk, BackendId, ResearchTarget
from iag.stellaris.execution.broker import (
    BackendExecutionResult, CandidateIdentity, ExecutionAuthority, ExecutionBroker,
    PreparedAction, SourceSnapshot,
)
from iag.stellaris.execution.execution_scope import (
    ExecutionScope, MANAGED_ACTIONS, campaign_actor_matches, qualify_managed_capabilities,
)
from iag.stellaris.execution.native_capabilities import NativeCapabilityContext
from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_460


def scope(country=16777218, generation=2, claim=1):
    return ExecutionScope(kind="managed_empire", campaign_id="campaign",
        identity=NativeCapabilityContext(build_id=WINDOWS_460, sdk_fingerprint="a"*64,
            process_id=123, process_start_ticks="456", world_identity=111,
            instance_id=222, country_id=country),
        world_generation=generation, claim_sequence=claim)


def action(country=16777218, request_id="same"):
    target = ResearchTarget(area="physics", technology_id="tech_shields_2")
    return PreparedAction(request_id=request_id, action_intent_id="intent",
        application_id="economy_governance", action_type="start_research", target=target,
        candidate=CandidateIdentity.for_target("candidate", target),
        source_snapshot=SourceSnapshot(campaign_id="campaign", revision=1, game_date="2200.01.01",
            source_kind="native_state", native_state_sha256="b"*64, world_identity=111, runtime_instance_id=222),
        authority=ExecutionAuthority(application_id="economy_governance",
            execution_authorized=True, granted_action_types=("start_research",),
            allowed_risk_classes=(ActionRisk.STATE_CHANGE,), actor_country_id=country))


class Backend:
    backend_id = BackendId.SESSION_PROXY

    def __init__(self):
        self.actors = []

    def capabilities(self):
        return ("stellaris.execution.v1",)

    def supports(self, spec):
        return spec.action_type == "start_research"

    def execute(self, prepared):
        self.actors.append(prepared.authority.actor_country_id)
        return BackendExecutionResult(backend_id=self.backend_id,
            status="provisional_pending_save", evidence={"post": True})


def broker(binding, backend):
    result = ExecutionBroker(backends=(backend,),
        application_action_types={"economy_governance": frozenset({"start_research"})},
        snapshot_validator=lambda _: None, candidate_validator=lambda _: None)
    result.execution_scope = binding
    return result


def capabilities():
    return {"schema": "ogas.managed_empire_control.v1", "build_id": WINDOWS_460,
        "sdk_fingerprint": "a"*64, "available": True, "hooks_installed": True,
        "shape_verified": True, "reload_restore": True, "test_instance_only": True,
        "event_auto_answer_covered": False, "supported_actions": sorted(MANAGED_ACTIONS),
        "world_generation": 2}


def test_same_request_id_is_independent_between_managed_empires():
    first, second = Backend(), Backend()
    a, b = broker(scope(), first), broker(scope(16777222), second)
    # Unique namespace prevents this test sharing the global cache with another test.
    request_id = "scope-two-empires"
    assert a.execute(action(request_id=request_id)).status == "provisional_pending_save"
    assert b.execute(action(16777222, request_id)).status == "provisional_pending_save"
    assert first.actors == [16777218]
    assert second.actors == [16777222]
    a.execute(action(request_id=request_id))
    assert first.actors == [16777218]


def test_scope_for_one_country_cannot_authorize_another():
    backend = Backend()
    with pytest.raises(ValueError, match="scope and action"):
        broker(scope(), backend).execute(action(16777222))
    assert backend.actors == []


@pytest.mark.parametrize("change", [
    {"world_generation": 3}, {"claim_sequence": 2},
    {"identity": scope().identity.model_copy(update={"country_id": 16777222})},
    {"identity": scope().identity.model_copy(update={"process_start_ticks": "457"})},
])
def test_scope_incarnation_changes_fingerprint(change):
    original = scope()
    assert original.key != original.model_copy(update=change).key


def test_legacy_local_fingerprint_remains_the_original_algorithm():
    prepared = action(0)
    local = scope(0).model_copy(update={"kind": "local_player", "claim_sequence": 0})
    legacy = hashlib.sha256(json.dumps(prepared.model_dump(mode="json", exclude_none=False),
        ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert broker(None, Backend())._execution_fingerprint(prepared) == legacy
    assert broker(local, Backend())._execution_fingerprint(prepared) == legacy
    assert "execution_scope" not in prepared.model_dump()


@pytest.mark.parametrize("missing", [
    "schema", "available", "hooks_installed", "shape_verified", "reload_restore",
    "test_instance_only", "event_auto_answer_covered", "sdk_fingerprint", "world_generation",
])
def test_incomplete_handshake_refuses_managed_control(missing):
    value = capabilities()
    value.pop(missing)
    with pytest.raises(ValueError, match="handshake"):
        qualify_managed_capabilities(value, build_id=WINDOWS_460, sdk_fingerprint="a"*64)


def test_uncovered_engine_event_answers_are_explicit_and_do_not_block_claims():
    assert qualify_managed_capabilities(capabilities(), build_id=WINDOWS_460,
        sdk_fingerprint="a"*64)["event_auto_answer_covered"] is False


def test_d050_ordinary_managed_capability_preserves_the_full_handshake():
    value = capabilities() | {"test_instance_only": False}
    assert qualify_managed_capabilities(
        value, build_id=WINDOWS_460, sdk_fingerprint="a"*64) is value
    for key in ("available", "hooks_installed", "shape_verified", "reload_restore"):
        with pytest.raises(ValueError, match="handshake"):
            qualify_managed_capabilities(
                value | {key: False}, build_id=WINDOWS_460, sdk_fingerprint="a"*64)
    for invalid in (None, 0, 1, "false"):
        with pytest.raises(ValueError, match="handshake"):
            qualify_managed_capabilities(
                value | {"test_instance_only": invalid},
                build_id=WINDOWS_460, sdk_fingerprint="a"*64)


def test_external_provenance_uses_the_existing_country_and_campaign_scope():
    from iag.stellaris.execution.execution_scope import ExecutionSource
    external = scope().model_copy(update={"source": ExecutionSource(
        kind="external_token", principal_id="trusted-token-record", department="economy")})
    assert external.identity == scope().identity and external.campaign_id == "campaign"
    assert external.key != scope().key
    with pytest.raises(ValueError, match="authenticated principal"):
        ExecutionSource(kind="external_token")


def test_scope_migration_is_declared_per_action():
    assert MANAGED_ACTIONS == {"start_research", "build_building", "move_fleet",
        "market_buy_resource", "market_sell_resource", "select_event_option",
        "respond_to_diplomatic_action", "vote_on_diplomatic_action", "cast_galactic_vote",
        "build_district", "build_zone", "demolish_building", "enable_edict", "disable_edict",
        "set_empire_policy", "activate_tradition"}
    assert all(row.actor_dependencies for row in PRODUCT_ACTIONS.values())
    assert all(not row.default_enabled for row in PRODUCT_ACTIONS.values())


@pytest.mark.parametrize("generation", [None, 7])
def test_native_client_preserves_world_generation_without_changing_legacy_shape(generation):
    from types import SimpleNamespace
    from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeOutcome
    payload = {"schema": "ogas.windows_session_identity.v1", "world_identity": 111,
        "game_date": 123, "country_id": 0, "process_id": 456, "paused": True}
    if generation is not None:
        payload["world_generation"] = generation
    client = object.__new__(NativeRuntimeClient)
    client._request = lambda **_: SimpleNamespace(outcome=NativeRuntimeOutcome.CONFIRMED,
        target_echo=json.dumps(payload))
    result = client.session_identity(request_id="scope-generation")
    assert result.get("world_generation") == generation
    assert ("world_generation" in result) is (generation is not None)


@pytest.mark.parametrize("paused", [False, True])
def test_managed_observation_accepts_a_paused_claim_but_submission_does_not(paused):
    from types import SimpleNamespace
    from iag.stellaris.execution.native_play import NativePlayService
    row = {"country_id": 16777218, "generation": 2, "claim_sequence": 1,
           "state": "decision_paused" if paused else "active"}
    cap = {**capabilities(), "control": {"process_id": 123, "world_ptr": 111, "claimed": [row]}}
    service = SimpleNamespace(provider=SimpleNamespace(context={"build_id": WINDOWS_460, "sdk_fingerprint": "a"*64}),
        client=SimpleNamespace(describe_managed_empire_control=lambda: cap),
        authority=SimpleNamespace(actor_country_id=16777218), execution_scope=scope())
    assert NativePlayService._managed_control(service, require_active=False)["active"] is (not paused)
    if paused:
        with pytest.raises(ValueError, match="paused"):
            NativePlayService._managed_control(service)


def test_managed_pause_ack_must_preserve_claim_identity():
    from types import SimpleNamespace
    from iag.stellaris.execution.native_play import NativePlayService
    row = {"country_id": 16777218, "generation": 2, "claim_sequence": 1, "state": "active"}
    cap = {**capabilities(), "control": {"process_id": 123, "world_ptr": 111, "world_generation": 2, "claimed": [row]}}
    ack = {**cap["control"], "claimed": [{**row, "state": "decision_paused", "claim_sequence": 2}]}
    service = SimpleNamespace(provider=SimpleNamespace(context={"build_id": WINDOWS_460, "sdk_fingerprint": "a"*64}),
        client=SimpleNamespace(describe_managed_empire_control=lambda: cap, managed_empire_control=lambda **_: ack),
        authority=SimpleNamespace(actor_country_id=16777218), execution_scope=scope())
    with pytest.raises(ValueError, match="acknowledgement"):
        NativePlayService._managed_control(service, pause=True)


def test_actor_view_uses_the_managed_country_and_keeps_controller_identity():
    context = {"country_id": 16777218, "controller_country_id": 0,
        "execution_scope": {"kind": "managed_empire"}}
    assert campaign_actor_matches(context, 16777218, {"player_country_id": 0})
    assert not campaign_actor_matches(context, 16777222, {"player_country_id": 0})
    assert not campaign_actor_matches(context, 16777218, {"player_country_id": 1})
    assert campaign_actor_matches({}, 0, {"player_country_id": 0})
