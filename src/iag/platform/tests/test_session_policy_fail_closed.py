"""Process guard evidence must never inherit authority from another identity."""

import pytest

from iag.platform.session_policy import (
    LiveSessionGate, SessionEpoch, SessionEvidence, SessionEvidenceKind,
    SessionMode, SessionWriteDenied, SessionEvidenceProducer,
)


def guard(pid=927001, ticks="100", **changes):
    return {"schema": "ogas.multiplayer_guard.v1", "process_id": pid,
            "process_start_ticks": ticks, "installed": True,
            "sticky_locked": False, "write_allowed": True,
            "reason": "single_player_confirmed", **changes}


def authorize(gate, countries=(0,)):
    gate.observe(SessionEvidence(gate.epoch, SessionMode.SINGLE_PLAYER,
        SessionEvidenceKind.NATIVE_SESSION_STATE, "test_provider", "authorized", countries))


def test_single_player_evidence_without_guard_cannot_authorize_writes():
    gate = LiveSessionGate(epoch=SessionEpoch("missing"))
    authorize(gate)
    assert not gate.status().write_allowed
    with pytest.raises(SessionWriteDenied):
        gate.check("game_write", actor_country_id=0)


def test_new_process_requires_new_country_authority():
    gate = LiveSessionGate(epoch=SessionEpoch("identity"))
    gate.observe_native_guard(guard())
    authorize(gate)
    old_epoch = gate.epoch
    assert gate.status().write_allowed
    gate.observe_native_guard(guard(ticks="101"))
    assert gate.autonomy_allowed()
    assert not gate.status().write_allowed
    assert gate.status().authorized_country_ids == ()
    with pytest.raises(SessionWriteDenied):
        gate.observe(SessionEvidence(old_epoch, SessionMode.SINGLE_PLAYER,
            SessionEvidenceKind.NATIVE_SESSION_STATE, "late_response", "old", (0,)))
    authorize(gate, (1,))
    assert gate.status().write_allowed
    with pytest.raises(SessionWriteDenied):
        gate.check("game_write", actor_country_id=0)


@pytest.mark.parametrize("ticks", ["0", "0100", "\u0661\u0660\u0660", "", 100])
def test_noncanonical_process_identity_fails_closed(ticks):
    gate = LiveSessionGate(epoch=SessionEpoch("canonical"))
    with pytest.raises(SessionWriteDenied):
        gate.observe_native_guard(guard(ticks=ticks))
    assert not gate.autonomy_allowed()


@pytest.mark.parametrize("changes", [
    {"schema": "unknown"}, {"installed": 1}, {"sticky_locked": 0},
    {"reason": ""}, {"installed": False}, {"write_allowed": "true"},
])
def test_invalid_guard_cannot_restore_old_country_rights(changes):
    gate = LiveSessionGate(epoch=SessionEpoch("malformed"))
    gate.observe_native_guard(guard(pid=927002))
    authorize(gate)
    with pytest.raises(SessionWriteDenied):
        gate.observe_native_guard(guard(pid=927002, **changes))
    assert not gate.status().write_allowed
    gate.observe_native_guard(guard(pid=927002))
    assert not gate.status().write_allowed


def test_empty_reason_cannot_erase_cross_empire_sticky_lock():
    first = LiveSessionGate(epoch=SessionEpoch("empire_a"))
    second = LiveSessionGate(epoch=SessionEpoch("empire_b"))
    for gate in (first, second):
        gate.observe_native_guard(guard(pid=927003))
        authorize(gate)
    with pytest.raises(SessionWriteDenied):
        first.observe_native_guard(guard(pid=927003, sticky_locked=True,
                                        write_allowed=False, reason=""))
    assert second.status().sticky_locked
    assert not second.autonomy_allowed()
    second.invalidate("reconnected")
    second.observe_native_guard(guard(pid=927003))
    authorize(second)
    assert not second.status().write_allowed


def test_unconfirmed_guard_discards_previous_authority():
    gate = LiveSessionGate(epoch=SessionEpoch("lost_confirmation"))
    gate.observe_native_guard(guard(pid=927004))
    authorize(gate)
    gate.observe_native_guard(guard(pid=927004, write_allowed=False,
                                   reason="single_player_confirmation_required"))
    assert not gate.status().write_allowed
    gate.observe_native_guard(guard(pid=927004))
    assert not gate.status().write_allowed


def test_bad_country_payload_does_not_hide_global_revocation():
    first = LiveSessionGate(epoch=SessionEpoch("bad_payload"))
    second = LiveSessionGate(epoch=SessionEpoch("other_empire"))
    second.observe_native_guard(guard(pid=927005))
    authorize(second)
    provider = lambda: {"multiplayer_guard": guard(pid=927005, sticky_locked=True,
        write_allowed=False), "authorized_country_ids": None}
    assert SessionEvidenceProducer(first, native_status_provider=provider).poll({}).sticky_locked
    assert second.status().sticky_locked
    assert not second.autonomy_allowed()


