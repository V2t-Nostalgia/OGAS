"""Lifecycle regressions; protocol stubs are not new live game acceptance."""
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from copy import copy
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch
from uuid import uuid4

import pytest

from iag.harness.native import NativeHarnessAdapter
from iag.platform.native_ports import NativePorts
from iag.platform.service import PlatformService
from iag.platform.session_policy import SessionWriteDenied
from iag.platform.tests._guard_fixture import install_guard_provider
from iag.stellaris.execution.native_play import NativePlayService


def control(**updates):
    # Exact control payload from lifecycle09-452/ready.json, claimed[0].
    # SHA256 cd61e38bb5e9525f88339c12efed971c524da3622ef52a9c6cb4ec0af9a56fbc.
    return dict(schema='ogas.native_ai_control.v1', method='country_ai_dispatch_guard',
        registered=True, active=True, reason='actor_control_active', process_id=116809,
        process_start_ticks='78472664', world_identity=94052893838256,
        instance_id=124972094036448, world_generation=2, country_id=0,
        pending_native_commands=0, suppressed_updates=0, deferred_flushes=0,
        native_updates_passed=0, native_flushes_passed=0, submitted=False) | updates


def loaded_control():
    # Exact payload from lifecycle09-452/load-passed.json, fresh_states[0].
    # SHA256 a1c77e129cb2a50bbc94ea6a0eb040d4ca07b023c41c04c3cca9d402c14d4c9c.
    # Real Load kept PID/start/instance, changed world, generation 2 -> 3.
    # Old read rejected native_read_grant_mismatch; old actor query rejected
    # research_actor_state_identity_mismatch BEFORE the fresh bind/status.
    return control(world_identity=94053201606912, world_generation=3,
                   registered=False, active=False, reason='actor_control_not_claimed',
                   pending_native_commands=None)


@pytest.fixture
def actor(tmp_path):
    service = NativePlayService.__new__(NativePlayService)
    service._lock = threading.RLock()
    state = control()
    frame = dict(world_identity=state['world_identity'], instance_id=state['instance_id'],
                 country_id=0, game_date=62808168, paused=True, single_player=True, authorized=True)
    op = SimpleNamespace(status=Mock(side_effect=lambda: dict(frame)), pause=Mock(),
                         resume=Mock(), close=Mock())
    domain = SimpleNamespace(actor_control=Mock(return_value=state),
        _state=Mock(side_effect=lambda *_a, **_kw: dict(frame, native_ai_control=dict(state))))
    provider = SimpleNamespace(_operator=op, native_domain_provider=domain, native_suspended=False,
        output=tmp_path, context={}, sdk={}, operator_factory=Mock(return_value=op))

    @contextmanager
    def using_operator(operator):
        prior, provider._operator = provider._operator, operator
        try:
            yield provider
        finally:
            provider._operator = prior
    provider.using_operator = using_operator
    guard = dict(schema='ogas.multiplayer_guard.v1', installed=True, sticky_locked=False,
                 write_allowed=True, process_id=state['process_id'],
                 process_start_ticks=state['process_start_ticks'], reason='single_player_confirmed')
    service.provider = provider
    service.client = SimpleNamespace(inspect_multiplayer_guard=Mock(return_value=guard))
    service.store = SimpleNamespace(context=SimpleNamespace(**state))
    service.authority = SimpleNamespace(actor_country_id=0, execution_authorized=True, application_id='etc')
    service.campaign_id = 'galaxy'
    return SimpleNamespace(service=service, client=service.client, op=op, frame=frame,
                           domain=domain, state=state, guard=guard)


def test_release_pauses_only_the_owned_window(actor):
    actor.service.provider._operator = None
    actor.frame['paused'] = False
    actor.op.pause.side_effect = lambda: actor.frame.update(paused=True) or True
    assert actor.service.control_native_ai(release=True) == actor.state
    actor.domain.actor_control.assert_called_once_with(0, operation='actor_release')
    actor.op.pause.assert_called_once()
    actor.op.resume.assert_called_once()
    actor.op.close.assert_called_once()


