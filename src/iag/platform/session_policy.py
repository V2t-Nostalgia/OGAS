"""Application-only session policy; never issues native dispatch leases."""

from __future__ import annotations

from iag.stellaris.execution.session_admission import controlled_player, player_session

import time
import threading
import uuid
from dataclasses import dataclass, field
from enum import StrEnum


class SessionWriteDenied(RuntimeError):
    pass


_SEAT_COUNTS = ("session_machine_count", "live_player_count", "live_country_human_count")
_SEAT_FIELDS = frozenset((*_SEAT_COUNTS, "session_server_type", "live_player_country_id", "live_verified"))
_SERVER_TYPES = {"local_single_player", "network_host", "network_client", "unknown"}


def _count(value):
    return type(value) is int and 0 <= value <= 0x7fffffff


def _country_id(value):
    return type(value) is int and 0 <= value < 0xffffffff


def native_seats_confirm_single_player(status):
    return (status.get("session_server_type") == "local_single_player"
            and all(_count(status.get(key)) for key in _SEAT_COUNTS)
            and tuple(status[key] for key in _SEAT_COUNTS) == (0, 1, 1)
            and _country_id(status.get("live_player_country_id")))


def native_player(status, country):
    return (status.get("live_player_country_id") == country
            and (native_seats_confirm_single_player(status) or controlled_player(status)))


def _native_seat_fields_valid(status):
    server = status.get("session_server_type", "unknown")
    country = status.get("live_player_country_id")
    return (isinstance(server, str) and server in _SERVER_TYPES
            and all(status.get(key) is None or _count(status[key]) for key in _SEAT_COUNTS)
            and (country is None or _country_id(country))
            and type(status.get("live_verified", False)) is bool)


