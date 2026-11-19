"""Application-only session policy; never issues native dispatch leases."""

from __future__ import annotations

import time
import threading
import uuid
from dataclasses import dataclass, field
from enum import StrEnum


class SessionWriteDenied(RuntimeError):
    pass


class SessionMode(StrEnum):
    UNKNOWN = "unknown"
    SINGLE_PLAYER = "single_player"
    MULTIPLAYER = "multiplayer"


class SessionEvidenceKind(StrEnum):
    NATIVE_SESSION_STATE = "native_session_state"
    REMOTE_PEER = "remote_peer"


@dataclass(frozen=True)
class SessionEpoch:
    session_id: str
    nonce: str = field(default_factory=lambda: uuid.uuid4().hex)


@dataclass(frozen=True)
class SessionEvidence:
    epoch: SessionEpoch
    mode: SessionMode
    kind: SessionEvidenceKind
    source: str
    reason: str
    authorized_country_ids: tuple[int, ...] = ()


@dataclass(frozen=True)
class SessionPolicyStatus:
    mode: SessionMode
    write_allowed: bool
    reason: str
    authorized_country_ids: tuple[int, ...] = ()
    sticky_locked: bool = False
    process_identity: tuple[int, str] | None = None


_PROCESS_LOCK = threading.RLock()
_PROCESS_REVOCATIONS: dict[tuple[int, str], str] = {}


class LiveSessionGate:
    """Additional UI policy, not a substitute for the main Broker's checks."""

    def __init__(self, *, epoch, lease_dir=None):
        self.epoch = epoch
        self._process_identity = None
        self._native_guard = None
        self._guard_observed_at = 0.0
        self.invalidate("No current session evidence", epoch=epoch)

    def observe_native_guard(self, status):
        """Mirror native revocation; never grants a native submission permit."""
        with _PROCESS_LOCK:
            if not isinstance(status, dict) or status.get("schema") != "ogas.multiplayer_guard.v1":
                self.invalidate("Reliable native multiplayer guard required")
                raise SessionWriteDenied(self._reason)
            pid, ticks = status.get("process_id"), status.get("process_start_ticks")
            if (type(pid) is not int or pid <= 0 or not isinstance(ticks, str)
                    or not ticks.isascii() or not ticks.isdecimal() or ticks.startswith("0")):
                self.invalidate("Canonical native process identity required")
                raise SessionWriteDenied(self._reason)
            identity = (pid, ticks)
            if identity != self._process_identity:
                self.invalidate("Native process identity changed; country authority required")
            self._process_identity = identity
            reason = status.get("reason")
            valid_reason = isinstance(reason, str) and bool(reason.strip())
            # Preserve a positive revocation even if another field is malformed.
            if status.get("sticky_locked") is True:
                _PROCESS_REVOCATIONS.setdefault(identity, reason if valid_reason else "multiplayer_locked")
            if (any(type(status.get(key)) is not bool
                    for key in ("installed", "sticky_locked", "write_allowed"))
                    or not valid_reason
                    or (status["write_allowed"] and (not status["installed"] or status["sticky_locked"]))):
                self.invalidate("Native multiplayer guard state is inconsistent")
                raise SessionWriteDenied(self._reason)
            if not status["write_allowed"]:
                self.invalidate(reason)
            self._native_guard = dict(status)
            self._guard_observed_at = time.monotonic()

    def process_revocation(self):
        with _PROCESS_LOCK:
            return _PROCESS_REVOCATIONS.get(self._process_identity)

    def autonomy_allowed(self):
        with _PROCESS_LOCK:
            if self.process_revocation() is not None:
                return False
            guard = self._native_guard
            return (guard is not None and time.monotonic() - self._guard_observed_at <= 5
                    and guard.get("installed") is True and guard.get("sticky_locked") is False
                    and guard.get("write_allowed") is True)

    def invalidate(self, reason, *, epoch=None):
        with _PROCESS_LOCK:
            self.epoch = epoch or SessionEpoch(self.epoch.session_id)
            self._evidence = None
            self._native_guard = None
            self._observed_at = 0.0
            self._reason = reason

    def observe(self, evidence):
        with _PROCESS_LOCK:
            if evidence.epoch != self.epoch:
                raise SessionWriteDenied("Session evidence belongs to another epoch")
            self._evidence = evidence
            self._observed_at = time.monotonic()
            self._reason = evidence.reason

    def status(self):
        with _PROCESS_LOCK:
            revoked = self.process_revocation()
            if revoked is not None:
                return SessionPolicyStatus(SessionMode.MULTIPLAYER, False, revoked, (), True, self._process_identity)
            evidence = self._evidence
            fresh = (evidence is not None and time.monotonic() - self._observed_at <= 5
                     and self.autonomy_allowed())
            mode = evidence.mode if fresh else SessionMode.UNKNOWN
            countries = evidence.authorized_country_ids if fresh else ()
            return SessionPolicyStatus(
                mode, mode == SessionMode.SINGLE_PLAYER and bool(countries),
                self._reason if fresh else "Current native authority unavailable",
                countries, False, self._process_identity,
            )

    def check(self, operation, *, actor_country_id=None):
        status = self.status()
        if operation == "game_write" and (
            not status.write_allowed or actor_country_id not in status.authorized_country_ids
        ):
            raise SessionWriteDenied("Current single-player authorization required: " + status.reason)
        return status


class SessionEvidenceProducer:
    """Consume an application-supplied current status; saves never grant writes."""

    def __init__(self, gate, *, native_status_provider, **unused):
        self.gate = gate
        self.provider = native_status_provider

    def start(self):
        pass

    def stop(self):
        pass

    def poll(self, observation):
        try:
            status = self.provider()
            if status is None:
                self.gate.invalidate("Current mainline native status adapter unavailable")
            else:
                # Only a trusted provider may supply a complete, current grant.
                values = status if isinstance(status, dict) else vars(status)
                guard = values.get("multiplayer_guard")
                # Apply one provider response atomically with respect to other
                # empire gates. Never hold this lock during provider/network IO.
                with _PROCESS_LOCK:
                    self.gate.observe_native_guard(guard)
                    countries = tuple(values.get("authorized_country_ids", ()))
                    allowed = (values.get("single_player") is True and values.get("authorized") is True
                               and self.gate.autonomy_allowed())
                    self.gate.observe(SessionEvidence(
                        self.gate.epoch,
                        SessionMode.SINGLE_PLAYER if allowed else SessionMode.UNKNOWN,
                        SessionEvidenceKind.NATIVE_SESSION_STATE, "mainline_provider",
                        "Current provider status", countries if allowed else (),
                    ))
        except Exception:  # noqa: BLE001 - loss of provider evidence must revoke writes.
            self.gate.invalidate("Current provider status could not be confirmed")
        return self.gate.status()


class WindowsPassivePeerCollector:
    """Compatibility placeholder; this integration does not install packet hooks."""

    def start(self):
        raise RuntimeError("Passive peer collection is not part of the desktop integration")

    def stop(self):
        pass
