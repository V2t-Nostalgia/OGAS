"""Semantic execution broker and backend contract.

The broker owns validation, permission checks, stale-snapshot guards,
process-local idempotency, side-effect serialization and result normalization.
Backends own transport/runtime resolution and machine evidence.
"""

from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Annotated, Any, Literal, Protocol, get_args, get_origin, runtime_checkable

from pydantic import (
    ConfigDict,
    Field,
    SerializeAsAny,
    create_model,
    field_validator,
    model_validator,
    model_serializer,
)

from iag.core.contracts import (
    ExecutionResult,
    ExecutionStatus,
    FrozenContract,
    MessageKind,
)
from iag.stellaris.execution.action_registry import (
    ActionRegistry,
    ActionRisk,
    ActionSpec,
    BackendId,
    BackendVerification,
    ResearchTarget,
    SemanticTarget,
    VerificationState,
    builtin_action_registry,
)
from iag.stellaris.execution.native_runtime import (
    NativeRuntimeClient,
    NativeRuntimeError,
    NativeRuntimeManifest,
    NativeRuntimeOutcome,
    NativeRuntimeParameter,
    NativeRuntimeTool,
)
from iag.stellaris.execution.session_proxy_controller import (
    SessionProxyController,
    SessionProxyError,
)

_SIDE_EFFECT_LOCK = threading.RLock()
_IDEMPOTENCY_LIMIT = 2048
# TODO(native-runtime): move request fingerprints and terminal/indeterminate
# results into the campaign ledger before claiming restart-safe exactly-once.
_COMPLETED_REQUESTS: OrderedDict[str, tuple[str, ExecutionResult]] = OrderedDict()
_COMPLETED_SEQUENCES: OrderedDict[str, tuple[str, ExecutionSequenceResult]] = (
    OrderedDict()
)


class ExecutionBrokerError(RuntimeError):
    """A public execution contract or dispatch invariant was violated."""


class ReadOnlyPlanningDenied(ExecutionBrokerError):
    """The session may plan from saves but cannot use live game services."""

    code = "read_only_planning"

    def __init__(self):
        super().__init__("Read-only planning mode: live game access and execution are disabled.")


class IdempotencyConflict(ExecutionBrokerError):
    """A request id was reused for a different semantic action."""


class SourceSnapshot(FrozenContract):
    """Stable save or explicit native-state fixture used to validate an action."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    campaign_id: str = Field(min_length=1, max_length=96)
    revision: int = Field(ge=0)
    save_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    game_date: str | None = Field(default=None, max_length=40)
    source_kind: Literal["save", "native_state"] = "save"
    native_state_sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    world_identity: int | None = Field(default=None, gt=0)
    runtime_instance_id: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_source_identity(self) -> SourceSnapshot:
        if self.source_kind=="save" and self.save_sha256 is None:
            raise ValueError("Save-backed actions require the real save digest.")
        if self.source_kind=="native_state" and (self.save_sha256 is not None or not self.native_state_sha256
                or not self.world_identity or not self.runtime_instance_id):
            raise ValueError("Native-state actions require their own digest/world/runtime, not a purported save.")
        return self


class ExecutionAuthority(FrozenContract):
    """Player-derived authority facts; never populated from model text."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    application_id: str = Field(min_length=1, max_length=96)
    execution_authorized: bool
    granted_action_types: tuple[str, ...]
    allowed_risk_classes: tuple[ActionRisk, ...]
    actor_country_id: int | None = Field(default=None, ge=0)
    permission_revision: int = Field(default=0, ge=0)


class CandidateIdentity(FrozenContract):
    """Binds an Application candidate to the exact semantic target selected."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    candidate_id: str = Field(min_length=1, max_length=200)
    target_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @classmethod
    def for_target(
        cls,
        candidate_id: str,
        target: SemanticTarget,
    ) -> CandidateIdentity:
        return cls(
            candidate_id=candidate_id,
            target_sha256=semantic_target_fingerprint(target),
        )


def semantic_target_fingerprint(target: SemanticTarget) -> str:
    """Return a stable identity without exposing a backend representation."""

    encoded = json.dumps(
        target.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


class PreparedAction(FrozenContract):
    """A candidate-backed semantic action ready for deterministic dispatch."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        arbitrary_types_allowed=True,
    )

    schema_version: Literal["iag.prepared_action.v1"] = "iag.prepared_action.v1"
    request_id: str = Field(min_length=1, max_length=96)
    action_intent_id: str = Field(min_length=1, max_length=200)
    application_id: str = Field(min_length=1, max_length=96)
    action_type: str = Field(min_length=1, max_length=64)
    action_version: int = Field(default=1, ge=1)
    target: SerializeAsAny[SemanticTarget]
    candidate: CandidateIdentity
    source_snapshot: SourceSnapshot
    authority: ExecutionAuthority

    @field_validator("target", mode="before")
    @classmethod
    def require_typed_target(cls, value: object) -> object:
        if not isinstance(value, SemanticTarget):
            raise TypeError("PreparedAction.target must be a SemanticTarget instance.")
        return value

    @model_validator(mode="after")
    def validate_bindings(self) -> PreparedAction:
        if self.authority.application_id != self.application_id:
            raise ValueError("Authority belongs to a different Application.")
        if self.candidate.target_sha256 != semantic_target_fingerprint(self.target):
            raise ValueError("Candidate identity does not match the semantic target.")
        return self


class OrderedActionSequence(FrozenContract):
    """Ordered, lock-held actions; this does not promise rollback or atomicity."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        arbitrary_types_allowed=True,
    )

    schema_version: Literal["iag.ordered_action_sequence.v1"] = (
        "iag.ordered_action_sequence.v1"
    )
    request_id: str = Field(min_length=1, max_length=96)
    actions: tuple[PreparedAction, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_shared_context(self) -> OrderedActionSequence:
        first = self.actions[0]
        request_ids = {action.request_id for action in self.actions}
        if len(request_ids) != len(self.actions):
            raise ValueError("Ordered sequence step request ids must be unique.")
        for action in self.actions[1:]:
            if action.application_id != first.application_id:
                raise ValueError("Ordered sequence cannot cross Applications.")
            if action.source_snapshot != first.source_snapshot:
                raise ValueError("Ordered sequence must use one source snapshot.")
            if action.authority != first.authority:
                raise ValueError("Ordered sequence must use one authority context.")
        return self


class BackendExecutionResult(FrozenContract):
    """Normalized evidence returned by one execution backend."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    backend_id: BackendId
    status: ExecutionStatus
    evidence: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None