def test_user_paused_release_does_not_resume(actor):
    actor.service.provider._operator = None
    actor.service.control_native_ai(release=True)
    actor.domain.actor_control.assert_called_once_with(0, operation='actor_release')
    actor.op.pause.assert_not_called()
    actor.op.resume.assert_not_called()
    actor.op.close.assert_called_once()


def test_pause_failure_never_claims_or_resumes(actor):
    actor.frame['paused'] = False
    actor.op.pause.return_value = False
    with pytest.raises(ValueError, match='Unable to freeze'):
        actor.service.control_native_ai(release=True)
    actor.domain.actor_control.assert_not_called()
    actor.op.resume.assert_not_called()


def test_actor_status_can_observe_unclaimed_generation_without_writes(actor):
    actor.state.update(registered=False, active=False, pending_native_commands=None)
    assert actor.service.observe_native_ai() == actor.state
    actor.domain._state.assert_called_once_with(0, force_actor=True)
    actor.domain.actor_control.assert_not_called()
    actor.op.pause.assert_not_called()


@pytest.mark.parametrize('field,value', [('world_generation', True), ('world_generation', 0),
    ('process_id', 3), ('process_start_ticks', 'other'), ('country_id', 1),
    ('instance_id', 4), ('submitted', True)])
def test_unconfirmed_observation_rejected(actor, field, value):
    actor.state[field] = value
    with pytest.raises(ValueError, match='identity is unconfirmed'):
        actor.service.observe_native_ai()


def test_real_load_generation_retires_old_binding_without_old_grant_write(actor):
    # Emulate only the still-live process check; controls above are captured live.
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        assert actor.service.retire_native_ai(control(), replacements=[loaded_control()]) is None
    actor.domain.actor_control.assert_not_called()
    actor.client.inspect_multiplayer_guard.assert_not_called()
    evidence = json.loads(next(actor.service.provider.output.glob('actor-retired-*.json')).read_text())
    assert evidence['retirement']['reason'] == 'world_generation_changed'
    assert evidence['retirement']['observation'] == loaded_control()
    assert evidence['native_write_performed'] is False


@pytest.mark.parametrize('changes', [{'world_generation': 2}, {'world_generation': 1},
    {'process_id': 7}, {'process_start_ticks': 'other'}, {'instance_id': 8}])
def test_unrelated_or_nonadvancing_generation_does_not_retire(actor, changes):
    actor.domain.actor_control.side_effect = ValueError('old binding still requires release')
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'), pytest.raises(
            ValueError, match='still requires release'):
        actor.service.retire_native_ai(control(), replacements=[loaded_control() | changes])
    actor.domain.actor_control.assert_called_once_with(0, operation='actor_release')
    assert not list(actor.service.provider.output.glob('actor-retired-*.json'))


def test_mp_sticky_retirement_does_not_send_release_pause_or_resume(actor):
    actor.guard.update(sticky_locked=True, write_allowed=False, reason='multiplayer_join_attempt')
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        assert actor.service.retire_native_ai(control()) is None
    actor.domain.actor_control.assert_not_called()
    actor.op.status.assert_not_called()
    actor.op.pause.assert_not_called()
    actor.op.resume.assert_not_called()


def test_unknown_guard_failure_is_not_an_expired_claim(actor):
    actor.client.inspect_multiplayer_guard.side_effect = TimeoutError('guard timeout')
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'), pytest.raises(TimeoutError):
        actor.service.retire_native_ai(control())
    actor.domain.actor_control.assert_not_called()


