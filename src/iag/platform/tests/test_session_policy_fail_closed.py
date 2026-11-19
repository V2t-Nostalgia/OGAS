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