class BackendSequenceResult(FrozenContract):
    """Attempted prefix of an ordered backend sequence."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    backend_id: BackendId
    requested_steps: int = Field(ge=1)
    results: tuple[BackendExecutionResult, ...]
    error: str | None = None


class ExecutionSequenceResult(FrozenContract):
    """Public result for a non-transactional ordered sequence."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.execution_sequence_result.v1"] = (
        "iag.execution_sequence_result.v1"
    )
    request_id: str
    status: ExecutionStatus
    requested_steps: int = Field(ge=1)
    attempted_steps: int = Field(ge=0)
    results: tuple[ExecutionResult, ...]
    error: str | None = None


class ExecutionToolParameter(FrozenContract):
    """Backend-neutral parameter metadata visible to an Application."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    name: str
    parameter_type: Literal["uint32", "uint64", "int32", "int64", "string", "boolean", "native_text", "uint32_array", "string_array", "definition_keys", "number", "object"]
    required: bool
    description: str
    minimum: int | None = None
    maximum: int | None = None
    maximum_length: int | None = None
    maximum_items: int | None = None
    object_schema: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def preserve_scalar_descriptor_encoding(self, handler):
        result = handler(self)
        if self.object_schema is None:
            result.pop("object_schema", None)
        return result


class ExecutionToolDescriptor(FrozenContract):
    """A discovered semantic tool and its default Application assignment."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    action_type: str
    action_version: int = Field(ge=1)
    semantic_capability: str
    application_id: str
    description: str
    risk_class: ActionRisk
    verification_state: VerificationState
    backend_id: BackendId
    parameters: tuple[ExecutionToolParameter, ...]
    execution_ready: bool
    candidate_ids: tuple[str, ...] = ()
    verification_scope: str = "implementation"
    candidate_validation_required: bool = False
    execution_observed: bool = False
    limitations: tuple[str, ...] = ()


