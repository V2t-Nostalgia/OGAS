"""Actor-state protocol regressions; no synthetic result is a live-game claim."""
from copy import deepcopy
import json
from types import SimpleNamespace
import threading
from unittest.mock import Mock, patch

import pytest

from iag.stellaris.execution.native_domain import NativeDomainProvider
from iag.stellaris.execution.native_runtime import NativeRuntimeClient, NativeRuntimeOutcome, NativeRuntimeResponse
from iag.stellaris.execution.tests import test_native_play as native_fixtures


@pytest.mark.parametrize('action', ['start_research', 'stop_research'])
@pytest.mark.parametrize('unknown', [{}, {'research_state': None}, {'research_state': False},
    {'research_state': 'unknown'}, {'research_state': [None]}, {'research_state': [{}]},
    {'research_state': [{'area': 1, 'special_project_id': 0xffffffff}]},
    {'research_state': [{'area': 1, 'special_project_id': True}]},
    {'research_state': [{'area': 1, 'technology': 'tech_target', 'special_project_id': 237}]}])
def test_unknown_research_is_not_an_empty_queue(action, unknown):
    candidate = SimpleNamespace(scope='research_state', target={'technology_id': 'tech_target'},
                                tool=SimpleNamespace(action_type=action))
    selected = {'research_state': [{'area': 1, 'technology': 'tech_target'}]}
    assert NativeDomainProvider.effect_matches(candidate, selected, unknown) is None
    assert NativeDomainProvider.effect_matches(candidate, unknown, selected) is None
    empty = {'research_state': []}
    before, after = (empty, selected) if action == 'start_research' else (selected, empty)
    assert NativeDomainProvider.effect_matches(candidate, before, after) is True


@pytest.fixture
def domain(tmp_path):
    controller = {"schema": "ogas.phase2.session.v1", "country_id": 0,
        "world_identity": 20, "instance_id": 30, "game_date": 42, "paused": True,
        "single_player": True, "authorized": True, "post_invocations": 0,
        "research_state": [{"area": 0, "technology": "controller_only"}], "submitted": False}
    actor = {**controller, "schema": "ogas.phase2.actor_state.v1", "country_id": 1,
        "controller_country_id": 0, "research_state": [{"area": 1, "technology": "actor_only"}],
        "multiplayer_guard": {"schema": "ogas.multiplayer_guard.v1", "process_id": 123,
            "process_start_ticks": "456", "installed": True, "write_allowed": True,
            "sticky_locked": False, "reason": "single_player"}}
    client = Mock()
    client.research_session.side_effect = lambda **kw: NativeRuntimeResponse(
        request_id=kw["request_id"], action="research_session", outcome=NativeRuntimeOutcome.CONFIRMED,
        build_id="test-build",
        country_id=kw["country_id"], target_echo=json.dumps(actor), detail="actor_read_only")
    store = SimpleNamespace(path=tmp_path / "ledger.sqlite", context=SimpleNamespace(
        world_identity=20, instance_id=30, country_id=0, process_id=123, process_start_ticks="456"))
    provider = NativeDomainProvider(client, store, state_reader=lambda: deepcopy(controller), token="a" * 64)
    return provider, controller, actor


def test_controller_state_is_not_rewritten_and_foreign_state_is_native(domain):
    provider, controller, actor = domain
    original = deepcopy(controller)
    assert provider._state(0) == original
    provider.client.research_session.assert_not_called()
    assert provider._state(1) == actor
    request = provider.client.research_session.call_args.kwargs
    assert request["operation"] == "actor_status" and request["country_id"] == 1
    assert controller == original and provider.store.context.country_id == 0
    candidate = SimpleNamespace(actor_country_id=1, context=provider.store.context,
        command_name="research_technology_command", scope='research_state',
        target={'technology_id': 'actor_only'})
    provider._require_live_fixture(actor, candidate)
    assert provider._effect_snapshot(candidate, actor)["research_state"] == actor["research_state"]


