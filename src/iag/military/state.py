"""Durable, session-and-country partitioned military operation state."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Self

from .control import ControlState, FleetControl
from .errors import OperationNotFound, StateError
from .model import (
    ArmyGroupSpec,
    CommandKind,
    CommandState,
    GroupOperationalState,
    GroupRole,
    OperationPlan,
)


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass
class Reservation:
    fleet_id: int
    task_id: str
    group_id: str
    command_id: str | None = None
    created_at: str = field(default_factory=_now)
    reason: str = "exclusive_whole_fleet_assignment"

    def to_dict(self) -> dict[str, Any]:
        return {
            "fleet_id": self.fleet_id,
            "task_id": self.task_id,
            "group_id": self.group_id,
            "command_id": self.command_id,
            "created_at": self.created_at,
            "reason": self.reason,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> Reservation:
        return cls(
            fleet_id=int(value.get("fleet_id", 0)),
            task_id=str(value.get("task_id") or ""),
            group_id=str(value.get("group_id") or ""),
            command_id=value.get("command_id"),
            created_at=str(value.get("created_at") or _now()),
            reason=str(value.get("reason") or "exclusive_whole_fleet_assignment"),
        )


@dataclass
class CommandRecord:
    command_id: str
    fleet_id: int
    task_id: str | None
    group_id: str
    kind: CommandKind
    destination_system_id: int | None
    target_fleet_id: int | None
    route: tuple[int, ...]
    state: CommandState
    request_id: str
    created_at: str = field(default_factory=_now)
    accepted_at: str | None = None
    arrived_at: str | None = None
    result_status: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    anchor_move: bool = False

    @property
    def active(self) -> bool:
        return self.state in {
            CommandState.ACCEPTED,
            CommandState.ACCEPTED_PENDING,
            CommandState.UNKNOWN,
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "command_id": self.command_id,
            "fleet_id": self.fleet_id,
            "task_id": self.task_id,
            "group_id": self.group_id,
            "kind": self.kind.value,
            "destination_system_id": self.destination_system_id,
            "target_fleet_id": self.target_fleet_id,
            "route": list(self.route),
            "state": self.state.value,
            "request_id": self.request_id,
            "created_at": self.created_at,
            "accepted_at": self.accepted_at,
            "arrived_at": self.arrived_at,
            "result_status": self.result_status,
            "evidence": dict(self.evidence),
            "error": self.error,
            "anchor_move": self.anchor_move,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> CommandRecord:
        return cls(
            command_id=str(value.get("command_id") or ""),
            fleet_id=int(value.get("fleet_id", 0)),
            task_id=value.get("task_id"),
            group_id=str(value.get("group_id") or ""),
            kind=CommandKind(str(value.get("kind") or "MOVE")),
            destination_system_id=value.get("destination_system_id"),
            target_fleet_id=value.get("target_fleet_id"),
            route=tuple(int(v) for v in value.get("route", ())),
            state=CommandState(str(value.get("state") or "DESIRED")),
            request_id=str(value.get("request_id") or ""),
            created_at=str(value.get("created_at") or _now()),
            accepted_at=value.get("accepted_at"),
            arrived_at=value.get("arrived_at"),
            result_status=value.get("result_status"),
            evidence=dict(value.get("evidence") or {}),
            error=value.get("error"),
            anchor_move=bool(value.get("anchor_move", False)),
        )


@dataclass
class GroupRuntime:
    group_id: str
    role: GroupRole
    flagship_fleet_id: int
    member_fleet_ids: tuple[int, ...]
    formation_level: int
    anchor_system_id: int
    operational_state: GroupOperationalState = GroupOperationalState.READY
    successor_fleet_id: int | None = None
    flagship_alive: bool = True
    anchor_target_system_id: int | None = None
    warnings: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        if self.anchor_system_id is None:
            raise StateError("group runtime requires a resolved anchor")
        self.anchor_system_id = int(self.anchor_system_id)

    @classmethod
    def from_spec(cls, spec: ArmyGroupSpec) -> GroupRuntime:
        return cls(
            group_id=spec.group_id,
            role=spec.role,
            flagship_fleet_id=spec.flagship_fleet_id,
            member_fleet_ids=spec.member_fleet_ids,
            formation_level=spec.formation_level,
            anchor_system_id=spec.anchor_system_id,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "role": self.role.value,
            "flagship_fleet_id": self.flagship_fleet_id,
            "member_fleet_ids": list(self.member_fleet_ids),
            "formation_level": self.formation_level,
            "anchor_system_id": self.anchor_system_id,
            "operational_state": self.operational_state.value,
            "successor_fleet_id": self.successor_fleet_id,
            "flagship_alive": self.flagship_alive,
            "anchor_target_system_id": self.anchor_target_system_id,
            "warnings": list(self.warnings),
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> GroupRuntime:
        return cls(
            group_id=str(value.get("group_id") or ""),
            role=GroupRole(str(value.get("role") or "ASSAULT")),
            flagship_fleet_id=int(value.get("flagship_fleet_id", 0)),
            member_fleet_ids=tuple(int(v) for v in value.get("member_fleet_ids", ())),
            formation_level=int(value.get("formation_level", 2)),
            anchor_system_id=value.get("anchor_system_id"),
            operational_state=GroupOperationalState(
                str(value.get("operational_state") or "READY")
            ),
            successor_fleet_id=value.get("successor_fleet_id"),
            flagship_alive=bool(value.get("flagship_alive", True)),
            anchor_target_system_id=value.get("anchor_target_system_id"),
            warnings=list(value.get("warnings") or ()),
        )


@dataclass
class OperationProgress:
    controlled_systems: set[int] = field(default_factory=set)
    completed_tasks: set[str] = field(default_factory=set)
    assault_done: bool = False
    flank_done: bool = False
    operation_done: bool = False
    updated_at: str = field(default_factory=_now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "controlled_systems": sorted(self.controlled_systems),
            "completed_tasks": sorted(self.completed_tasks),
            "assault_done": self.assault_done,
            "flank_done": self.flank_done,
            "operation_done": self.operation_done,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any] | None) -> OperationProgress:
        value = value or {}
        return cls(
            controlled_systems={int(v) for v in value.get("controlled_systems", ())},
            completed_tasks={str(v) for v in value.get("completed_tasks", ())},
            assault_done=bool(value.get("assault_done", False)),
            flank_done=bool(value.get("flank_done", False)),
            operation_done=bool(value.get("operation_done", False)),
            updated_at=str(value.get("updated_at") or _now()),
        )


@dataclass
class OperationRecord:
    plan: OperationPlan
    controls: dict[int, FleetControl]
    groups: dict[str, GroupRuntime]
    desired: dict[int, str | None] = field(default_factory=dict)
    reservations: dict[int, Reservation] = field(default_factory=dict)
    commands: list[CommandRecord] = field(default_factory=list)
    arrived: dict[int, dict[str, Any]] = field(default_factory=dict)
    progress: OperationProgress = field(default_factory=OperationProgress)
    stability: dict[str, dict] = field(default_factory=dict)
    allocation: dict[str, Any] = field(default_factory=dict)
    status: ControlState = ControlState.ACTIVE_TASK
    handoff: dict[str, Any] | None = None
    warnings: list[str] = field(default_factory=list)
    revision: int = 1
    updated_at: str = field(default_factory=_now)

    def group(self, group_id: str) -> GroupRuntime:
        try:
            return self.groups[group_id]
        except KeyError as error:
            raise OperationNotFound(f"unknown army group {group_id!r}") from error

    def command_for(self, fleet_id: int) -> CommandRecord | None:
        for command in reversed(self.commands):
            if command.fleet_id == fleet_id and command.active:
                return command
        return None

    def reserve(
        self,
        fleet_id: int,
        task_id: str,
        group_id: str,
        *,
        command_id: str | None = None,
    ) -> Reservation:
        current = self.reservations.get(fleet_id)
        if current is not None and current.task_id != task_id:
            active = self.command_for(fleet_id)
            if active is not None:
                raise StateError(
                    f"fleet {fleet_id} has an unresolved accepted command; cannot reserve another task"
                )
        reservation = Reservation(fleet_id, task_id, group_id, command_id)
        self.reservations[fleet_id] = reservation
        return reservation

    def clear_reservation(self, fleet_id: int) -> None:
        self.reservations.pop(fleet_id, None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "plan": self.plan.to_dict(),
            "controls": {
                str(key): value.to_dict()
                for key, value in sorted(self.controls.items())
            },
            "groups": {
                key: value.to_dict() for key, value in sorted(self.groups.items())
            },
            "desired": {str(key): value for key, value in sorted(self.desired.items())},
            "reservations": {
                str(key): value.to_dict()
                for key, value in sorted(self.reservations.items())
            },
            "commands": [command.to_dict() for command in self.commands],
            "arrived": {str(key): value for key, value in sorted(self.arrived.items())},
            "progress": self.progress.to_dict(),
            "stability": self.stability,
            "allocation": self.allocation,
            "status": self.status.value,
            "handoff": self.handoff,
            "warnings": list(self.warnings),
            "revision": self.revision,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> OperationRecord:
        return cls(
            plan=OperationPlan.from_dict(value.get("plan") or {}),
            controls={
                int(key): FleetControl.from_dict(item)
                for key, item in (value.get("controls") or {}).items()
            },
            groups={
                str(key): GroupRuntime.from_dict(item)
                for key, item in (value.get("groups") or {}).items()
            },
            desired={
                int(key): item for key, item in (value.get("desired") or {}).items()
            },
            reservations={
                int(key): Reservation.from_dict(item)
                for key, item in (value.get("reservations") or {}).items()
            },
            commands=[
                CommandRecord.from_dict(item) for item in value.get("commands", ())
            ],
            arrived={
                int(key): dict(item)
                for key, item in (value.get("arrived") or {}).items()
            },
            progress=OperationProgress.from_dict(value.get("progress")),
            stability={
                str(key): dict(item)
                for key, item in (value.get("stability") or {}).items()
            },
            allocation=dict(value.get("allocation") or {}),
            status=ControlState(str(value.get("status") or "ACTIVE_TASK")),
            handoff=value.get("handoff"),
            warnings=list(value.get("warnings") or ()),
            revision=int(value.get("revision", 1)),
            updated_at=str(value.get("updated_at") or _now()),
        )


@dataclass
class MilitaryState:
    schema_version: int
    session_id: str
    country_id: int
    operations: dict[str, OperationRecord] = field(default_factory=dict)
    group_templates: dict[str, dict[str, Any]] = field(default_factory=dict)
    observed_world: dict[str, Any] | None = None
    updated_at: str = field(default_factory=_now)

    def operation(self, operation_id: str) -> OperationRecord:
        try:
            return self.operations[operation_id]
        except KeyError as error:
            raise OperationNotFound(
                f"operation {operation_id!r} is not present for this session/country"
            ) from error

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "session_id": self.session_id,
            "country_id": self.country_id,
            "operations": {
                key: value.to_dict() for key, value in sorted(self.operations.items())
            },
            "group_templates": {
                key: dict(value) for key, value in sorted(self.group_templates.items())
            },
            "observed_world": self.observed_world,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> MilitaryState:
        if value.get("schema_version") != 1:
            raise StateError("unsupported military state schema")
        return cls(
            schema_version=1,
            session_id=str(value.get("session_id") or ""),
            country_id=int(value.get("country_id", -1)),
            operations={
                str(key): OperationRecord.from_dict(item)
                for key, item in (value.get("operations") or {}).items()
            },
            group_templates={
                str(key): dict(item)
                for key, item in (value.get("group_templates") or {}).items()
            },
            observed_world=value.get("observed_world"),
            updated_at=str(value.get("updated_at") or _now()),
        )


class _ProcessLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.handle = None

    def __enter__(self) -> Self:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        if os.name == "nt":
            import msvcrt

            self.handle.seek(0)
            self.handle.write(b"\0")
            self.handle.flush()
            self.handle.seek(0)
            msvcrt.locking(self.handle.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl

            fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX)
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        if self.handle is None:
            return
        try:
            if os.name == "nt":
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
        finally:
            self.handle.close()


class DurableMilitaryStore:
    """Atomic JSON state files partitioned by session and country.

    The domain owns this state. It does not write the shared PlatformStore and
    never lets one empire load another empire's operation record.
    """

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self._thread_lock = threading.RLock()

    def _identity(self, session_id: str, country_id: int) -> tuple[str, int]:
        if not isinstance(session_id, str) or not session_id:
            raise StateError("session_id is required")
        if isinstance(country_id, bool):
            raise StateError("country_id must be an integer")
        return session_id, int(country_id)

    def _path(self, session_id: str, country_id: int) -> Path:
        digest = hashlib.sha256(f"{session_id}:{country_id}".encode()).hexdigest()
        return self.root / f"military-{digest}.json"

    def load(self, session_id: str, country_id: int) -> MilitaryState:
        session_id, country_id = self._identity(session_id, country_id)
        path = self._path(session_id, country_id)
        with self._thread_lock:
            if not path.exists():
                return MilitaryState(1, session_id, country_id)
            try:
                value = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError, UnicodeError) as error:
                raise StateError(f"military state is unreadable: {error}") from error
            if not isinstance(value, dict):
                raise StateError("military state root must be an object")
            state = MilitaryState.from_dict(value)
            if state.session_id != session_id or state.country_id != country_id:
                raise StateError(
                    "military state belongs to a different session/country"
                )
            return state

    def save(self, state: MilitaryState) -> None:
        session_id, country_id = self._identity(state.session_id, state.country_id)
        path = self._path(session_id, country_id)
        state.updated_at = _now()
        encoded = json.dumps(
            state.to_dict(), ensure_ascii=False, sort_keys=True, allow_nan=False
        )
        with self._thread_lock:
            temporary = path.with_suffix(f".tmp-{os.getpid()}-{threading.get_ident()}")
            try:
                with temporary.open("w", encoding="utf-8") as handle:
                    handle.write(encoded)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, path)
            finally:
                if temporary.exists():
                    temporary.unlink(missing_ok=True)

    @contextmanager
    def transaction(self, session_id: str, country_id: int) -> Iterator[MilitaryState]:
        session_id, country_id = self._identity(session_id, country_id)
        path = self._path(session_id, country_id)
        with self._thread_lock, _ProcessLock(path.with_suffix(".lock")):
            state = self.load(session_id, country_id)
            yield state
            self.save(state)