def _native_seats_report_multiplayer(status):
    return (status.get("session_server_type") in ("network_host", "network_client")
            or any(_count(status.get(key)) and status[key] > limit
                   for key, limit in zip(_SEAT_COUNTS, (0, 1, 1), strict=True)))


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

    def __init__(self, *, epoch, lease_dir=None, requires_seat_fields=None):
        self.epoch = epoch
        self._requires_seat_fields = requires_seat_fields
        self._process_identity = None
        self._native_guard = None
        self._guard_observed_at = 0.0
        self._hold = None
        self.invalidate("No current session evidence", epoch=epoch)

    def hold(self, reason):
        """An application-level stop on every write (e.g. ``campaign_mismatch``), independent of
        native evidence and kept across ``invalidate``; ``None`` releases it."""
        with _PROCESS_LOCK:
            self._hold = reason

    def held(self):
        with _PROCESS_LOCK:
            return self._hold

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
            live_multiplayer = _native_seats_report_multiplayer(status)
            room = status.get("room_state")
            temporary = room in ("controlled", "unknown")
            controlled = controlled_player(status)
            if self._native_guard and any(
                self._native_guard.get(k) != status.get(k)
                for k in ("room_state", "room_sequence", "live_player_country_id")
            ):
                self._evidence = None
            if (status.get("sticky_locked") is True or room == "uncontrolled"
                    or (live_multiplayer and not temporary)):
                _PROCESS_REVOCATIONS.setdefault(
                    identity, reason if status.get("sticky_locked") is True and valid_reason else "multiplayer_locked")
            seat_fields_required = _SEAT_FIELDS.intersection(status) or (
                self._requires_seat_fields is not None and self._requires_seat_fields())
            if (any(type(status.get(key)) is not bool
                    for key in ("installed", "sticky_locked", "write_allowed"))
                    or ("room_state" in status and (
                        room not in ("controlled", "unknown", "uncontrolled")
                        or not isinstance(status.get("room_reason"), str) or not status["room_reason"]
                        or (status["write_allowed"] and not controlled)))
                    or not valid_reason or not _native_seat_fields_valid(status)
                    or (seat_fields_required and not _SEAT_FIELDS.issubset(status))
                    or (status["write_allowed"] and (
                        not status["installed"] or status["sticky_locked"] or (live_multiplayer and not controlled)
                        or (seat_fields_required and not controlled and not native_seats_confirm_single_player(status))))):
                self.invalidate("Native multiplayer guard state is inconsistent")
                raise SessionWriteDenied(self._reason)
            if not status["write_allowed"]:
                self.invalidate(reason)
            self._native_guard = dict(status)
            self._guard_observed_at = time.monotonic()

    def process_revocation(self):
        with _PROCESS_LOCK:
            return _PROCESS_REVOCATIONS.get(self._process_identity)

    def native_guard_snapshot(self):
        """Latest observed native multiplayer guard for display (never a write permit)."""
        with _PROCESS_LOCK:
            revoked = self.process_revocation()
            if revoked is not None:
                if self._native_guard is not None and self._native_guard.get("sticky_locked") is True:
                    return dict(self._native_guard)
                if self._native_guard and "room_state" in self._native_guard:
                    return {**self._native_guard, "sticky_locked": True, "write_allowed": False, "reason": revoked}
                pid, ticks = self._process_identity or (None, None)
                return {
                    "schema": "ogas.multiplayer_guard.v1",
                    "installed": True,
                    "sticky_locked": True,
                    "write_allowed": False,
                    "reason": revoked,
                    "process_id": pid,
                    "process_start_ticks": ticks,
                }
            guard = self._native_guard
            if guard is None or not self._has_required_seat_fields(guard):
                return None
            return dict(guard)

    def _has_required_seat_fields(self, guard):
        return (self._requires_seat_fields is None or not self._requires_seat_fields()
                or _SEAT_FIELDS.issubset(guard))

    def native_guard_age(self):
        with _PROCESS_LOCK:
            if self._native_guard is None:
                return None
            return time.monotonic() - self._guard_observed_at

    def autonomy_allowed(self):
        with _PROCESS_LOCK:
            return self._hold is None and self._native_authority()

    def _native_authority(self):
        with _PROCESS_LOCK:
            if self.process_revocation() is not None:
                return False
            guard = self._native_guard
            return (guard is not None and time.monotonic() - self._guard_observed_at <= 5
                    and guard.get("installed") is True and guard.get("sticky_locked") is False
                    and guard.get("write_allowed") is True
                    and self._has_required_seat_fields(guard))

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
            room = self._native_guard and "room_state" in self._native_guard
            if room and not controlled_player(self._native_guard):
                return SessionPolicyStatus(SessionMode.MULTIPLAYER, False,
                    self._native_guard["reason"], (), False, self._process_identity)
            evidence = self._evidence
            fresh = (evidence is not None and time.monotonic() - self._observed_at <= 5
                     and self._native_authority())
            mode = evidence.mode if fresh else SessionMode.UNKNOWN
            if room:
                mode = SessionMode.MULTIPLAYER
            if self._hold is not None:
                return SessionPolicyStatus(mode, False, self._hold, (), False, self._process_identity)
            countries = evidence.authorized_country_ids if fresh else ()
            if room:
                countries = tuple(c for c in countries if c == self._native_guard["live_player_country_id"]
                                  and evidence.mode == SessionMode.MULTIPLAYER)
            return SessionPolicyStatus(
                mode, bool(countries) and (mode == SessionMode.SINGLE_PLAYER or bool(room)),
                self._reason if fresh else "Current native authority unavailable",
                countries, False, self._process_identity,
            )

    def check(self, operation, *, actor_country_id=None):
        status = self.status()
        if operation == "game_write" and not status.sticky_locked and self.held() is not None:
            raise SessionWriteDenied(self.held())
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
                    allowed = (player_session(values) and values.get("authorized") is True
                               and self.gate.autonomy_allowed())
                    self.gate.observe(SessionEvidence(
                        self.gate.epoch,
                        (SessionMode.MULTIPLAYER if controlled_player(guard) else SessionMode.SINGLE_PLAYER)
                        if allowed else SessionMode.UNKNOWN,
                        SessionEvidenceKind.NATIVE_SESSION_STATE, "mainline_provider",
                        "Current provider status", countries if allowed else (),
                    ))
        except Exception as error:  # noqa: BLE001 - loss of provider evidence must revoke writes.
            from iag.stellaris.execution.native_runtime import NativeRuntimeBusy

            # A busy one-client runtime pipe teaches nothing about the session, so the
            # last evidence simply runs out its five seconds. Anything else revokes now.
            if not isinstance(error, NativeRuntimeBusy):
                self.gate.invalidate("Current provider status could not be confirmed")
        return self.gate.status()


class WindowsPassivePeerCollector:
    """Compatibility placeholder; this integration does not install packet hooks."""

    def start(self):
        raise RuntimeError("Passive peer collection is not part of the desktop integration")

    def stop(self):
        pass