@pytest.mark.parametrize('gone', [True, False])
def test_linux_process_exit_or_pid_reuse_proves_retirement(actor, gone):
    fields = ['0'] * 20
    fields[19] = 'new-start'
    with patch('iag.stellaris.execution.native_play.sys.platform', 'linux'), \
            patch('iag.stellaris.execution.native_play.Path') as path:
        read = path.return_value.__truediv__.return_value.__truediv__.return_value.read_text
        read.side_effect = FileNotFoundError() if gone else None
        read.return_value = '116809 (name with spaces) ' + ' '.join(fields)
        assert actor.service.retire_native_ai(control()) is None
    actor.domain.actor_control.assert_not_called()
    actor.client.inspect_multiplayer_guard.assert_not_called()


def test_unavailable_procfs_is_not_process_exit(actor):
    with patch('iag.stellaris.execution.native_play.sys.platform', 'linux'), \
            patch('pathlib.Path.stat', side_effect=PermissionError('proc unavailable')), \
            pytest.raises(PermissionError):
        actor.service.retire_native_ai(control())
    actor.domain.actor_control.assert_not_called()


def ports_for(old, fresh, *, same_key=False):
    mapping = {('galaxy', '0', 'etc'): old}
    if not same_key and fresh is not None:
        mapping[('next-galaxy', '0', 'etc')] = fresh
    adapter = NativeHarnessAdapter(mapping, application_id='etc', domain='economy')
    ports = NativePorts([adapter])
    ports.controlled[('galaxy', '0')] = old
    ports.control_states[('galaxy', '0')] = control()
    if same_key:
        mapping[('galaxy', '0', 'etc')] = fresh
    return ports


@pytest.mark.parametrize('same_key', [False, True])
def test_rebind_uses_fresh_generation_before_reclaiming(actor, same_key):
    fresh = SimpleNamespace(campaign_id='galaxy' if same_key else 'next-galaxy',
        authority=actor.service.authority, observe_native_ai=Mock(return_value=loaded_control()),
        control_native_ai=Mock(return_value=loaded_control() | {'registered': True, 'active': True}))
    ports = ports_for(actor.service, fresh, same_key=same_key)
    session = fresh.campaign_id
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        result = ports.synchronize_control(session, [0])
    assert result['0']['world_generation'] == 3
    assert ports.controlled == {(session, '0'): fresh}
    actor.domain.actor_control.assert_not_called()
    fresh.control_native_ai.assert_called_once_with()


def test_rebind_read_failure_retains_old_cohort_and_never_claims_new(actor):
    fresh = SimpleNamespace(campaign_id='next-galaxy', authority=actor.service.authority,
        observe_native_ai=Mock(side_effect=TimeoutError('actor read timeout')), control_native_ai=Mock())
    ports = ports_for(actor.service, fresh)
    with pytest.raises(TimeoutError):
        ports.synchronize_control('next-galaxy', [0])
    assert ports.controlled == {('galaxy', '0'): actor.service}
    fresh.control_native_ai.assert_not_called()