def test_unknown_research_rejected_before_research_submission(domain):
    provider, _, actor = domain
    candidate = SimpleNamespace(actor_country_id=1, context=provider.store.context,
        scope='research_state', target={'technology_id': 'actor_only'})
    actor['research_state'] = None
    with pytest.raises(ValueError, match='Complete Native research state required'):
        provider._require_live_fixture(actor, candidate)
    provider.client.research_session.assert_not_called()


def test_project_rows_are_retained_and_do_not_invent_research_effects(domain):
    provider, _, actor = domain
    project = {'area': 1, 'special_project_id': 237}
    technology = {'area': 1, 'technology': 'actor_only'}
    actor['research_state'] = [project, technology]
    observed = provider._state(1)
    assert observed['research_state'] == [project, technology]
    assert provider._research_rows(observed, 'actor_only') == [technology]
    candidate = SimpleNamespace(scope='research_state', target={'technology_id': 'actor_only'},
                                tool=SimpleNamespace(action_type='stop_research'))
    project_only = {**actor, 'research_state': [project]}
    assert provider.effect_matches(candidate, observed, project_only) is True
    changed_project = {**actor, 'research_state': [{'area': 1, 'special_project_id': 163}]}
    assert provider.effect_matches(candidate, project_only, changed_project) is False
    changed_mixed = {**actor, 'research_state': [changed_project['research_state'][0], technology]}
    assert provider._same_semantic_state(observed, changed_mixed) is False
    assert provider.effect_matches(candidate, observed, changed_mixed) is False


@pytest.mark.parametrize("field,value", [
    ("country_id", 0), ("controller_country_id", 9), ("world_identity", 21),
    ("instance_id", 31), ("game_date", 43), ("paused", False), ("post_invocations", 1),
    ("authorized", False), ("single_player", False), ("submitted", True),
    ("schema", "ogas.phase2.session.v1"),
])
def test_actor_reader_rejects_mixed_or_unauthorized_frames(domain, field, value):
    provider, _, actor = domain
    actor[field] = value
    with pytest.raises(ValueError, match="actor/controller frame"):
        provider._state(1)


@pytest.mark.parametrize("field,value", [
    ("sticky_locked", True), ("write_allowed", False), ("installed", False),
    ("process_id", 124), ("process_start_ticks", "457"),
])
def test_actor_reader_cannot_bypass_shared_process_guard(domain, field, value):
    provider, _, actor = domain
    actor["multiplayer_guard"][field] = value
    with pytest.raises(ValueError, match="actor/controller frame"):
        provider._state(1)


def test_semantic_page_passes_real_actor_state_to_existing_native_enumerator(domain, tmp_path):
    provider, controller, actor = domain
    catalog = SimpleNamespace(native_candidate_limit=lambda _: 16, semantic_validation_batch_limit=16)
    provider._candidate_service_page = Mock(side_effect=lambda _cmd, _actor, _rows, result: result)
    with patch("iag.stellaris.execution.native_domain.native_provider_page", return_value=()) as page:
        provider._semantic_candidate_page(catalog, "research_technology_command", 1, 0, 1, 1, tmp_path)
    assert page.call_args.args[2] == actor
    assert page.call_args.args[2]["country_id"] == 1
    assert controller["country_id"] == 0


def test_client_actor_status_uses_existing_wire_lane():
    client = NativeRuntimeClient("/unused.sock")
    client._request = Mock(return_value="response")
    assert client.research_session(request_id="actor-read", country_id=1, operation="actor_status",
        world_identity=20, instance_id=30, game_date=42, token="a" * 64) == "response"
    assert client._request.call_args.kwargs == {"request_id": "actor-read", "action": "research_session",
        "country_id": 1, "target_fields": ("actor_status", "20", "30", "42", "a" * 64)}


def control_frame(actor):
    actor["native_ai_control"] = {"schema": "ogas.native_ai_control.v1",
        "method": "country_ai_dispatch_guard", "registered": True, "active": True,
        "process_id": 123, "process_start_ticks": "456", "country_id": actor["country_id"],
        "world_identity": 20, "instance_id": 30, "world_generation": 1,
        "pending_native_commands": 0, "submitted": False}
    return actor["native_ai_control"]