@pytest.mark.parametrize(("key", "value", "pid"), [
    ("session_server_type", "network_host", 928101),
    ("session_server_type", "network_client", 928102),
    ("session_machine_count", 1, 928103),
    ("live_player_count", 2, 928104),
    ("live_country_human_count", 2, 928105),
])
def test_native_multiplayer_seat_signal_revokes_even_if_sticky_flag_is_false(key, value, pid):
    gate = LiveSessionGate(epoch=SessionEpoch("raw_seat_revocation"))
    gate.observe_native_guard(guard(pid=pid))
    authorize(gate)
    assert gate.status().write_allowed
    with pytest.raises(SessionWriteDenied):
        gate.observe_native_guard(guard(pid=pid, **{key: value}))
    assert gate.status().sticky_locked
    gate.observe_native_guard(guard(pid=pid))
    authorize(gate)
    assert gate.status().sticky_locked and not gate.status().write_allowed


@pytest.mark.parametrize("changes", [
    {"session_machine_count": False}, {"session_server_type": "bad"},
    {"live_player_count": -1}, {"live_country_human_count": "1"},
    {"live_player_country_id": 0xffffffff}, {"live_verified": 0},
    {"live_player_count": 1}, {"live_country_human_count": None},
])
def test_invalid_or_partial_new_guard_fields_cannot_authorize(changes):
    gate = LiveSessionGate(epoch=SessionEpoch("bad_live_seats"))
    gate.observe_native_guard(guard(pid=928106))
    authorize(gate)
    with pytest.raises(SessionWriteDenied):
        gate.observe_native_guard(guard(pid=928106, **changes))
    assert not gate.status().write_allowed


@pytest.mark.parametrize("pid,room,why", [
    (940701, "controlled", "verified"), (940702, "unknown", "no_challenge"),
    (940703, "uncontrolled", "too_short"),
])
def test_room_observation_never_grants_authority(pid, room, why):
    gate = LiveSessionGate(epoch=SessionEpoch("password_room"))
    gate.observe_native_guard(guard(pid=pid))
    authorize(gate)
    assert gate.status().write_allowed
    data = guard(pid=pid, room_state=room, room_reason=why, write_allowed=False,
                 reason="multiplayer_observation_only", session_server_type="network_client",
                 live_player_count=2, live_country_human_count=1, session_machine_count=2,
                 live_verified=False, live_player_country_id=0)
    gate.observe_native_guard(data)
    sticky = room == "uncontrolled"
    assert gate.native_guard_snapshot()["room_reason"] == why
    assert gate.status().mode == SessionMode.MULTIPLAYER and not gate.status().write_allowed
    assert not gate.autonomy_allowed() and gate.status().sticky_locked == sticky
    with pytest.raises(SessionWriteDenied):
        gate.check("game_write", actor_country_id=0)
    gate.observe_native_guard(guard(pid=pid))
    assert not gate.status().write_allowed
    authorize(gate)
    assert gate.status().write_allowed == (not sticky)


def test_room_verdict_cannot_override_lock():
    gate = LiveSessionGate(epoch=SessionEpoch("inconsistent"))
    with pytest.raises(SessionWriteDenied):
        gate.observe_native_guard(guard(pid=940704, room_state="controlled", room_reason="verified"))
    assert not gate.autonomy_allowed()


@pytest.mark.parametrize("role,route", [("network_host","host"),("network_client","direct"),("network_client","list")])
def test_controlled_current_local_player(role, route):
    live = guard(pid=940705, room_state="controlled", room_reason="verified",
                 room_route=route, session_server_type=role, session_machine_count=2,
                 live_player_count=2, live_country_human_count=1, live_verified=True,
                 live_player_country_id=17, room_sequence=9, reason="controlled_multiplayer_confirmed")
    gate = LiveSessionGate(epoch=SessionEpoch("controlled"))
    provider = SessionEvidenceProducer(gate, native_status_provider=lambda: {
        "single_player": False, "authorized": True, "country_id": 17,
        "authorized_country_ids": (17,18), "multiplayer_guard": live})
    status = provider.poll(None)
    assert status.mode == SessionMode.MULTIPLAYER and status.authorized_country_ids == (17,)
    assert gate.check("game_write",actor_country_id=17).write_allowed
    gate.observe_native_guard(dict(live,room_sequence=10))
    assert not gate.status().write_allowed
    provider.poll(None)
    gate.observe_native_guard(dict(live,room_state="unknown",room_reason="connection_changed",write_allowed=False))
    assert not gate.status().write_allowed and not gate.status().sticky_locked
