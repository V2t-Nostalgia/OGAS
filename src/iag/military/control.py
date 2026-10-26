"""Fleet control state and source arbitration.

ACTIVE_TASK means OGAS owns an operation task. PENDING_FOR_TASK means the task
was released while the operation still owns the fleet and waits for a new task.
IDLE means the operation has released control. The game's native AI is never
described as having taken control until a real command path exists.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

from .errors import MilitaryError


class ControlState(str, Enum):
    ACTIVE_TASK = "ACTIVE_TASK"
    PENDING_FOR_TASK = "PENDING_FOR_TASK"
    IDLE = "IDLE"


class ControlOwner(str, Enum):
    OGAS = "ogas"
    HUMAN = "human"
    HUMAN_AI = "human_ai"


@dataclass
class FleetControl:
    fleet_id: int
    state: ControlState = ControlState.IDLE
    task_id: str | None = None
    manual_override: bool = False
    owner: ControlOwner = ControlOwner.OGAS

    def assign_task(self, task_id: str) -> None:
        if not isinstance(task_id, str) or not task_id:
            raise MilitaryError("task_id must be a nonempty string")
        if self.task_id not in (None, task_id):
            raise MilitaryError("fleet already has a different exclusive task")
        self.task_id = task_id
        self.state = ControlState.ACTIVE_TASK
        self.owner = ControlOwner.OGAS

    def release_task(self) -> None:
        self.task_id = None
        self.state = ControlState.PENDING_FOR_TASK
        self.owner = ControlOwner.OGAS

    def release_control(self, *, owner: ControlOwner = ControlOwner.OGAS) -> None:
        self.task_id = None
        self.state = ControlState.IDLE
        self.owner = owner

    def observe_manual_order(self) -> None:
        self.manual_override = True
        self.task_id = None
        self.state = ControlState.IDLE
        self.owner = ControlOwner.HUMAN

    def return_automation(self) -> None:
        self.manual_override = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "fleet_id": self.fleet_id,
            "state": self.state.value,
            "task_id": self.task_id,
            "manual_override": self.manual_override,
            "owner": self.owner.value,
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> FleetControl:
        return cls(
            fleet_id=int(value.get("fleet_id", 0)),
            state=ControlState(str(value.get("state") or "IDLE")),
            task_id=value.get("task_id"),
            manual_override=bool(value.get("manual_override", False)),
            owner=ControlOwner(str(value.get("owner") or "ogas")),
        )


def source_permission(
    source: str,
    state: str | ControlState,
    *,
    empire_kind: str,
    manual_override: bool = False,
) -> bool | None:
    """Classify command authority; None means unresolved provenance.

    This mirrors the R1 domain policy. It classifies authority only; native
    interception and reserialization are separate capabilities.
    """

    if isinstance(state, ControlState):
        state_value = state.value
    else:
        state_value = str(state)
    if state_value not in {item.value for item in ControlState}:
        raise MilitaryError("invalid control state")
    if empire_kind not in {"player", "llm"}:
        raise MilitaryError("empire_kind must be player or llm")
    if source == "human":
        return empire_kind == "player"
    if source == "military_llm":
        return empire_kind == "llm"
    if source not in {"ogas", "native_ai", "human_ai"}:
        return None
    if manual_override:
        return False
    if source == "ogas":
        return state_value == ControlState.ACTIVE_TASK.value
    return empire_kind == "llm" and state_value == ControlState.IDLE.value


def ogas_may_execute(control: FleetControl, *, empire_kind: str = "llm") -> bool:
    return bool(
        not control.manual_override
        and source_permission(
            "ogas",
            control.state,
            empire_kind=empire_kind,
        )
    )


def native_ai_may_execute(control: FleetControl, *, empire_kind: str = "llm") -> bool:
    return bool(
        source_permission(
            "human_ai",
            control.state,
            empire_kind=empire_kind,
            manual_override=control.manual_override,
        )
    )