@pytest.mark.parametrize("operation", ["actor_claim", "actor_release"])
def test_actor_control_uses_existing_authenticated_wire_lane(operation):
    client = NativeRuntimeClient("/unused.sock")
    client._request = Mock(return_value="response")
    client.research_session(request_id="actor-control", country_id=1, operation=operation,
        world_identity=20, instance_id=30, game_date=42, token="a" * 64)
    assert client._request.call_args.kwargs["target_fields"] == (operation,"20","30","42","a"*64)


@pytest.mark.parametrize("country", [0, 1])
def test_claim_reads_actual_control_even_for_controller(domain, country):
    provider, _, actor = domain
    actor["country_id"] = country
    control = control_frame(actor)
    assert provider.actor_control(country, operation="actor_claim") == control
    assert provider.client.research_session.call_args.kwargs["operation"] == "actor_claim"


@pytest.mark.parametrize("field,value", [
    ("schema", "unknown"), ("method", "global_ai_off"), ("process_id", 124),
    ("process_start_ticks", "457"), ("country_id", 0), ("world_identity", 21),
    ("instance_id", 31), ("world_generation", 0), ("world_generation", True),
    ("registered", False), ("active", False), ("pending_native_commands", 1),
    ("pending_native_commands", None), ("submitted", True),
])
def test_claim_rejects_wrong_identity_inactive_or_nonempty_queue(domain, field, value):
    provider, _, actor = domain
    control_frame(actor)[field] = value
    with pytest.raises(ValueError, match="Native AI control"):
        provider.actor_control(1, operation="actor_claim")


def test_release_must_confirm_native_passthrough(domain):
    provider, _, actor = domain
    control = control_frame(actor)
    with pytest.raises(ValueError, match="release"):
        provider.actor_control(1, operation="actor_release")
    control.update(registered=False, active=False, pending_native_commands=None)
    assert provider.actor_control(1, operation="actor_release") == control


def test_revoked_execution_authority_can_only_release_existing_native_control():
    from types import SimpleNamespace
    from iag.stellaris.execution.native_play import NativePlayService

    native = Mock()
    service = SimpleNamespace(_lock=threading.RLock(),
        authority=SimpleNamespace(execution_authorized=False, actor_country_id=1),
        provider=SimpleNamespace(_operator=Mock(), native_domain_provider=native),
        _frame=Mock(return_value={"paused": True}))
    with pytest.raises(ValueError, match="explicit execution authority"):
        NativePlayService.control_native_ai(service)
    native.actor_control.assert_not_called()
    NativePlayService.control_native_ai(service, release=True)
    native.actor_control.assert_called_once_with(1, operation="actor_release")
    native.actor_control.side_effect = ValueError("multiplayer_sticky_locked")
    with pytest.raises(ValueError, match="multiplayer_sticky_locked"):
        NativePlayService.control_native_ai(service, release=True)


def test_shared_provider_serializes_empire_services():
    fixture = native_fixtures.NativePlayTests()
    fixture.setUp()
    try:
        from iag.stellaris.execution.native_play import NativePlayService
        other = NativePlayService(fixture.provider,
            fixture.authority.model_copy(update={"actor_country_id": 1}), campaign_id="play")
        assert fixture.service._lock is other._lock is fixture.provider.invocation_lock
        entered, attempted = threading.Event(), threading.Event()
        errors = []
        second = object()

        def invoke():
            attempted.set()
            try:
                with fixture.provider.using_operator(second):
                    assert fixture.provider._operator is second
                    entered.set()
            except Exception as error:
                errors.append(error)

        with fixture.provider.using_operator(fixture.op):
            thread = threading.Thread(target=invoke)
            thread.start()
            assert attempted.wait(2)
            assert not entered.wait(0.05)
            assert fixture.provider._operator is fixture.op
        thread.join(2)
        assert not thread.is_alive() and entered.is_set() and not errors
        assert fixture.provider._operator is None
    finally:
        fixture.doCleanups()