class BrokerCapabilities(FrozenContract):
    """Semantic capabilities currently dispatchable through registered backends."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.execution_capabilities.v1"] = (
        "iag.execution_capabilities.v1"
    )
    capabilities: tuple[str, ...]
    backend_ids: tuple[BackendId, ...]
    tools: tuple[ExecutionToolDescriptor, ...] = ()


@runtime_checkable
class ExecutionBackend(Protocol):
    """Contract implemented by session proxy and native runtime."""

    backend_id: BackendId

    def capabilities(self) -> tuple[str, ...]: ...

    def supports(self, spec: ActionSpec) -> bool: ...

    def execute(self, action: PreparedAction) -> BackendExecutionResult: ...

    def execute_ordered_sequence(
        self,
        sequence: OrderedActionSequence,
    ) -> BackendSequenceResult: ...


SnapshotValidator = Callable[[SourceSnapshot], None]
CandidateValidator = Callable[[PreparedAction], None]
AuditSink = Callable[[ExecutionResult], None]


def _proxy_status(raw: Mapping[str, Any]) -> ExecutionStatus:
    outcome = str(raw.get("outcome") or "").strip().lower()
    if outcome == "confirmed":
        return "confirmed_by_packet"
    if outcome in {"rejected", "denied"}:
        return "rejected"
    if outcome == "cancelled":
        return "cancelled"
    return "failed"


class SessionProxyBackend:
    """Adapter around the existing verified SessionProxyController."""

    backend_id = BackendId.SESSION_PROXY

    def __init__(
        self,
        config: Mapping[str, Any],
        *,
        controller_factory: Callable[[dict[str, Any]], SessionProxyController] = (
            SessionProxyController
        ),
    ) -> None:
        self._config = dict(config)
        self._controller_factory = controller_factory

    def capabilities(self) -> tuple[str, ...]:
        return (
            "stellaris.execution.v1",
            "stellaris.action.start_research.v1",
            "stellaris.action.stop_research.v1",
        )

    def supports(self, spec: ActionSpec) -> bool:
        return (
            spec.action_type in {"start_research", "stop_research"}
            and self.backend_id in spec.broker_enabled_backends
        )

    @staticmethod
    def _target(action: PreparedAction) -> dict[str, Any]:
        if action.action_type not in {"start_research", "stop_research"}:
            raise ExecutionBrokerError(
                f"SessionProxyBackend has no semantic resolver for "
                f"{action.action_type!r}."
            )
        target = action.target
        if not isinstance(target, ResearchTarget):
            raise ExecutionBrokerError("Research action has a non-research target.")
        actor_country_id = action.authority.actor_country_id
        if actor_country_id is None:
            raise ExecutionBrokerError(
                "Research proxy resolution requires an authority country id."
            )
        return {
            "context_822c": actor_country_id,
            "technology_id": target.technology_id,
        }

    def _normalize(self, raw: Mapping[str, Any]) -> BackendExecutionResult:
        error = str(raw.get("error") or "").strip() or None
        return BackendExecutionResult(
            backend_id=self.backend_id,
            status=_proxy_status(raw),
            evidence={"raw_session_proxy_result": dict(raw)},
            error=error,
        )

    def execute(self, action: PreparedAction) -> BackendExecutionResult:
        controller = self._controller_factory(dict(self._config))
        try:
            raw = controller.arm_and_wait(
                action=action.action_type,
                target=self._target(action),
                request_id=action.request_id,
            )
        except SessionProxyError as error:
            return BackendExecutionResult(
                backend_id=self.backend_id,
                status="failed",
                evidence={},
                error=str(error),
            )
        return self._normalize(raw)

    def execute_ordered_sequence(
        self,
        sequence: OrderedActionSequence,
    ) -> BackendSequenceResult:
        controller = self._controller_factory(dict(self._config))
        steps = [
            {"action": action.action_type, "target": self._target(action)}
            for action in sequence.actions
        ]
        try:
            raw = controller.arm_sequence_and_wait(
                steps=steps,
                request_id=sequence.request_id,
            )
        except SessionProxyError as error:
            return BackendSequenceResult(
                backend_id=self.backend_id,
                requested_steps=len(sequence.actions),
                results=(),
                error=str(error),
            )
        raw_results = raw.get("results")
        if not isinstance(raw_results, list):
            raw_results = []
        results = tuple(
            self._normalize(item) for item in raw_results if isinstance(item, Mapping)
        )
        error = None
        if not results and str(raw.get("outcome") or "") != "confirmed":
            error = str(raw.get("error") or "Session proxy sequence failed.")
        return BackendSequenceResult(
            backend_id=self.backend_id,
            requested_steps=len(sequence.actions),
            results=results,
            error=error,
        )


class NativeRuntimeBackend:
    """Adapter for self-described commands in a platform-native game runtime."""

    backend_id = BackendId.NATIVE_RUNTIME

    def __init__(
        self,
        config: Mapping[str, Any],
        *,
        client_factory: Callable[..., NativeRuntimeClient] = NativeRuntimeClient,
        capabilities=None,
    ) -> None:
        self._enabled = bool(config.get("native_runtime_enabled", False))
        self.durable_store = getattr(capabilities, "store", None)
        self._execute_compiled_candidate = getattr(capabilities, "execute_compiled_candidate", None)
        endpoint = config.get("native_runtime_endpoint") or config.get(
            "native_runtime_socket_path"
        )
        timeout = float(config.get("native_runtime_timeout_seconds") or 20.0)
        # The runtime is only ever loaded by the loader's `launch` (early load, before the
        # main menu); OGAS never loads it into a running game.
        self._client = client_factory(endpoint, timeout_seconds=timeout)
        if capabilities is not None:
            self._client.configure_capabilities(capabilities)

    def _available(self) -> bool:
        if not self._enabled:
            return False
        return self._client.available()

    def manifest(self, *, refresh: bool = False) -> NativeRuntimeManifest:
        if not self._available():
            raise NativeRuntimeError("Native runtime is unavailable.")
        return self._client.describe_tools(refresh=refresh)

    def capabilities(self, *, manifest: NativeRuntimeManifest | None = None) -> tuple[str, ...]:
        base = {
            "stellaris.execution.v1",
            "stellaris.execution.native_runtime.v1",
        }
        try:
            base.update(tool.semantic_capability for tool in (manifest or self.manifest()).tools)
        except NativeRuntimeError:
            pass
        return tuple(sorted(base))

    @staticmethod
    def _parameter_compatible(
        parameter: NativeRuntimeParameter,
        spec: ActionSpec,
    ) -> bool:
        field = spec.target_model.model_fields.get(parameter.name)
        if field is None:
            return False
        if parameter.parameter_type == "object":
            from .ship_design_integration_t378_targets import (
                CompleteBlueprintT378, object_schema, CREATE, UPDATE,
            )
            return (spec.action_type in {CREATE, UPDATE} and parameter.name == "blueprint"
                    and field.annotation is CompleteBlueprintT378
                    and parameter.object_schema == object_schema())
        expected = {
            "uint32": int,
            "uint64": int,
            "int32": int,
            "int64": int,
            "string": str,
            "native_text": str,
            "boolean": bool,
            "uint32_array": list,
            "string_array": list,
            "definition_keys": list,
            "number": float,
        }[parameter.parameter_type]
        annotation = field.annotation
        while get_origin(annotation) is Annotated:
            annotation = get_args(annotation)[0]
        # Legacy semantic models keep optional guard fields. A transport may
        # require their concrete value; compatibility uses the non-null type.
        # Target validation and the exact server-issued candidate remain binding.
        arguments = get_args(annotation)
        if type(None) in arguments:
            present = tuple(value for value in arguments if value is not type(None))
            if len(present) == 1:
                annotation = present[0]
        while get_origin(annotation) is Annotated:
            annotation = get_args(annotation)[0]
        if annotation is expected:
            return True
        if expected is list and get_origin(annotation) in {list, tuple}:
            arguments = get_args(annotation)
            if get_origin(annotation) is tuple:
                if len(arguments) != 2 or arguments[1] is not Ellipsis:
                    return False
                arguments = arguments[:1]
            if len(arguments) != 1:
                return False
            item = arguments[0]
            item_type = str if parameter.parameter_type in ("string_array", "definition_keys") else int
            return item is item_type or (get_origin(item) is Annotated and get_args(item)[0] is item_type)
        if get_origin(annotation) is Literal:
            values = get_args(annotation)
            return bool(values) and all(type(value) is expected for value in values)
        return False

    def _tool_for(self, spec: ActionSpec, *, manifest: NativeRuntimeManifest | None = None) -> NativeRuntimeTool | None:
        try:
            tool = (manifest or self.manifest()).get(spec.action_type, spec.action_version)
        except (KeyError, NativeRuntimeError):
            return None
        if (not tool.execution_available or tool.verification_state not in {
                VerificationState.NATIVE_VALID.value, VerificationState.LIVE_VERIFIED.value}):
            return None
        if tool.risk_class != spec.risk_class.value:
            return None
        if any(
            not self._parameter_compatible(parameter, spec)
            for parameter in tool.parameters
        ):
            return None
        return tool

    def supports(self, spec: ActionSpec, *, manifest: NativeRuntimeManifest | None = None) -> bool:
        return (
            self.backend_id in spec.broker_enabled_backends
            and self._available()
            and self._tool_for(spec, manifest=manifest) is not None
        )

    def tool_descriptors(
        self,
        registry: ActionRegistry,
        *,
        manifest: NativeRuntimeManifest | None = None,
    ) -> tuple[ExecutionToolDescriptor, ...]:
        try:
            manifest = manifest or self.manifest()
            tools = manifest.tools
        except NativeRuntimeError:
            return ()
        result: list[ExecutionToolDescriptor] = []
        for tool in tools:
            try:
                spec = registry.get(tool.action_type, tool.action_version)
                ready = self.supports(spec, manifest=manifest)
            except KeyError:
                ready = False
            result.append(
                ExecutionToolDescriptor(
                    action_type=tool.action_type,
                    action_version=tool.action_version,
                    semantic_capability=tool.semantic_capability,
                    application_id=tool.application_id or "etc",
                    description=tool.description,
                    risk_class=ActionRisk(tool.risk_class),
                    verification_state=VerificationState(
                        tool.verification_state
                    ),
                    backend_id=self.backend_id,
                    parameters=tuple(
                        ExecutionToolParameter(
                            name=parameter.name,
                            parameter_type=parameter.parameter_type,
                            required=parameter.required,
                            description=parameter.description,
                            minimum=parameter.minimum,
                            maximum=parameter.maximum,
                            maximum_length=parameter.maximum_length,
                            maximum_items=parameter.maximum_items,
                            object_schema=parameter.object_schema,
                        )
                        for parameter in tool.parameters
                    ),
                    execution_ready=ready,
                    candidate_ids=tool.candidate_ids,
                    verification_scope=tool.verification_scope,
                    candidate_validation_required=tool.candidate_validation_required,
                    execution_observed=tool.execution_observed,
                    limitations=tool.limitations,
                )
            )
        return tuple(result)

    @staticmethod
    def _normalize(response: Any) -> BackendExecutionResult:
        phase = getattr(response, 'evidence', {}).get('capability_phase')
        by_save = getattr(response, 'evidence', {}).get('effect_observation_source') == 'save'
        if response.outcome == NativeRuntimeOutcome.CONFIRMED:
            status: ExecutionStatus = ("consumed_by_save" if phase == 'consumption_verified' and by_save else
                                       "execution_observed" if phase == 'execution_observed' else
                                       "confirmed_by_save" if by_save else "confirmed_by_packet")
            error = None
        elif response.outcome == NativeRuntimeOutcome.PENDING:
            status = "provisional_pending_save"
            error = response.detail
        elif response.outcome == NativeRuntimeOutcome.FAILED and by_save:
            # A save written after the Post shows a different state: the effect did not happen.
            status = "failed"
            error = response.detail
        elif response.outcome == NativeRuntimeOutcome.FAILED:
            # A generic native failure does not prove that Post was not reached.
            status = "provisional_pending_save"
            error = response.detail
        elif response.outcome in {
            NativeRuntimeOutcome.REJECTED,
            NativeRuntimeOutcome.CONFLICT,
        }:
            status = "rejected"
            error = response.detail
        else:
            status = "failed"
            error = response.detail
        return BackendExecutionResult(
            backend_id=BackendId.NATIVE_RUNTIME,
            status=status,
            evidence={
                "native_runtime_result": response.model_dump(mode="json"),
                "outcome_tier": (
                    'consumption_verified' if phase == 'consumption_verified' and by_save else
                    'dispatched' if phase == 'execution_observed' else
                    'effect_verified' if response.outcome == NativeRuntimeOutcome.CONFIRMED else
                    'rejected_before_post' if status == 'rejected' else
                    'accepted_unverified' if phase == 'accepted_unverified' else 'indeterminate'),
                "confirmation_kind": ('native_execution_dispatch'
                    if getattr(response, 'evidence', {}).get('capability_phase') == 'execution_observed'
                    else 'save_reconciliation' if by_save else 'native_runtime_postcondition'),
                **({"execution_outcome":"effect_refuted_by_save" if status == "failed" else "indeterminate",
                    "automatic_retry_permitted":False}
                   if response.outcome==NativeRuntimeOutcome.FAILED else {}),
                **getattr(response, "evidence", {}),
            },
            error=error,
        )

    def execute(self, action: PreparedAction, *, manifest: NativeRuntimeManifest | None = None) -> BackendExecutionResult:
        country_id = action.authority.actor_country_id
        if country_id is None:
            raise ExecutionBrokerError(
                "Native execution requires an authority country id."
            )
        try:
            tool = (manifest or self.manifest()).get(action.action_type, action.action_version)
            if tool.source == "sdk_recovered":
                response = self._client.execute_recovered(
                    request_id=action.request_id,action_type=action.action_type,country_id=country_id,
                    target=action.target.model_dump(mode="python"),candidate_id=action.candidate.candidate_id)
            else:
                response = self._execute_compiled_candidate(action) if self._execute_compiled_candidate else None
                if response is None:
                    response = self._client.execute(
                        request_id=action.request_id,
                        action_type=action.action_type,
                        action_version=action.action_version,
                        country_id=country_id,
                        target=action.target.model_dump(mode="python"),
                    )
        except NativeRuntimeError as error:
            return BackendExecutionResult(
                backend_id=self.backend_id,
                status="provisional_pending_save",
                evidence={"execution_outcome":"indeterminate", "automatic_retry_permitted":False},
                error=str(error),
            )
        return self._normalize(response)

    def execute_ordered_sequence(
        self,
        sequence: OrderedActionSequence,
    ) -> BackendSequenceResult:
        if len(sequence.actions) != 1:
            return BackendSequenceResult(
                backend_id=self.backend_id,
                requested_steps=len(sequence.actions),
                results=(),
                error=(
                    "Native runtime actions do not claim multi-step sequence support."
                ),
            )
        return BackendSequenceResult(
            backend_id=self.backend_id,
            requested_steps=1,
            results=(self.execute(sequence.actions[0]),),
        )


class ExecutionBroker:
    """Validate and serialize semantic actions across pluggable backends."""

    def __init__(
        self,
        *,
        registry: ActionRegistry | None = None,
        backends: tuple[ExecutionBackend, ...],
        application_action_types: Mapping[str, frozenset[str]],
        snapshot_validator: SnapshotValidator,
        candidate_validator: CandidateValidator,
        audit_sink: AuditSink | None = None,
        read_only_planning: bool = False,
    ) -> None:
        self.registry = registry or builtin_action_registry()
        self._read_only_planning = read_only_planning
        self.backends = () if read_only_planning else backends
        self.application_action_types = {
            key: frozenset(value) for key, value in application_action_types.items()
        }
        self.snapshot_validator = snapshot_validator
        self.candidate_validator = candidate_validator
        self.audit_sink = audit_sink

    def _native_manifests(self) -> dict[NativeRuntimeBackend, NativeRuntimeManifest | None]:
        # One description snapshot per query, never a cache across calls or a
        # substitute for the fresh invocation/IsValid checks during execution.
        native_manifests: dict[NativeRuntimeBackend, NativeRuntimeManifest | None] = {}
        for backend in self.backends:
            if isinstance(backend, NativeRuntimeBackend):
                try:
                    native_manifests[backend] = backend.manifest()
                except NativeRuntimeError:
                    native_manifests[backend] = None
        self.refresh_native_capabilities(_manifests=native_manifests)
        return native_manifests

    def capabilities(self) -> BrokerCapabilities:
        native_manifests = self._native_manifests()
        capabilities = {"stellaris.execution.v1"}
        backend_ids: set[BackendId] = set()
        tools: dict[
            tuple[str, int, BackendId], ExecutionToolDescriptor
        ] = {}
        for spec in self.registry.all():
            for backend in self.backends:
                if backend.backend_id not in spec.broker_enabled_backends:
                    continue
                if isinstance(backend, NativeRuntimeBackend):
                    manifest = native_manifests[backend]
                    supported = manifest is not None and backend.supports(spec, manifest=manifest)
                else:
                    supported = backend.supports(spec)
                if supported:
                    capabilities.add(spec.semantic_capability)
                    if backend.backend_id not in backend_ids:
                        capabilities.update(
                            backend.capabilities(manifest=manifest)
                            if isinstance(backend, NativeRuntimeBackend)
                            else backend.capabilities()
                        )
                    backend_ids.add(backend.backend_id)
        for backend in self.backends:
            if isinstance(backend, NativeRuntimeBackend):
                manifest = native_manifests[backend]
                if manifest is None:
                    continue
                for tool in backend.tool_descriptors(self.registry, manifest=manifest):
                    key = (
                        tool.action_type,
                        tool.action_version,
                        tool.backend_id,
                    )
                    tools[key] = tool
        return BrokerCapabilities(
            capabilities=tuple(sorted(capabilities)),
            backend_ids=tuple(sorted(backend_ids, key=str)),
            tools=tuple(tools[key] for key in sorted(tools, key=str)),
        )

    def refresh_native_capabilities(
        self,
        *,
        _manifests: Mapping[NativeRuntimeBackend, NativeRuntimeManifest | None] | None = None,
    ) -> None:
        """Expose newly evidenced candidates without rebuilding the Broker."""
        for backend in self.backends:
            if not isinstance(backend, NativeRuntimeBackend):
                continue
            try:
                manifest = backend.manifest() if _manifests is None else _manifests[backend]
            except NativeRuntimeError:
                continue
            if manifest is None:
                continue
            assignments = {key:set(value) for key,value in self.application_action_types.items()}
            _merge_runtime_assignments(self.registry, assignments, manifest)
            self.registry = _native_registry_overlay(self.registry, manifest)
            self.application_action_types = {key:frozenset(value) for key,value in assignments.items()}

    @staticmethod
    def _fingerprint(action: PreparedAction) -> str:
        encoded = json.dumps(
            action.model_dump(mode="json", exclude_none=False),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _execution_fingerprint(self, action):
        scope = getattr(self, "execution_scope", None)
        if scope is None or scope.kind == "local_player":
            return self._fingerprint(action)
        if (scope.identity.country_id != action.authority.actor_country_id
                or scope.campaign_id != action.source_snapshot.campaign_id
                or scope.identity.world_identity != action.source_snapshot.world_identity):
            raise ValueError("Execution scope and action identity differ")
        from .execution_scope import MANAGED_ACTIONS
        if action.action_type not in MANAGED_ACTIONS:
            raise ValueError("Managed action is not migrated")
        envelope = {"schema_version": "ogas.scoped_action.v1",
            "execution_scope": scope.model_dump(mode="json"), "action": action.model_dump(mode="json")}
        return hashlib.sha256(json.dumps(envelope, ensure_ascii=False, sort_keys=True,
            separators=(",", ":")).encode()).hexdigest()

    @staticmethod
    def _sequence_fingerprint(sequence: OrderedActionSequence) -> str:
        encoded = json.dumps(
            sequence.model_dump(mode="json", exclude_none=False),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def _result(
        self,
        action: PreparedAction,
        status: ExecutionStatus,
        *,
        evidence: Mapping[str, Any] | None = None,
        error: str | None = None,
    ) -> ExecutionResult:
        detail = dict(evidence or {})
        detail.update(
            {
                "action_type": action.action_type,
                "action_version": action.action_version,
                "candidate_id": action.candidate.candidate_id,
            }
        )
        if error:
            detail["error"] = error
        result = ExecutionResult(
            message_id=f"execution:{action.request_id}",
            kind=MessageKind.EXECUTION_RESULT,
            campaign_id=action.source_snapshot.campaign_id,
            application_id=action.application_id,
            created_at=datetime.now(UTC),
            source_revision=action.source_snapshot.revision,
            action_intent_id=action.action_intent_id,
            status=status,
            run_id=action.request_id,
            outcome_tier=detail.get('backend_evidence', {}).get('outcome_tier') or detail.get('outcome_tier'),
            evidence=detail,
            summary_zh=error or "",
        )
        if self.audit_sink is not None:
            try:
                self.audit_sink(result)
            except Exception as audit_error:  # noqa: BLE001 - preserve execution truth
                result = result.model_copy(
                    update={
                        "evidence": {
                            **result.evidence,
                            "audit_sink_error": str(audit_error),
                        }
                    }
                )
        return result

    def _validate_action(self, action: PreparedAction) -> ActionSpec:
        try:
            spec = self.registry.get(action.action_type, action.action_version)
        except KeyError as error:
            raise ExecutionBrokerError(str(error)) from error
        try:
            # Generated schemas are reconstructed after restart; validate their
            # exact values against the current schema, not Python class identity.
            spec.validate_target(action.target.model_dump(mode='python'))
        except (TypeError, ValueError) as error:
            raise ExecutionBrokerError(
                f"Invalid target for {action.action_type}.v{action.action_version}: "
                f"{error}"
            ) from error
        allowed = self.application_action_types.get(action.application_id, frozenset())
        if action.action_type not in allowed:
            raise ExecutionBrokerError(
                f"Application {action.application_id!r} may not use "
                f"{action.action_type!r}."
            )
        if not action.authority.execution_authorized:
            raise ExecutionBrokerError("Player authority does not permit execution.")
        if action.action_type not in action.authority.granted_action_types:
            raise ExecutionBrokerError("Action is outside the current authority grant.")
        if spec.risk_class not in action.authority.allowed_risk_classes:
            raise ExecutionBrokerError(
                f"Authority does not permit risk class {spec.risk_class.value!r}."
            )
        self.snapshot_validator(action.source_snapshot)
        self.candidate_validator(action)
        return spec

    def _select_backend(
        self, specifications: tuple[ActionSpec, ...],
        manifests: Mapping[NativeRuntimeBackend, NativeRuntimeManifest | None],
    ) -> tuple[ExecutionBackend, NativeRuntimeManifest | None]:
        # Selection, durable reservation and dispatch use one description of
        # the command. The next submission obtains its own manifest.
        for backend in self.backends:
            if not all(backend.backend_id in spec.broker_enabled_backends for spec in specifications):
                continue
            if isinstance(backend, NativeRuntimeBackend):
                manifest = manifests[backend]
                if manifest is not None and all(backend.supports(spec, manifest=manifest) for spec in specifications):
                    return backend, manifest
            elif all(backend.supports(spec) for spec in specifications):
                return backend, None
        capabilities = ", ".join(spec.semantic_capability for spec in specifications)
        raise ExecutionBrokerError(f"No available backend supports the requested action set: {capabilities}.")

    def execute(self, action: PreparedAction) -> ExecutionResult:
        """Execute once; repeating an identical request id returns cached truth."""

        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        fingerprint = self._execution_fingerprint(action)
        scope = getattr(self, "execution_scope", None)
        cache_key = scope.request_key(action.request_id) if scope is not None else action.request_id
        with _SIDE_EFFECT_LOCK:
            for backend in self.backends:
                store = getattr(backend, 'durable_store', None)
                if store is None:
                    continue
                try:
                    found, saved = store.broker_result(action.request_id, fingerprint)
                except ValueError as error:
                    raise IdempotencyConflict(str(error)) from error
                if found:
                    return self._native_receipt(action, store, saved)
            if cache_key in _COMPLETED_SEQUENCES:
                raise IdempotencyConflict(
                    f"request_id {action.request_id!r} was already used by an "
                    "ordered sequence."
                )
            cached = _COMPLETED_REQUESTS.get(cache_key)
            if cached is not None:
                if cached[0] != fingerprint:
                    raise IdempotencyConflict(
                        f"request_id {action.request_id!r} was reused with a "
                        "different semantic payload."
                    )
                _COMPLETED_REQUESTS.move_to_end(cache_key)
                return cached[1]
            try:
                manifests = self._native_manifests()
                backend, manifest = self._select_backend((self._validate_action(action),), manifests)
            except Exception as error:  # noqa: BLE001 - rejected pre-dispatch
                result = self._result(action, "rejected", error=str(error),
                    evidence={'outcome_tier': 'rejected_before_post'})
            else:
                durable = getattr(backend, 'durable_store', None)
                if durable is not None:
                    try:
                        tool = (manifest or backend.manifest()).get(action.action_type, action.action_version)
                        reserved = durable.reserve_broker(action.request_id, fingerprint,
                            candidate_id=action.candidate.candidate_id, source=tool.source)
                    except ValueError as error:
                        raise IdempotencyConflict(str(error)) from error
                    if not reserved:
                        return self._result(action, 'provisional_pending_save',
                            error='Concurrent durable Broker reservation; no replay',
                            evidence={'execution_outcome': 'indeterminate', 'automatic_retry_permitted': False})
                try:
                    backend_result = (backend.execute(action, manifest=manifest) if manifest is not None
                                      else backend.execute(action))
                except Exception as error:  # noqa: BLE001 - uncertain backend failure
                    result = self._result(action, "provisional_pending_save", error=str(error),
                        evidence={"execution_outcome":"indeterminate","automatic_retry_permitted":False})
                else:
                    result = self._result(
                        action,
                        backend_result.status,
                        evidence={
                            "backend_id": backend_result.backend_id.value,
                            "backend_evidence": backend_result.evidence,
                        },
                        error=backend_result.error,
                    )
                if durable is not None:
                    durable.finish_broker(action.request_id, fingerprint, result.model_dump(mode='json'))
                    # The saved Broker result is a dispatch-time snapshot only.
                    result = self._native_receipt(action, durable, result.model_dump(mode='json'))
            _COMPLETED_REQUESTS[cache_key] = (fingerprint, result)
            _COMPLETED_REQUESTS.move_to_end(cache_key)
            while len(_COMPLETED_REQUESTS) > _IDEMPOTENCY_LIMIT:
                _COMPLETED_REQUESTS.popitem(last=False)
            return result

    def _native_receipt(self, action, store, snapshot):
        """Read Store truth only: never enter a backend, validate, pause or Post."""
        receipt = store.native_request_receipt(action.request_id)
        if receipt is None:
            return self._result(action, 'rejected', error='not_submitted',
                evidence={'outcome_tier': 'rejected_before_post', 'reason': 'not_submitted',
                          'automatic_retry_permitted': False})
        phase, response = receipt['phase'], receipt['response']
        if phase == 'direct_native_or_legacy_snapshot' and snapshot:
            # Direct compiled Actions do not enter the recovered Provider's
            # reserve-before-Post lane. Their legacy result is a snapshot, not
            # proof that an absent recovered-request row means no Post.
            result = ExecutionResult.model_validate(snapshot)
            if result.outcome_tier is None:
                phase = result.evidence.get('backend_evidence', {}).get('capability_phase')
                tier = ('dispatched' if phase == 'execution_observed' else
                        'effect_verified' if result.status in {'confirmed_by_packet', 'confirmed_by_save'} else
                        'rejected_before_post' if result.status == 'rejected' else 'indeterminate')
                result = result.model_copy(update={'outcome_tier': tier,
                    'status': 'execution_observed' if tier == 'dispatched' else result.status})
            return result
        if response is None:
            return self._result(action, 'provisional_pending_save',
                evidence={'outcome_tier': 'indeterminate', 'capability_phase': phase,
                          'automatic_retry_permitted': False})
        normalized = NativeRuntimeBackend._normalize(response)
        result = self._result(action, normalized.status, error=normalized.error,
            evidence={'backend_id': BackendId.NATIVE_RUNTIME.value,
                      'backend_evidence': normalized.evidence, 'receipt_source': 'native_request_row'})
        if snapshot and snapshot.get('created_at'):
            result = result.model_copy(update={'created_at': ExecutionResult.model_validate(snapshot).created_at})
        return result

    def execute_sequence(
        self,
        sequence: OrderedActionSequence,
    ) -> ExecutionSequenceResult:
        """Execute an ordered prefix under one lock, without rollback semantics."""

        if self._read_only_planning:
            raise ReadOnlyPlanningDenied()
        fingerprint = self._sequence_fingerprint(sequence)
        with _SIDE_EFFECT_LOCK:
            if sequence.request_id in _COMPLETED_REQUESTS:
                raise IdempotencyConflict(
                    f"sequence request_id {sequence.request_id!r} was already "
                    "used by a single action."
                )
            cached = _COMPLETED_SEQUENCES.get(sequence.request_id)
            if cached is not None:
                if cached[0] != fingerprint:
                    raise IdempotencyConflict(
                        f"sequence request_id {sequence.request_id!r} was reused "
                        "with a different semantic payload."
                    )
                _COMPLETED_SEQUENCES.move_to_end(sequence.request_id)
                return cached[1]
            for action in sequence.actions:
                if (
                    action.request_id in _COMPLETED_REQUESTS
                    or action.request_id in _COMPLETED_SEQUENCES
                ):
                    raise IdempotencyConflict(
                        f"sequence step request_id {action.request_id!r} was "
                        "already completed outside this sequence."
                    )
            try:
                manifests = self._native_manifests()
                specifications = tuple(
                    self._validate_action(action) for action in sequence.actions
                )
                backend, _ = self._select_backend(specifications, manifests)
            except Exception as caught:  # noqa: BLE001 - rejected pre-dispatch
                public_results = []
                status = "rejected"
                error = str(caught)
            else:
                try:
                    backend_result = backend.execute_ordered_sequence(sequence)
                except Exception as caught:  # noqa: BLE001 - uncertain backend failure
                    public_results = []
                    status = "failed"
                    error = str(caught)
                else:
                    public_results = []
                    for action, item in zip(
                        sequence.actions,
                        backend_result.results,
                        strict=False,
                    ):
                        public = self._result(
                            action,
                            item.status,
                            evidence={
                                "backend_id": item.backend_id.value,
                                "backend_evidence": item.evidence,
                                "ordered_sequence_id": sequence.request_id,
                            },
                            error=item.error,
                        )
                        public_results.append(public)
                        _COMPLETED_REQUESTS[action.request_id] = (
                            self._fingerprint(action),
                            public,
                        )
                    status = _sequence_status(
                        tuple(result.status for result in public_results),
                        len(sequence.actions),
                    )
                    error = next(
                        (
                            str(result.evidence.get("error"))
                            for result in public_results
                            if result.evidence.get("error")
                        ),
                        backend_result.error,
                    )
            result = ExecutionSequenceResult(
                request_id=sequence.request_id,
                status=status,
                requested_steps=len(sequence.actions),
                attempted_steps=len(public_results),
                results=tuple(public_results),
                error=error,
            )
            _COMPLETED_SEQUENCES[sequence.request_id] = (fingerprint, result)
            _COMPLETED_SEQUENCES.move_to_end(sequence.request_id)
            while len(_COMPLETED_SEQUENCES) > _IDEMPOTENCY_LIMIT:
                _COMPLETED_SEQUENCES.popitem(last=False)
            while len(_COMPLETED_REQUESTS) > _IDEMPOTENCY_LIMIT:
                _COMPLETED_REQUESTS.popitem(last=False)
            return result


def _sequence_status(
    statuses: tuple[ExecutionStatus, ...],
    requested_steps: int,
) -> ExecutionStatus:
    if len(statuses) != requested_steps:
        return "failed"
    if all(status == "confirmed_by_save" for status in statuses):
        return "confirmed_by_save"
    if all(
        status in {"confirmed_by_packet", "confirmed_by_save"} for status in statuses
    ):
        return "confirmed_by_packet"
    if any(status == "failed" for status in statuses):
        return "failed"
    if any(status == "rejected" for status in statuses):
        return "rejected"
    if any(status == "cancelled" for status in statuses):
        return "cancelled"
    return "provisional_pending_save"


def _runtime_target_model(tool: NativeRuntimeTool) -> type[SemanticTarget]:
    """Create one strict target model from a trusted compiled tool descriptor."""

    fields: dict[str, tuple[Any, Any]] = {}
    python_types: dict[str, type[Any]] = {
        "uint32": int,
        "uint64": int,
        "int32": int,
        "int64": int,
        "string": str,
        "native_text": str,
        "boolean": bool,
        "uint32_array": list[Annotated[int, Field(strict=True, ge=0, lt=0xFFFFFFFF)]],
        "string_array": list[Annotated[str, Field(strict=True, min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]],
        "definition_keys": list[Annotated[str, Field(strict=True, min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")]],
        "number": Annotated[float, Field(allow_inf_nan=False)],
    }
    for parameter in tool.parameters:
        if parameter.parameter_type == "object":
            from .ship_design_integration_t378_targets import CompleteBlueprintT378, object_schema
            if parameter.object_schema != object_schema():
                raise ValueError("Unsupported runtime object schema")
            annotation = CompleteBlueprintT378
        else:
            annotation = python_types[parameter.parameter_type]
        constraints: dict[str, Any] = {"description": parameter.description}
        if parameter.parameter_type in {"uint32", "uint64", "int32", "int64"}:
            constraints.update(
                ge=parameter.minimum,
                le=parameter.maximum,
            )
        elif parameter.parameter_type == "string":
            constraints.update(
                min_length=1,
                max_length=parameter.maximum_length,
            )
        elif parameter.parameter_type == "native_text":
            constraints.update(min_length=0, max_length=parameter.maximum_length)
        elif parameter.parameter_type in ("string_array", "definition_keys"):
            constraints.update(min_length=0, max_length=parameter.maximum_items)
        elif parameter.parameter_type == "uint32_array":
            constraints.update(min_length=1, max_length=parameter.maximum_items)
        if parameter.required:
            fields[parameter.name] = (annotation, Field(..., **constraints))
        else:
            fields[parameter.name] = (
                annotation | None,
                Field(default=None, **constraints),
            )
    class_name = "".join(part.capitalize() for part in tool.action_type.split("_"))
    return create_model(
        f"Runtime{class_name}TargetV{tool.action_version}",
        __base__=SemanticTarget,
        **fields,
    )


def _native_registry_overlay(
    registry: ActionRegistry,
    manifest: NativeRuntimeManifest,
) -> ActionRegistry:
    """Merge a trusted runtime catalog without replacing reviewed contracts."""

    specs: dict[tuple[str, int], ActionSpec] = {
        (item.action_type, item.action_version): item for item in registry.all()
    }
    for tool in manifest.tools:
        key = (tool.action_type, tool.action_version)
        existing = specs.get(key)
        if existing is None:
            state = VerificationState(tool.verification_state)
            specs[key] = ActionSpec(
                action_type=tool.action_type,
                action_version=tool.action_version,
                target_model=_runtime_target_model(tool),
                risk_class=ActionRisk(tool.risk_class),
                semantic_capability=tool.semantic_capability,
                supported_backends=(BackendId.NATIVE_RUNTIME,),
                broker_enabled_backends=(
                    (BackendId.NATIVE_RUNTIME,)
                    if state in {VerificationState.NATIVE_VALID, VerificationState.LIVE_VERIFIED}
                    else ()
                ),
                verification_state=state,
                backend_verification=(
                    BackendVerification(
                        backend_id=BackendId.NATIVE_RUNTIME,
                        verification_state=state,
                    ),
                ),
                migration_note=(
                    "Runtime-discovered semantic contract; defaults to the etc "
                    "Application until its final domain assignment is reviewed."
                ),
            )
            continue
        if existing.risk_class.value != tool.risk_class:
            # Conflicting metadata never weakens the reviewed upper contract.
            continue
        state = VerificationState(tool.verification_state)
        if BackendId.NATIVE_RUNTIME in existing.supported_backends:
            backend_verification = tuple(
                BackendVerification(
                    backend_id=item.backend_id,
                    verification_state=(
                        state
                        if item.backend_id == BackendId.NATIVE_RUNTIME
                        else item.verification_state
                    ),
                )
                for item in existing.backend_verification
            )
            verification_states = {
                item.verification_state for item in backend_verification
            }
            if VerificationState.LIVE_VERIFIED in verification_states:
                aggregate = VerificationState.LIVE_VERIFIED
            elif VerificationState.NATIVE_VALID in verification_states:
                aggregate = VerificationState.NATIVE_VALID
            elif (
                VerificationState.BUILD_VALIDATION_PENDING
                in verification_states
            ):
                aggregate = VerificationState.BUILD_VALIDATION_PENDING
            else:
                aggregate = VerificationState.PAIRED_CAPTURE
            enabled_backends = tuple(
                backend_id
                for backend_id in existing.broker_enabled_backends
                if backend_id != BackendId.NATIVE_RUNTIME
            )
            if state in {VerificationState.NATIVE_VALID, VerificationState.LIVE_VERIFIED}:
                enabled_backends = (*enabled_backends, BackendId.NATIVE_RUNTIME)
            specs[key] = existing.model_copy(
                update={
                    "broker_enabled_backends": enabled_backends,
                    "verification_state": aggregate,
                    "backend_verification": backend_verification,
                }
            )
            continue
        if (
            existing.verification_state == VerificationState.LIVE_VERIFIED
            or state == VerificationState.LIVE_VERIFIED
        ):
            aggregate = VerificationState.LIVE_VERIFIED
        elif VerificationState.NATIVE_VALID in {existing.verification_state, state}:
            aggregate = VerificationState.NATIVE_VALID
        elif (
            existing.verification_state
            == VerificationState.BUILD_VALIDATION_PENDING
            or state == VerificationState.BUILD_VALIDATION_PENDING
        ):
            aggregate = VerificationState.BUILD_VALIDATION_PENDING
        else:
            aggregate = VerificationState.PAIRED_CAPTURE
        specs[key] = existing.model_copy(
            update={
                "supported_backends": (
                    *existing.supported_backends,
                    BackendId.NATIVE_RUNTIME,
                ),
                "broker_enabled_backends": (
                    *existing.broker_enabled_backends,
                    *((BackendId.NATIVE_RUNTIME,) if state in {VerificationState.NATIVE_VALID, VerificationState.LIVE_VERIFIED} else ()),
                ),
                "verification_state": aggregate,
                "backend_verification": (
                    *existing.backend_verification,
                    BackendVerification(
                        backend_id=BackendId.NATIVE_RUNTIME,
                        verification_state=state,
                    ),
                ),
            }
        )
    return ActionRegistry(tuple(specs[key] for key in sorted(specs)))


def _merge_runtime_assignments(
    registry: ActionRegistry,
    assignments: dict[str, set[str]],
    manifest: NativeRuntimeManifest,
) -> None:
    """Stage new runtime tools without letting a backend rewrite reviewed owners."""

    reviewed = {
        (spec.action_type, spec.action_version) for spec in registry.all()
    }
    for tool in manifest.tools:
        owner = tool.application_id or "etc"
        key = (tool.action_type, tool.action_version)
        if key in reviewed:
            # Existing semantic actions are already assigned by Application
            # manifests. The runtime may describe the same owner, but cannot
            # grant that reviewed action to another Application.
            continue
        assignments.setdefault(owner, set()).add(tool.action_type)


def build_execution_broker(
    config: Mapping[str, Any],
    *,
    application_action_types: Mapping[str, frozenset[str]],
    snapshot_validator: SnapshotValidator,
    candidate_validator: CandidateValidator,
    audit_sink: AuditSink | None = None,
    native_capabilities=None,
) -> ExecutionBroker:
    """Build the configured platform Broker without exposing backend choice.

    Native runtime composition belongs here (or in a future
    platform composition root), never in an Application.
    """

    backends: list[ExecutionBackend] = []
    registry = builtin_action_registry()
    assignments = {
        key: set(value) for key, value in application_action_types.items()
    }
    assignments.setdefault("etc", set())
    if bool(config.get("native_runtime_enabled", False)):
        native = NativeRuntimeBackend(config, capabilities=native_capabilities)
        backends.append(native)
        try:
            manifest = native.manifest()
        except NativeRuntimeError:
            manifest = None
        if manifest is not None:
            _merge_runtime_assignments(registry, assignments, manifest)
            registry = _native_registry_overlay(registry, manifest)
    backends.append(SessionProxyBackend(config))
    return ExecutionBroker(
        registry=registry,
        backends=tuple(backends),
        application_action_types={
            key: frozenset(value) for key, value in assignments.items()
        },
        snapshot_validator=snapshot_validator,
        candidate_validator=candidate_validator,
        audit_sink=audit_sink,
    )
