"""Application-only session policy; never issues native dispatch leases."""

from __future__ import annotations

import time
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


class LiveSessionGate:
    """Additional UI policy, not a substitute for the main Broker's checks."""

    def __init__(self, *, epoch, lease_dir=None):
        self.epoch = epoch
        self.invalidate("No current session evidence", epoch=epoch)

    def invalidate(self, reason, *, epoch=None):
        self.epoch = epoch or SessionEpoch(self.epoch.session_id)
        self._evidence = None
        self._observed_at = 0.0
        self._reason = reason

    def observe(self, evidence):
        if evidence.epoch != self.epoch:
            raise SessionWriteDenied("Session evidence belongs to another epoch")
        self._evidence = evidence
        self._observed_at = time.monotonic()
        self._reason = evidence.reason

    def status(self):
        evidence = self._evidence
        fresh = evidence is not None and time.monotonic() - self._observed_at <= 5
        mode = evidence.mode if fresh else SessionMode.UNKNOWN
        countries = evidence.authorized_country_ids if fresh else ()
        return SessionPolicyStatus(
            mode, mode == SessionMode.SINGLE_PLAYER and bool(countries),
            self._reason if fresh else "Current native authority unavailable",
            countries,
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
                countries = tuple(values.get("authorized_country_ids", ()))
                allowed = values.get("single_player") is True and values.get("authorized") is True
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