def test_platform_close_releases_before_discarding_native_connections(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.native_ports = ports_for(actor.service, None)
    events = []
    actor.domain.actor_control.side_effect = lambda *_a, **_kw: events.append('release') or control(registered=False, active=False)
    platform.native_composition = SimpleNamespace(close=lambda: events.append('discard'))
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        platform.close()
    assert events == ['release', 'discard']
    assert not platform.native_ports.controlled


def test_close_failure_retains_claim_and_connection_for_explicit_recovery(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.native_ports = ports_for(actor.service, None)
    platform.native_composition = SimpleNamespace(close=Mock())
    actor.domain.actor_control.side_effect = ValueError('release not confirmed')
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        with pytest.raises(ValueError, match='release not confirmed'):
            platform.close()
        assert platform.native_ports.controlled
        platform.native_composition.close.assert_not_called()
        actor.domain.actor_control.side_effect = None
        actor.domain.actor_control.return_value = control(registered=False, active=False)
        platform.close()


@pytest.mark.parametrize('change', ['disable', 'revoke', 'empty_actions', 'selection'])
def test_configuration_removal_releases_without_a_future_tick(tmp_path, actor, change):
    platform = PlatformService(tmp_path / 'platform')
    platform.save_settings({'session_id': 'galaxy'})
    platform.register_empire({'country_id': 0})
    platform.save_empire_config(0, {'execution_authorized': True, 'allowed_actions': ['move_fleet']})
    platform.native_ports = ports_for(actor.service, None)
    actor.domain.actor_control.return_value = control(registered=False, active=False)
    try:
        with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
            if change == 'disable':
                platform.register_empire({'country_id': 0, 'enabled': False})
            elif change == 'selection':
                platform.observations.snapshot = object()
                with patch.object(platform.observations, 'countries', return_value=[{
                    'country_id': 0, 'normal': True, 'human_player': False, 'ai_selectable': True}]):
                    platform.select_empires({'ai_country_ids': [], 'manage_player': False})
                platform.observations.snapshot = None
            else:
                platform.save_empire_config(0, {'execution_authorized': False} if change == 'revoke'
                                           else {'allowed_actions': []})
        assert not platform.native_ports.controlled
        actor.domain.actor_control.assert_called_once_with(0, operation='actor_release')
    finally:
        platform.close()


def test_revoke_failure_persists_denial_and_exposes_pending_release(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform', developer_mode=True)
    platform.save_settings({'session_id': 'galaxy'})
    platform.register_empire({'country_id': 0})
    platform.save_empire_config(0, {'execution_authorized': True, 'allowed_actions': ['move_fleet']})
    platform.native_ports = ports_for(actor.service, None)
    actor.domain.actor_control.side_effect = ValueError('actor_control_dispatch_not_idle')
    with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
        try:
            with pytest.raises(RuntimeError, match='Configuration saved; Native AI release pending'):
                platform.save_empire_config(0, {'execution_authorized': False})
            assert platform.execution_config(0)['execution_authorized'] is False
            assert platform.native_ports.controlled
            issues = platform.inspect_developer_empires(0)['empires'][0]['issues']
            assert 'actor_control_dispatch_not_idle' in issues['native_ai_release/0']
            actor.domain.actor_control.side_effect = None
            actor.domain.actor_control.return_value = control(registered=False, active=False)
            with patch.object(platform, '_require_current_autonomy'):
                platform._prepare_native_control()
            assert not platform.native_ports.controlled
            assert 'native_ai_release/0' not in platform.errors
        finally:
            platform.close()


def test_public_session_switch_retires_actual_old_generation(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.save_settings({'session_id': 'galaxy'})
    fresh = SimpleNamespace(campaign_id='next-galaxy', authority=actor.service.authority,
        observe_native_ai=Mock(return_value=loaded_control()), control_native_ai=Mock())
    platform.native_ports = ports_for(actor.service, fresh)
    try:
        with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
            platform.save_settings({'session_id': 'next-galaxy'})
        assert platform.session_id == 'next-galaxy'
        assert not platform.native_ports.controlled
        fresh.control_native_ai.assert_not_called()
        actor.domain.actor_control.assert_not_called()
    finally:
        platform.close()


def test_disable_under_sticky_lock_only_reads_guard(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.save_settings({'session_id': 'galaxy'})
    platform.register_empire({'country_id': 0})
    platform.native_ports = ports_for(actor.service, None)
    actor.guard.update(sticky_locked=True, write_allowed=False, reason='multiplayer_join_attempt')
    try:
        with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
            platform.register_empire({'country_id': 0, 'enabled': False})
        assert not platform.native_ports.controlled
        assert ('galaxy', '0') not in platform.native_ports.control_states
        actor.domain.actor_control.assert_not_called()
        actor.op.pause.assert_not_called()
        actor.op.resume.assert_not_called()
    finally:
        platform.close()


def test_revoke_releases_before_waiting_for_busy_model_context(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.save_settings({'session_id': 'galaxy'})
    platform.register_empire({'country_id': 0})
    platform.save_empire_config(0, {'execution_authorized': True, 'allowed_actions': ['move_fleet']})
    harness = platform.harness(0)
    platform.native_ports = ports_for(actor.service, None)
    released, configuring = threading.Event(), threading.Event()
    original = harness.configure_empire

    def configure(*args, **kwargs):
        configuring.set()
        return original(*args, **kwargs)

    actor.domain.actor_control.side_effect = lambda *_a, **_kw: released.set() or control(registered=False, active=False)
    try:
        with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'), \
                patch.object(harness, 'configure_empire', side_effect=configure), \
                ThreadPoolExecutor(max_workers=1) as pool:
            # The real model planning path holds this same empire lock.
            with harness._empire_lock('galaxy', '0'):
                future = pool.submit(platform.save_empire_config, 0, {'execution_authorized': False})
                assert configuring.wait(5)
                assert platform.execution_config(0)['execution_authorized'] is False
                assert released.is_set(), 'Native AI must not wait for a model response to be released'
                assert not future.done()
            future.result(timeout=5)
        assert not platform.native_ports.controlled
    finally:
        platform.close()


def test_two_claims_retire_readonly_and_rebind_cannot_clear_process_lock(tmp_path, actor):
    platform = PlatformService(tmp_path / 'platform')
    platform.save_settings({'session_id': 'galaxy'})
    for country in (0, 1):
        platform.register_empire({'country_id': country})
        platform.save_empire_config(country, {'execution_authorized': True, 'allowed_actions': ['move_fleet']})
    second = copy(actor.service)
    second.authority = SimpleNamespace(actor_country_id=1, execution_authorized=True, application_id='etc')
    adapter = NativeHarnessAdapter({('galaxy', '0', 'etc'): actor.service,
        ('galaxy', '1', 'etc'): second}, application_id='etc', domain='economy')
    platform.native_ports = NativePorts([adapter])
    # Each regression owns a new identity; the global revocation is never cleared.
    ticks = str(uuid4().int)
    actor.guard['process_start_ticks'] = ticks
    value = install_guard_provider(platform)
    value['multiplayer_guard'] = actor.guard
    for country, service in ((0, actor.service), (1, second)):
        key = ('galaxy', str(country))
        platform.native_ports.controlled[key] = service
        platform.native_ports.control_states[key] = control(country_id=country, process_start_ticks=ticks)
    try:
        assert platform._current_autonomy_allowed()
        actor.guard.update(sticky_locked=True, write_allowed=False, reason='multiplayer_join_attempt')
        with pytest.raises(SessionWriteDenied, match='multiplayer'):
            platform._prepare_native_control()
        with patch('iag.stellaris.execution.native_play.sys.platform', 'win32'):
            for country in (0, 1):
                platform.save_empire_config(country, {'execution_authorized': False})
        assert not platform.native_ports.controlled
        assert not platform.native_ports.control_states
        actor.domain.actor_control.assert_not_called()
        actor.op.pause.assert_not_called()
        actor.op.resume.assert_not_called()
        assert actor.client.inspect_multiplayer_guard.call_count == 2
        # Neither a new session label, country grant, nor a reset-looking guard
        # may remove the sticky revocation for this exact PID/start.
        platform.save_settings({'session_id': 'next-galaxy'})
        platform.register_empire({'country_id': 2})
        platform.save_empire_config(2, {'execution_authorized': True, 'allowed_actions': ['move_fleet']})
        actor.guard.update(sticky_locked=False, write_allowed=True)
        with pytest.raises(SessionWriteDenied, match='multiplayer'):
            platform._prepare_native_control()
        assert platform.gate.process_revocation() == 'multiplayer_join_attempt'
        actor.domain.actor_control.assert_not_called()
    finally:
        platform.close()
