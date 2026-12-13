from iag.platform.session_policy import LiveSessionGate, SessionEpoch, SessionEvidenceProducer

def status(pid=918273, ticks="1234", locked=False):
    return {"single_player": not locked, "authorized": not locked, "authorized_country_ids": [0, 1],
            "multiplayer_guard": {"schema": "ogas.multiplayer_guard.v1", "process_id": pid,
                "process_start_ticks": ticks, "installed": True, "sticky_locked": locked,
                "write_allowed": not locked, "reason": "multiplayer_join_attempt" if locked else "single_player"}}

def test_process_lock_survives_epoch_bridge_reconnect_and_other_gate():
    gate=LiveSessionGate(epoch=SessionEpoch("campaign"))
    values=status()
    producer=SessionEvidenceProducer(gate,native_status_provider=lambda: values)
    assert producer.poll({}).write_allowed
    values=status(locked=True)
    assert producer.poll({}).sticky_locked
    gate.invalidate("bridge_reconnected")
    values=status()
    assert not producer.poll({}).write_allowed
    second=LiveSessionGate(epoch=SessionEpoch("other_empire"))
    assert SessionEvidenceProducer(second,native_status_provider=lambda: values).poll({}).sticky_locked
    values=status(ticks="1235")
    assert producer.poll({}).write_allowed

def test_missing_guard_and_identity_fail_closed():
    gate=LiveSessionGate(epoch=SessionEpoch("campaign"))
    values={"single_player": True, "authorized": True, "authorized_country_ids": [0]}
    producer=SessionEvidenceProducer(gate,native_status_provider=lambda: values)
    assert not producer.poll({}).write_allowed
    values=status(pid=918274)
    del values["multiplayer_guard"]["process_start_ticks"]
    assert not producer.poll({}).write_allowed

def test_single_player_network_activity_is_not_multiplayer_evidence():
    gate=LiveSessionGate(epoch=SessionEpoch("campaign"))
    values=status(pid=918275)
    values.update(steam_initialized=True, session_connected=True, udp_packets=500)
    assert SessionEvidenceProducer(gate,native_status_provider=lambda: values).poll({}).write_allowed


def test_guard_refresh_after_long_model_call_does_not_expand_authority():
    from types import SimpleNamespace
    from unittest.mock import Mock
    from iag.platform.service import PlatformService
    gate = LiveSessionGate(epoch=SessionEpoch("campaign"))
    value = status(pid=918276)
    gate.observe_native_guard(value["multiplayer_guard"])
    gate._guard_observed_at = 0
    service = SimpleNamespace(gate=gate, read_only_planning=False,
                              executor=SimpleNamespace(native_status=Mock(return_value=value)))
    assert PlatformService._current_autonomy_allowed(service)
    assert not gate.status().write_allowed  # Guard health does not grant country rights.
    service.executor.native_status.assert_called_once()
    gate.observe_native_guard(status(pid=918276, locked=True)["multiplayer_guard"])
    assert not PlatformService._current_autonomy_allowed(service)
    service.executor.native_status.assert_called_once()  # Never refresh a sticky lock away.
