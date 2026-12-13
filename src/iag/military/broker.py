"""Native broker adapter for military commands and explicit human-AI handoff."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC
from typing import Any, Protocol

from iag.platform.session_policy import SessionWriteDenied
from iag.stellaris.execution.action_registry import (
    ActionRisk,
    AttackFleetTarget,
    MoveFleetTarget,
)
from iag.stellaris.execution.broker import (
    CandidateIdentity,
    ExecutionAuthority,
    PreparedAction,
    SourceSnapshot,
)

from .errors import AuthorityError, MilitaryError, UnsupportedCapability
from .model import MilitaryWorldView

_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def _now_iso() -> str:
    from datetime import datetime

    return datetime.now(UTC).isoformat()


@dataclass(frozen=True)
class ExecutionOutcome:
    status: str
    raw_status: str | None = None
    evidence: dict[str, Any] = field(default_factory=dict)
    error: str | None = None

    @property
    def accepted(self) -> bool:
        return self.status in {"accepted", "accepted_pending"}

    @property
    def terminal(self) -> bool:
        return self.status in {"rejected", "failed", "cancelled"}

    @property
    def unknown(self) -> bool:
        return self.status in {"unknown", "unsupported"}


@dataclass(frozen=True)
class ControlHandoffRequest:
    operation_id: str
    session_id: str
    country_id: int
    fleet_ids: tuple[int, ...]
    assign_to: str = "human_ai"
    snapshot_id: str = ""
    revision: int = 0
    game_date: str | None = None
    authority: ExecutionAuthority | None = None
    action_type: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)


HandoffExecutor = Callable[[ControlHandoffRequest], Any]


@dataclass(frozen=True)
class CurrentMoveOffer:
    instance_id: str
    observation: SourceSnapshot
    action: PreparedAction
    authority: ExecutionAuthority
    evidence: Mapping[str, Any]


@dataclass(frozen=True)
class MoveQualification:
    status: str
    reason: str
    offer: CurrentMoveOffer | None = None


class MoveQuoter(Protocol):
    def __call__(
        self,
        world: MilitaryWorldView,
        *,
        fleet_id: int,
        destination_system_id: int,
        authority: ExecutionAuthority,
    ) -> MoveQualification: ...


class MoveSubmitter(Protocol):
    def __call__(
        self, offer: CurrentMoveOffer, *, request_id: str, intent_id: str
    ) -> Any: ...


@dataclass(frozen=True)
class MovementPort:
    quote: MoveQuoter
    submit: MoveSubmitter


class NativeBrokerAdapter:
    """Prepare existing broker actions and invoke a caller-owned executor once.

    The executor is normally BoundExecutionBroker.execute or the platform's
    equivalent callback. This adapter never retries an exception or an unknown
    result, because the command may already have reached the game.
    """

    application_id = "fleet_operations"

    def __init__(
        self,
        executor: Callable[[PreparedAction], Any] | None = None,
        *,
        capabilities: Any | None = None,
        movement_port: MovementPort | None = None,
    ) -> None:
        self.executor = executor
        self.capabilities = capabilities
        self.movement_port = movement_port
        self._moves: dict[str, tuple[CurrentMoveOffer, str]] = {}

    @staticmethod
    def source_snapshot(world: MilitaryWorldView) -> SourceSnapshot:
        snapshot = str(world.snapshot_id or "")
        if not _SHA256.fullmatch(snapshot):
            raise AuthorityError(
                "the military broker requires a 64-character save sha256 in snapshot_id"
            )
        campaign = str(world.session_id or "")
        if not campaign:
            raise AuthorityError("a campaign/session identity is required")
        return SourceSnapshot(
            campaign_id=campaign,
            revision=int(world.revision),
            save_sha256=snapshot,
            game_date=world.game_date,
        )

    @staticmethod
    def _authority(
        authority: ExecutionAuthority | None,
        *,
        action_type: str,
        risk: ActionRisk,
        world: MilitaryWorldView,
    ) -> ExecutionAuthority:
        if authority is None:
            raise AuthorityError(
                "ExecutionAuthority is required for a native military command"
            )
        if authority.application_id != "fleet_operations":
            raise AuthorityError("military commands require fleet_operations authority")
        if not authority.execution_authorized:
            raise AuthorityError("player authority does not permit execution")
        if authority.actor_country_id != world.country_id:
            raise AuthorityError("authority actor does not match the observed empire")
        if action_type not in authority.granted_action_types:
            raise AuthorityError(
                f"{action_type} is outside the current authority grant"
            )
        if risk not in authority.allowed_risk_classes:
            raise AuthorityError(f"authority does not permit risk class {risk.value}")
        return authority

    def _capability_ready(self, action_type: str) -> bool:
        if self.capabilities is None:
            return True
        tools = getattr(self.capabilities, "tools", ())
        return any(
            getattr(tool, "action_type", None) == action_type
            and getattr(tool, "action_version", 1) == 1
            and getattr(tool, "application_id", None) == self.application_id
            and getattr(tool, "execution_ready", False)
            for tool in tools
        )

    def prepare_move(
        self,
        world: MilitaryWorldView,
        *,
        fleet_id: int,
        destination_system_id: int,
        request_id: str,
        intent_id: str,
        authority: ExecutionAuthority | None = None,
    ) -> PreparedAction:
        target = MoveFleetTarget(
            fleet_id=int(fleet_id),
            destination_system_id=int(destination_system_id),
        )
        risk = ActionRisk.STATE_CHANGE
        selected = self._authority(
            authority,
            action_type="move_fleet",
            risk=risk,
            world=world,
        )
        fleet = world.fleet(fleet_id)
        eligibility = fleet.combat_group_eligibility
        if not eligibility.planning_allowed:
            raise MilitaryError(
                "fleet cannot move in a combat group: " + ", ".join(eligibility.reasons)
            )
        if fleet.system_id is None:
            raise MilitaryError("fleet position is unknown; route cannot be validated")
        if (
            world.graph.shortest_path(fleet.system_id, int(destination_system_id))
            is None
        ):
            raise MilitaryError("destination has no observed hyperlane route")
        if self.movement_port is None:
            raise UnsupportedCapability("current_move_offer_provider_unavailable")
        qualification = self.movement_port.quote(
            world,
            fleet_id=fleet_id,
            destination_system_id=destination_system_id,
            authority=selected,
        )
        if qualification.status != "qualified":
            raise MilitaryError(
                f"move qualification {qualification.status}: {qualification.reason}"
            )
        offer = qualification.offer
        if offer is None:
            raise MilitaryError("qualified_move_offer_missing")
        action = offer.action
        if (
            offer.observation != self.source_snapshot(world)
            or action.application_id != self.application_id
            or action.action_type != "move_fleet"
            or action.action_version != 1
            or action.target.model_dump(mode="json") != target.model_dump(mode="json")
            or offer.authority != selected
            or offer.evidence.get("native_is_valid") is not True
            or offer.evidence.get("submitted") is not False
        ):
            raise MilitaryError("current_move_offer_binding_mismatch")
        self._authority(
            action.authority, action_type="move_fleet", risk=risk, world=world
        )
        self._moves[request_id] = (offer, intent_id)
        return action.model_copy(update={"request_id": request_id})

    def prepare_attack(
        self,
        world: MilitaryWorldView,
        *,
        fleet_id: int,
        target_fleet_id: int,
        request_id: str,
        intent_id: str,
        authority: ExecutionAuthority | None = None,
    ) -> PreparedAction:
        if not self._capability_ready("attack_fleet"):
            raise UnsupportedCapability(
                "broker does not expose execution-ready attack_fleet.v1"
            )
        target = AttackFleetTarget(
            fleet_id=int(fleet_id),
            target_fleet_id=int(target_fleet_id),
        )
        risk = ActionRisk.DESTRUCTIVE_STATE_CHANGE
        selected = self._authority(
            authority,
            action_type="attack_fleet",
            risk=risk,
            world=world,
        )
        return PreparedAction(
            request_id=request_id,
            action_intent_id=intent_id,
            application_id=self.application_id,
            action_type="attack_fleet",
            action_version=1,
            target=target,
            candidate=CandidateIdentity.for_target(intent_id, target),
            source_snapshot=self.source_snapshot(world),
            authority=selected,
        )

    def execute(self, action: PreparedAction) -> ExecutionOutcome:
        qualification_evidence = {}
        if action.action_type == "move_fleet":
            if self.movement_port is None or action.request_id not in self._moves:
                raise UnsupportedCapability(
                    "current_move_offer_required_before_submission"
                )
            offer, intent_id = self._moves[action.request_id]
            qualification_evidence = {
                "current_move_offer": {
                    "instance_id": offer.instance_id,
                    "candidate_id": offer.action.candidate.candidate_id,
                    "observation": offer.observation.model_dump(mode="json"),
                    "native_source": offer.action.source_snapshot.model_dump(
                        mode="json"
                    ),
                }
            }
            if action != offer.action.model_copy(
                update={"request_id": action.request_id}
            ):
                raise MilitaryError("prepared_move_differs_from_current_offer")
            callback = lambda: self.movement_port.submit(
                offer,
                request_id=action.request_id,
                intent_id=intent_id,
            )
        else:
            callback = None if self.executor is None else lambda: self.executor(action)
        if callback is None:
            return ExecutionOutcome(
                status="unsupported",
                error="no native broker executor callback was supplied",
            )
        try:
            result = callback()
        except SessionWriteDenied as error:
            # This is a pre-send authorization/gate denial, not an uncertain
            # side effect. Do not create an UNKNOWN command or reservation.
            raise AuthorityError(
                f"session write denied before dispatch: {error}"
            ) from error
        except AuthorityError:
            raise
        except Exception as error:  # noqa: BLE001 - uncertain side effect
            return ExecutionOutcome(
                status="unknown",
                evidence=qualification_evidence,
                error=f"{type(error).__name__}: {error}",
            )
        outcome = normalize_execution_result(result)
        return replace(outcome, evidence={**outcome.evidence, **qualification_evidence})

    def release_to_human_ai(
        self,
        request: ControlHandoffRequest,
        *,
        executor: HandoffExecutor | None = None,
    ) -> ExecutionOutcome:
        """Invoke a discovered control-handoff command, or report unsupported.

        No native handoff action is fabricated here. If the platform has not
        registered an executor/action, the caller must leave OGAS ownership in
        place and report a pending unsupported handoff.
        """

        if request.assign_to != "human_ai":
            raise MilitaryError("only human_ai handoff is accepted by this adapter")
        if executor is None:
            return ExecutionOutcome(
                status="unsupported",
                error="no discovered human_ai control-handoff executor/action is registered",
            )
        try:
            result = executor(request)
        except SessionWriteDenied as error:
            raise AuthorityError(
                f"session write denied before handoff dispatch: {error}"
            ) from error
        except Exception as error:  # noqa: BLE001 - uncertain side effect
            return ExecutionOutcome(
                status="unknown",
                error=f"{type(error).__name__}: {error}",
            )
        return normalize_execution_result(result)


def normalize_execution_result(result: Any) -> ExecutionOutcome:
    raw_status: str | None = None
    evidence: dict[str, Any] = {}
    error: str | None = None
    if isinstance(result, bool):
        return ExecutionOutcome("accepted" if result else "failed", str(result))
    if isinstance(result, Mapping):
        raw_status = (
            str(result.get("status") or result.get("outcome") or "").strip().lower()
        )
        evidence = dict(result.get("evidence") or {})
        error = str(result.get("error") or "") or None
    else:
        raw_status = str(getattr(result, "status", "") or "").strip().lower() or None
        raw_evidence = getattr(result, "evidence", None)
        if isinstance(raw_evidence, Mapping):
            evidence = dict(raw_evidence)
        error = str(getattr(result, "error", "") or "") or None
    if raw_status is None:
        return ExecutionOutcome(
            "unknown", None, evidence, "execution result has no status"
        )
    if raw_status in {
        "confirmed_by_packet",
        "confirmed_by_save",
        "accepted",
        "submitted",
    }:
        status = "accepted"
    elif raw_status in {"provisional_pending_save", "pending", "accepted_pending"}:
        status = "accepted_pending"
    elif raw_status in {"rejected", "denied"}:
        status = "rejected"
    elif raw_status == "cancelled":
        status = "cancelled"
    elif raw_status in {"failed", "error"}:
        status = "failed"
    elif raw_status in {"unknown", "timeout"}:
        status = "unknown"
    else:
        status = "unknown"
    if str(raw_status) == "confirmed" and not error:
        status = "accepted"
    evidence = {
        **evidence,
        "accepted_not_arrival": status in {"accepted", "accepted_pending"},
    }
    return ExecutionOutcome(status, raw_status, evidence, error)
