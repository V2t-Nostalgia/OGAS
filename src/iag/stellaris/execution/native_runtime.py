"""Private client for a platform-native Stellaris in-process runtime.

The runtime describes the semantic tools compiled from ``actions/*.cpp``.
Applications never consume this transport directly: the Broker intersects the
runtime manifest with its authority and semantic contracts first.
"""

from __future__ import annotations
from iag.core.tool_timing import phase, timed

import hashlib
import math
import json
import os
import re
import socket
import stat
import threading
import time
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Final, Literal, Protocol

from pydantic import ConfigDict, Field, model_validator, model_serializer

from iag.core.contracts import FrozenContract
from iag.stellaris.execution.native_object_state import (
    NativeObjectBatch, NativeObjectState, NativeParameterSelectorProfile,
)
from .science_next_targets_t378 import ScienceNextArchive
from .artifact_targets_t378 import ArtifactCurrentValues
from .native_move_conditions import NativeMoveConditions

LINUX_NATIVE_RUNTIME_BUILD_ID: Final = "121ecb516cbc5f1d39917fbcc36620534384e2c2"
LINUX_454_NATIVE_RUNTIME_BUILD_ID: Final = "d949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46"
WINDOWS_NATIVE_RUNTIME_BUILD_ID: Final = (
    "sha256:400df27c82ddc845aa9dce79bd468d81f18f060d299cd263e3afa93aef4f7a83"
)
WINDOWS_454_NATIVE_RUNTIME_BUILD_ID: Final = (
    "sha256:10d2613a392fe8ac7982701899dc2e43ebf4c1c721ea1baeba6c3fb25db36eb1"
)
WINDOWS_460_NATIVE_RUNTIME_BUILD_ID: Final = (
    "sha256:6b23d65a93d2a96b1544fed649d1f383a23e84dbe31082ee25897ab4cef0971c"
)
WINDOWS_461_NATIVE_RUNTIME_BUILD_ID: Final = (
    "sha256:9b78ebc26d2a11e08a9d19bd158cae23e3b01797eb96505c775311f375948c8f"
)
WINDOWS_462_NATIVE_RUNTIME_BUILD_ID: Final = (
    "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38"
)
# Compatibility name retained for fixtures written before platform profiles.
NATIVE_RUNTIME_BUILD_ID: Final = LINUX_NATIVE_RUNTIME_BUILD_ID
SUPPORTED_NATIVE_RUNTIME_BUILD_IDS: Final = frozenset(
    {LINUX_NATIVE_RUNTIME_BUILD_ID, LINUX_454_NATIVE_RUNTIME_BUILD_ID,
     WINDOWS_NATIVE_RUNTIME_BUILD_ID, WINDOWS_454_NATIVE_RUNTIME_BUILD_ID,
     WINDOWS_460_NATIVE_RUNTIME_BUILD_ID, WINDOWS_461_NATIVE_RUNTIME_BUILD_ID,
     WINDOWS_462_NATIVE_RUNTIME_BUILD_ID}
)
DEFAULT_NATIVE_RUNTIME_SOCKET: Final = Path("/tmp/iag-stellaris-native.sock")
DEFAULT_NATIVE_RUNTIME_PIPE: Final = r"\\.\pipe\iag-stellaris-native"
_PROTOCOL_VERSION: Final = "IAG1"
_DESCRIBE_ACTION: Final = "describe_tools"
_INSPECT_OPEN_EVENTS_ACTION: Final = "inspect_open_events"
_CONSTRUCTION_POSITIONS_ACTION: Final = "construction_positions"
_SESSION_IDENTITY_ACTION: Final = "session_identity"
_PAUSE_CONTROL_STATUS_ACTION: Final = "pause_control_status"
_PAUSE_CONTROL_GRANT_ACTION: Final = "pause_control_grant"
_REQUEST_PAUSE_ACTION: Final = "request_pause"
_REQUEST_RESUME_ACTION: Final = "request_resume"
_INSPECT_PLAYER_EVENTS_ACTION: Final = "inspect_player_events"
_SELECT_PLAYER_EVENT_OPTION_ACTION: Final = "select_player_event_option"
_VALIDATE_PLAYER_EVENT_OPTION_ACTION: Final = "validate_player_event_option"
_INSPECT_PENDING_DIPLOMATIC_ACTIONS_ACTION: Final = "inspect_pending_diplomatic_actions"
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:-]+$")
_TECHNOLOGY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_MAX_RESPONSE_BYTES = 65_536
_MAX_BATCH_RESPONSE_BYTES = 1024 * 1024


def classify_pause_source(
    before: Mapping[str, Any] | None, after: Mapping[str, Any],
) -> dict[str, str]:
    """Classify a single same-day opening across two complete scoped status samples."""
    unknown = {"source": "unknown"}
    if (before is None or before.get("paused_by") != "none" or before.get("paused") is not False
            or after.get("paused_by") != "other" or after.get("paused") is not True):
        return unknown
    prior_date, pause_date = before.get("game_date"), after.get("game_date")
    if not all(isinstance(date, str) and re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", date)
               for date in (prior_date, pause_date)) or prior_date > pause_date:
        return unknown
    prior, current = before.get("open_events"), after.get("open_events")
    if not all(isinstance(view, Mapping) and view.get("truncated") is False for view in (prior, current)):
        return unknown
    for field in ("country_id", "process_start_ticks", "epoch"):
        if prior.get(field) is None or prior[field] != current.get(field):
            return unknown

    def rows(view):
        events = view.get("events")
        if not isinstance(events, list) or view.get("count") != len(events):
            return None
        indexed = {}
        for row in events:
            if (not isinstance(row, Mapping) or type(row.get("open_event_id")) is not int
                    or not isinstance(row.get("event_key"), str) or not row["event_key"]
                    or row["open_event_id"] in indexed):
                return None
            indexed[row["open_event_id"]] = row
        return indexed

    previous_rows, current_rows = rows(prior), rows(current)
    if previous_rows is None or current_rows is None:
        return unknown
    new = [row for id_, row in current_rows.items() if id_ not in previous_rows]
    if any(row.get("opened_date") is None for row in new):
        return unknown
    candidates = [row for row in new if row.get("opened_date") == pause_date]
    if len(candidates) == 1:
        return {"source": "event_popup", "event_key": candidates[0]["event_key"]}
    return unknown


class NativeRuntimeError(RuntimeError):
    """The native runtime was unavailable or violated its private contract."""


class NativeRuntimeBusy(NativeRuntimeError):
    """The runtime did not take or answer the request in time. This says nothing
    about the game session: the pipe serves one client at a time."""


class NativeValidationNotStarted(NativeRuntimeError):
    """Preflight rejection or explicit native cancellation before execution."""

    def __init__(self, message, *, request_sent=False, evidence=None):
        super().__init__(message)
        self.request_sent = request_sent
        self.evidence = evidence


class NativeRuntimePrePostRejection(NativeRuntimeError):
    """The runtime explicitly rejected a candidate before any command was posted."""


class NativeRuntimeOutcome(StrEnum):
    CONFIRMED = "confirmed"
    REJECTED = "rejected"
    FAILED = "failed"
    PENDING = "pending"
    CONFLICT = "conflict"
    BUSY = "busy"


class NativeRuntimeParameter(FrozenContract):
    """One ordered semantic argument accepted by an action implementation."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        populate_by_name=True,
    )

    name: str = Field(pattern=r"^(?:[a-z][a-z0-9_]{1,63}|x|y)$")
    parameter_type: Literal["uint32", "uint64", "int32", "int64", "string", "boolean", "native_text", "uint32_array", "string_array", "definition_keys", "number", "object"] = Field(
        alias="type"
    )
    required: bool
    description: str = Field(min_length=1, max_length=500)
    minimum: int | None = None
    maximum: int | None = None
    maximum_length: int | None = Field(default=None, ge=1, le=60_000)
    maximum_items: int | None = Field(default=None, ge=1, le=16)
    object_schema: dict[str, Any] | None = None

    @model_serializer(mode="wrap")
    def preserve_scalar_parameter_encoding(self, handler):
        result = handler(self)
        if self.object_schema is None:
            result.pop("object_schema", None)
        return result

    @model_validator(mode="after")
    def validate_type_limits(self) -> NativeRuntimeParameter:
        ranges = {"uint32": (0, 0xFFFFFFFF), "uint64": (0, 0xFFFFFFFFFFFFFFFF),
                  "int32": (-(1 << 31), (1 << 31)-1), "int64": (-(1 << 63), (1 << 63)-1)}
        if self.parameter_type in ranges:
            if self.minimum is None or self.maximum is None:
                raise ValueError(
                    f"{self.parameter_type} runtime parameters require numeric bounds."
                )
            type_minimum, type_maximum = ranges[self.parameter_type]
            if (self.minimum < type_minimum or self.maximum > type_maximum
                    or self.minimum > self.maximum):
                raise ValueError(
                    f"Invalid {self.parameter_type} runtime parameter bounds."
                )
        elif self.parameter_type in {"string", "native_text"} and self.maximum_length is None:
            raise ValueError("String runtime parameters require maximum_length.")
        elif self.parameter_type == "uint32_array" and self.maximum_items is None:
            raise ValueError("Reference arrays require maximum_items.")
        if self.parameter_type == "string_array" and (self.maximum_items != 16 or self.maximum_length != 512):
            raise ValueError("Complete civic arrays require the exact bounded string-array codec.")
        if self.parameter_type == "definition_keys" and (self.maximum_items != 16 or self.maximum_length != 160):
            raise ValueError("Navigation key arrays require the exact bounded key-array codec.")
        if self.parameter_type == "object":
            from .ship_design_integration_t378_targets import object_schema
            if self.object_schema != object_schema():
                raise ValueError("Only the complete ship design object schema is supported.")
        elif self.object_schema is not None:
            raise ValueError("Scalar runtime parameters cannot carry an object schema.")
        return self

    def encode(self, value: object) -> str:
        if self.parameter_type == "number":
            if type(value) not in (int, float) or not math.isfinite(value):
                raise NativeRuntimeError(f"{self.name} requires a finite number.")
            return str(value)
        if self.parameter_type == "definition_keys":
            if (not isinstance(value, (list, tuple)) or len(value) > 16
                    or any(not isinstance(item, str) or len(item) > 160
                           or not re.fullmatch(r"[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?", item) for item in value)):
                raise NativeRuntimeError(f"{self.name} requires bounded definition keys.")
            wire = ",".join(value)
            if len(wire.encode("utf-8")) > 512:
                raise NativeRuntimeError("Key array exceeds existing Native text envelope.")
            return wire
        if self.parameter_type == "string_array":
            from .empire_remainder_t378_targets import civic_wire
            try:
                return civic_wire(value)
            except ValueError as error:
                raise NativeRuntimeError("A complete bounded civic key array is required.") from error
        if self.parameter_type == "object":
            from .ship_design_integration_t378_targets import encode_blueprint
            try:
                wire = encode_blueprint(value)
            except ValueError as error:
                raise NativeRuntimeError("A complete supported ship design object is required.") from error
            if len(wire) > 8192:
                raise NativeRuntimeError("Complete ship design value exceeds the existing request envelope.")
            return wire
        if self.parameter_type in {"uint32", "uint64", "int32", "int64"}:
            if isinstance(value, bool) or not isinstance(value, int):
                raise NativeRuntimeError(f"{self.name} must be an integer.")
            minimum = int(self.minimum or 0)
            maximum = int(self.maximum or 0)
            if value < minimum or value > maximum:
                raise NativeRuntimeError(f"{self.name} is outside runtime bounds.")
            return str(value)
        if self.parameter_type == "boolean":
            if not isinstance(value, bool):
                raise NativeRuntimeError(f"{self.name} must be a boolean.")
            return "1" if value else "0"
        if self.parameter_type == "uint32_array":
            if (not isinstance(value, (list, tuple)) or not 1 <= len(value) <= int(self.maximum_items or 0)
                    or any(type(item) is not int or not 0 <= item < 0xFFFFFFFF for item in value)
                    or len(set(value)) != len(value)):
                raise NativeRuntimeError(f"{self.name} must contain distinct full uint32 references.")
            return ",".join(map(str, value))
        if not isinstance(value, str):
            raise NativeRuntimeError(f"{self.name} must be a string.")
        maximum = int(self.maximum_length or 0)
        if self.parameter_type == "native_text":
            try:
                data = value.encode("utf-8", errors="strict")
            except UnicodeError as error:
                raise NativeRuntimeError(f"{self.name} must be valid UTF-8.") from error
            if b"\x00" in data or len(data) > min(maximum, 512):
                raise NativeRuntimeError(f"{self.name} exceeds the native text contract.")
            return "hex:" + data.hex()
        if not value or len(value) > maximum or "\t" in value or "\n" in value:
            raise NativeRuntimeError(f"{self.name} is not a valid runtime string.")
        return value


class NativeRuntimeTool(FrozenContract):
    """Self-described compiled semantic action."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    action_type: str = Field(pattern=r"^[a-z][a-z0-9_]{1,63}$")
    action_version: int = Field(ge=1)
    application_id: str = Field(default="etc", pattern=r"^[a-z][a-z0-9_]{1,63}$")
    description: str = Field(min_length=1, max_length=500)
    risk_class: Literal[
        "state_change",
        "destructive_state_change",
        "irreversible_state_change",
        "state_change_requires_fresh_save",
    ]
    verification_state: Literal[
        "live_verified", "native_valid", "build_validation_pending", "paired_capture"
    ]
    parameters: tuple[NativeRuntimeParameter, ...]
    source: Literal["compiled", "sdk_recovered"] = "compiled"
    execution_available: bool = True
    candidate_ids: tuple[str, ...] = ()
    verification_scope: str = Field(default="implementation", max_length=240)
    candidate_validation_required: bool = False
    execution_observed: bool = False
    # Situations this build's implementation refuses (stable reason tokens).
    limitations: tuple[Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,95}$")], ...] = ()

    @model_validator(mode="after")
    def validate_unique_parameters(self) -> NativeRuntimeTool:
        names = tuple(item.name for item in self.parameters)
        if len(names) != len(set(names)):
            raise ValueError("Runtime tool parameter names must be unique.")
        if any(right.required and not left.required
               for left, right in zip(self.parameters, self.parameters[1:])):
            raise ValueError("Optional runtime parameters must follow required ones.")
        if self.execution_available and (self.source=="sdk_recovered" or self.verification_state=="native_valid"):
            if ((not self.candidate_ids and not self.candidate_validation_required)
                    or any(not re.fullmatch(r"[0-9a-f]{64}",c) for c in self.candidate_ids)):
                raise ValueError("Executable recovered/native_valid tools require exact candidate identities.")
        return self

    @property
    def semantic_capability(self) -> str:
        return f"stellaris.action.{self.action_type}.v{self.action_version}"


LEGACY_OBJECT_COUNTRY_TYPES = ("CFleet", "CShip", "CLeader", "CArmy", "CPopFaction", "CPlanet")


class NativeRecoveredCapabilityTransport(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    sdk_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    command_count: int = Field(ge=0)
    validation_action: Literal["validate_recovered_command"]
    submission_action: Literal["post_recovered_candidate"]
    game_thread: Literal["CGameIdler"]
    candidate_bound: Literal[True]
    single_player_only: Literal[True]
    actor_binding: Literal[
        "session_controller", "command_parameter", "command_parameter_or_fleet_controller",
        "command_parameter_or_object_country"
    ] = "session_controller"
    object_country_types: tuple[str, ...] = Field(default=LEGACY_OBJECT_COUNTRY_TYPES, max_length=64)
    object_role_types: tuple[str, ...] = Field(default=(), max_length=64)

    @model_validator(mode="after")
    def unique_actor_types(self):
        if len(set(self.object_country_types)) != len(self.object_country_types) or any(
            re.fullmatch(r"C[A-Za-z0-9_]+", name) is None for name in self.object_country_types
        ):
            raise ValueError("Invalid or duplicate native actor reference types")
        if len(set(self.object_role_types))!=len(self.object_role_types) or any(
                re.fullmatch(r'C[A-Za-z0-9_]+\.(controlled|owned)',name) is None for name in self.object_role_types):
            raise ValueError('Invalid or duplicate native actor role types')
        return self


class NativeRuntimeManifest(FrozenContract):
    """Versioned tool catalog emitted by one loaded runtime build."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.native_tool_manifest.v1"]
    platform: Literal["linux-x86_64", "windows-x64"]
    game_version: str = Field(min_length=1, max_length=120)
    build_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    tools: tuple[NativeRuntimeTool, ...]
    recovered_capabilities: NativeRecoveredCapabilityTransport | None = None
    # Runtime-owned diagnostics, not an execution grant. Native predicates
    # decide table qualification; preserve their report without inferring access.
    definition_selfcheck: dict[str, Any] | None = None

    @model_validator(mode="after")
    def validate_catalog(self) -> NativeRuntimeManifest:
        keys = tuple((item.action_type, item.action_version) for item in self.tools)
        if len(keys) != len(set(keys)):
            raise ValueError("Runtime manifest contains duplicate actions.")
        return self

    def get(self, action_type: str, action_version: int = 1) -> NativeRuntimeTool:
        for tool in self.tools:
            if (
                tool.action_type == action_type
                and tool.action_version == action_version
            ):
                return tool
        raise KeyError(f"Runtime does not expose {action_type}.v{action_version}.")


class NativeCurrentFleetFacts(FrozenContract):
    """One already resolved fleet, observed in the validate_move_fleet game-thread turn."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["iag.current_fleet_facts.v1"]
    read_only: Literal[True]
    build_id: str
    sdk_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    actor_country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    fleet_id: int = Field(ge=0, lt=0xFFFFFFFF)
    requested_destination_system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    native_date: int | None = Field(ge=0)
    owner_country_id: int | None = Field(ge=0, lt=0xFFFFFFFF)
    controller_country_id: int | None = Field(ge=0, lt=0xFFFFFFFF)
    current_system_id: int | None = Field(ge=0, lt=0xFFFFFFFF)
    has_current_order: bool | None
    current_order_type: int | None = Field(ge=0)
    current_order_is_move: bool | None
    is_moving: bool | None
    current_order_target_system_id: int | None = Field(ge=0, lt=0xFFFFFFFF)
    queued_order_count: int | None = Field(ge=0)
    unavailable: dict[str, str]


class NativeMoveIntentCheck(FrozenContract):
    """The original movement conditions compared in Native's Idle handler."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    schema_version: Literal["iag.move_intent_check.v1"]
    intent_id: str = Field(pattern=r"^intent-[0-9a-f]{64}$")
    fleet_id: int = Field(ge=0, lt=0xFFFFFFFF)
    expected_origin: int = Field(ge=0, lt=0xFFFFFFFF)
    destination_system_id: int = Field(ge=0, lt=0xFFFFFFFF)
    allow_replace_order: bool
    decision_date: int = Field(ge=0, le=0xFFFFFFFF)
    valid_through_date: int = Field(ge=0, le=0xFFFFFFFF)
    deadline_qpc_ticks: int = Field(gt=0, lt=1 << 63)
    native_date: int = Field(ge=0, le=0xFFFFFFFF)
    check_qpc_ticks: int = Field(ge=0, lt=1 << 63)
    current_system_id: int | None = Field(ge=0, lt=0xFFFFFFFF)
    has_current_order: bool | None
    queued_order_count: int | None = Field(ge=0)
    current_move_target: int | None = Field(ge=0, lt=0xFFFFFFFF)
    passed: bool
    already_in_effect: bool
    reason: str = Field(max_length=96)


class NativeRuntimeResponse(FrozenContract):
    """Strictly parsed evidence returned by the in-process runtime."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    request_id: str = Field(min_length=1, max_length=96)
    action: str = Field(min_length=1, max_length=64)
    outcome: NativeRuntimeOutcome
    build_id: str = Field(min_length=8, max_length=128, pattern=r"^[A-Za-z0-9_.:-]+$")
    country_id: int = Field(ge=0)
    target_echo: str = Field(min_length=1, max_length=8*1024*1024)
    detail: str = Field(max_length=240)
    evidence: dict[str, Any] = Field(default_factory=dict)
    current_fleet: NativeCurrentFleetFacts | None = None
    move_condition_check: NativeMoveIntentCheck | None = None

    @model_validator(mode='after')
    def bounded_payload(self):
        # Batch/journal envelopes contain hex-encoded individual responses.
        # Keep each decoded member's ordinary limit; only the envelope has the
        # larger bound already enforced by the transport.
        if self.action in {'inspect_native_object', 'inspect_native_objects'}:
            maximum = 8*1024*1024
        elif self.action in {'validate_constraint_candidates', 'inspect_request_result'}:
            maximum = _MAX_BATCH_RESPONSE_BYTES - 1024
        else:
            maximum = 60000
        if len(self.target_echo.encode('utf-8')) > maximum:
            raise ValueError('Native response exceeds the action payload budget')
        return self

    @property
    def technology_id(self) -> str | None:
        """Compatibility view for the original research-only runtime client."""

        return self.target_echo if self.action == "stop_research" else None


class NativeResearchSessionState(FrozenContract):
    """Read-only state returned by the existing research-session control lane."""

    model_config = ConfigDict(extra="allow", frozen=True, strict=True)

    schema_name: Literal["ogas.phase2.session.v1"] = Field(alias="schema")
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    country_id: int = Field(ge=0, lt=0xFFFFFFFF)
    game_date: int = Field(ge=0, le=0xFFFFFFFF)
    initial_date: int = Field(ge=0, le=0xFFFFFFFF)
    single_player: bool
    paused: bool
    authorized: bool
    pause_owned: bool
    research_state: tuple[dict[str, Any], ...] = ()
    post_invocations: int = Field(default=0, ge=0)
    submitted: Literal[False] = False


class NativeDomainSubmission(FrozenContract):
    """Correlated result of submitting one current native-domain candidate."""

    response: NativeRuntimeResponse
    validation: NativeCommandValidation


class NativeOpenEventOption(FrozenContract):
    """One option currently legal for a native open event."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    option_index: int = Field(ge=0, le=63)
    text_key: str = Field(max_length=512)


class NativeConstructorParameter(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    field: str = Field(pattern=r'^writer_[a-z0-9_]+$', max_length=96)
    kind: Literal['reference_value','reference_const','object_const','text_const','bool','int32']
    native_type: str

    @property
    def storage_kind(self):
        return {'reference_value':'ref','reference_const':'ref','object_const':'ref',
                'text_const':'string','bool':'bool','int32':'i32'}[self.kind]


class NativeConstructorTransport(FrozenContract):
    """Exact compiled semantic map, not an arbitrary constructor address."""
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    command: str
    class_name: str
    constructor_rva: int = Field(gt=0, le=0xffffffff)
    profile_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    parameter_map_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    actor_field: str = Field(min_length=1,max_length=96)
    actor_proof_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    parameters: tuple[NativeConstructorParameter, ...] = Field(min_length=1,max_length=5)

    @model_validator(mode='after')
    def semantic_actor(self):
        names = [parameter.field for parameter in self.parameters]
        if len(set(names)) != len(names):
            raise ValueError('Duplicate constructor fields')
        subject = self.actor_field.removeprefix('fleet_controller.')
        expected = 'CFleet' if self.actor_field.startswith('fleet_controller.') else 'CCountry'
        if not any(p.field==subject and p.native_type==expected and p.storage_kind=='ref' for p in self.parameters):
            raise ValueError('Constructor actor is not bound to its semantic parameter map')
        return self

    def matches_bindings(self, bindings):
        return (len(bindings)==len(self.parameters) and len({b.field for b in bindings})==len(bindings)
            and {(b.field,b.storage_kind,b.reference_type) for b in bindings}
            == {(p.field,p.storage_kind,p.native_type) for p in self.parameters})

    @property
    def selector(self):
        return f'native_typed_constructor:{self.constructor_rva}:{self.profile_sha256}:{self.parameter_map_sha256}'


from .terraforming_targets_t378 import NativeTerraformLink


class NativeRecoveredCommandCatalog(FrozenContract):
    """Research-only SDK directory; deliberately not a Broker tool manifest."""

    schema_version: Literal["iag.recovered_command_catalog.v1"]
    build_id: str
    process_id: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    probe_revision: int = Field(default=1, ge=1)
    native_domain_identity: bool = False
    request_lane_capacity: int = Field(default=1, ge=1, le=64)
    request_pipeline_limit: int = Field(default=1, ge=1, le=8)
    semantic_validation_batch_limit: int = Field(default=0, ge=0, le=16)
    semantic_validation_sources: tuple[Literal['constraint_plan', 'native_domain', 'native_typed_constructor'], ...] = ()
    request_drain_budget_us: int = Field(default=0, ge=0, le=8000)
    constraint_codec_version: int = Field(default=1, ge=1)
    constraint_storage_kinds: tuple[str, ...] = ()
    commands: tuple[str, ...]
    native_candidate_commands: tuple[str, ...] = ()
    native_candidate_index_limits: dict[str, int] = Field(default_factory=dict)

    def native_candidate_limit(self, command: str) -> int:
        limit = self.native_candidate_index_limits.get(command, 16)
        if (self.probe_revision < 46 or command not in self.native_candidate_commands
                or type(limit) is not int or not 1 <= limit <= 16384 * 4096):
            return 16
        return limit
    sdk_fingerprint: str = ""
    serialization_probe: Literal["native_writer_reader_roundtrip_non_submitting"] | None = None
    serialized_body_inspection: bool = False
    qualified_affordance_families: tuple[str, ...] = ()
    typed_constructor_experiments: tuple[str, ...] = ()
    typed_constructor_profiles: Mapping[str, str] = Field(default_factory=dict)
    qualified_typed_constructors: tuple[NativeConstructorTransport, ...] = ()
    native_object_query_types: tuple[str, ...] = ()
    native_navigation_query_version: int = Field(default=0, ge=0)
    native_movement_target_version: int = Field(default=0, ge=0)
    native_fleet_order_target_version: int = Field(default=0, ge=0)
    native_atomic_market_conditions_version: int = Field(default=0, ge=0)
    native_finance_system_version: int = Field(default=0, ge=0)
    native_atomic_market_conditions_clock: Literal["windows_qpc_ticks_v1"] | None = None
    native_atomic_move_conditions_version: int = Field(default=0, ge=0)
    native_atomic_move_conditions_clock: Literal["windows_qpc_ticks_v1"] | None = None
    native_building_target_version: int = Field(default=0, ge=0)
    leader_location: dict[str, int] = Field(default_factory=dict)
    station_classes: dict[str, int] = Field(default_factory=dict)
    excavate_queue_default: int | None = Field(default=None, ge=-(2**31), lt=2**31)
    player_order_queue_defaults: dict[str, int] = Field(default_factory=dict)
    terraform_links: tuple[NativeTerraformLink, ...] = ()
    terraform_links_status: Literal["current_engine", "unavailable"] = "unavailable"
    terraform_links_reason: str = ""
    science_next_archive: ScienceNextArchive | None = None
    science_next_archive_reason: str = ""
    artifact_current_values: ArtifactCurrentValues | None = None
    native_world_root_query_types: tuple[str, ...] = ()
    native_parameter_selectors: tuple[NativeParameterSelectorProfile, ...] = ()
    native_reference_query_types: tuple[str, ...] = ()
    native_scoped_parameter_queries: bool = False
    native_object_query_max_bytes: int = Field(default=0, ge=0, le=4*1024*1024)
    native_object_query_batch_max_objects: int = Field(default=0, ge=0, le=8)
    native_object_output_modes: tuple[Literal['hash', 'full', 'paths', 'text'], ...] = ()
    native_object_response_budget: int = Field(default=0, ge=0, le=8*1024*1024)
    native_object_time_budget_us: int = Field(default=0, ge=0, le=8000)
    native_object_frozen_time_budget_us: int = Field(default=0, ge=0, le=2_000_000)
    native_object_read_only_grants: bool = False


class NativeTypedConstructorProbe(FrozenContract):
    """Research evidence, deliberately not a NativeCommandValidation or Action."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    status: Literal["construction_gap", "typed_constructor_probe_complete", "call_exception"]
    reason: str = ""
    construction_source: Literal["native_typed_constructor"] | None = None
    command_name: str = ""
    class_name: str = ""
    candidate_identity: str = ""
    constructor_rva: int | None = Field(default=None, gt=0)
    world_identity: int | None = Field(default=None, gt=0)
    game_date: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    fixture_unchanged: bool = False
    native_is_valid: bool | None = None
    native_reason: str = ""
    constructed: bool = False
    destroyed: bool = False
    allocation_quarantine_possible: bool = False
    allocation_strategy: Literal["native_operator_new", "factory_reset"] | None = None
    factory_invoked: bool | None = None
    serialization_comparison: Mapping[str, Any] | None = None
    elapsed_us: int = Field(default=0, ge=0)
    submitted: Literal[False] = False
    effects_verified: Literal[False] = False

    @model_validator(mode="after")
    def lifecycle(self):
        if ((self.allocation_strategy == "native_operator_new" and self.factory_invoked is not False)
                or (self.allocation_strategy == "factory_reset" and self.factory_invoked is not True)):
            raise ValueError("Constructor allocator evidence contradicts its Factory status")
        if self.status == "typed_constructor_probe_complete":
            if not (self.constructed and self.destroyed and self.command_name and self.class_name
                    and self.candidate_identity and self.constructor_rva and self.world_identity
                    and self.game_date is not None and self.construction_source):
                raise ValueError("Incomplete typed-constructor evidence")
            if not self.fixture_unchanged and self.native_is_valid is not None:
                raise ValueError("Changed constructor fixture cannot attest native legality")
        elif self.native_is_valid is not None or self.serialization_comparison is not None:
            raise ValueError("Failed constructor probe claims validation or Writer evidence")
        return self


class NativeAffordanceObservation(FrozenContract):
    """A staged native predicate measurement, not a tool or admission gate."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    status: Literal["observed", "unavailable"]
    called: bool
    reason: str = ""
    family: Literal["economy_can_buy", "tradition_is_possible"] | None = None
    predicate_rva: int | None = Field(default=None, gt=0)
    country_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    subject_key_hex: str = Field(default="", max_length=512, pattern=r"^(?:[0-9a-f]{2})*$")
    result: bool | None = None
    native_reason_utf8_hex: str = Field(default="", max_length=8192, pattern=r"^(?:[0-9a-f]{2})*$")
    predicate_ns: int = Field(default=0, ge=0)
    actor_field_offset: int | None = Field(default=None, ge=28)
    subject_field_offset: int | None = Field(default=None, ge=28)
    source: Literal["current_reader_fields_and_typed_databases"] | None = None
    submitted: Literal[False] = False

    @model_validator(mode="after")
    def check_observation(self) -> NativeAffordanceObservation:
        if self.status == "observed" and (not self.called or self.family is None
                or self.predicate_rva is None or self.country_id is None or not self.subject_key_hex
                or self.result is None or self.source is None
                or self.actor_field_offset is None or self.subject_field_offset is None):
            raise ValueError("Incomplete native affordance observation.")
        if self.status == "unavailable" and self.called:
            raise ValueError("Unavailable predicates cannot claim a native invocation.")
        return self


class NativeBodyInspection(FrozenContract):
    """Non-submitting Reader evidence; origin and admission are checked separately."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    status: Literal["reader_probe_complete", "reader_returned_null", "rejected"]
    reason: str = ""
    native_reason: str = ""
    validated_object: Literal["native_reader"] | None = None
    input_body_hex: str = ""
    reserialized_body_hex: str = ""
    bytes_equal: bool | None = None
    body_token: int | None = None
    native_is_valid: bool | None = None
    destroyed: bool = False
    submitted: Literal[False] = False
    effects_verified: Literal[False] = False
    world_identity: int
    instance_id: int
    game_date_before: int
    game_date_after: int
    body_sha256: str = ""
    body_provenance: Literal["untrusted", "captured_native_writer"] = "untrusted"
    provenance_sha256: str = ""
    writer_invoked: bool = False
    affordance_observation: NativeAffordanceObservation | None = None
    reader_validate_ns: int | None = Field(default=None, ge=0)
    # Revision 43 attests identity on the game thread. Older diagnostics remain
    # readable but cannot establish the captured-Reader construction strategy.
    construction_attestation_revision: Literal[1] | None = None
    construction_source: Literal['captured_reader'] | None = None
    command_name: str = ''
    class_name: str = ''
    build_id: str = ''
    sdk_fingerprint: str = ''
    country_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    vtable_rva: int = Field(default=0, ge=0)
    object_size: int = Field(default=0, ge=0, le=1024*1024)
    deleting_destructor_rva: int = Field(default=0, ge=0)
    structure_checked: bool = False
    constructed: bool = False
    is_valid_first: bool = False
    validator_kind: Literal['native_predicate', 'context_free_constant', 'unknown'] = 'unknown'


class NativeProbeBinding(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    field: str
    storage_kind: Literal[
        "ref",
        "u32",
        "u8",
        "bool",
        "i32",
        "i64",
        "string",
        "definition_pointer",
        "reference_array",
        "game_date32",
        "native_text_value",
        "definition_member",
        "buildable_producer",
        "fleet_order_producer",
        "diplomatic_proposal",
        "diplomacy_variant",
        "ship_design_value",
    ]
    reference_type: str
    value: int = Field(ge=-(1 << 63), le=(1 << 63) - 1)
    text_value: str = Field(default="", max_length=512)
    complete_value: str = Field(default="", max_length=8192)

    @model_serializer(mode="wrap")
    def preserve_scalar_binding_encoding(self, handler):
        result = handler(self)
        if not self.complete_value:
            result.pop("complete_value", None)
        return result
    reference_ids: tuple[Annotated[int, Field(ge=0, le=0xFFFFFFFF)], ...] = Field(
        default=(), max_length=16
    )

    @model_validator(mode="after")
    def check_storage_range(self) -> NativeProbeBinding:
        if self.storage_kind == "ship_design_value":
            from .ship_design_integration_t378_targets import decode_value
            if self.field != "design" or self.reference_type or self.value or self.text_value or self.reference_ids:
                raise ValueError("Complete design binding cannot carry scalar/text/ref echoes.")
            decode_value(self.complete_value)
        elif self.complete_value:
            raise ValueError("Complete design payload requires ship_design_value storage.")
        # Existing i32 reports carry uint32 bit patterns; only i64 is signed.
        if self.storage_kind != "i64" and not 0 <= self.value <= 0xFFFFFFFF:
            raise ValueError("Non-i64 probe values require an unsigned 32-bit representation.")
        if self.storage_kind == "definition_member" and self.value > 4096:
            raise ValueError("Definition member index exceeds 4096.")
        if self.storage_kind == "u8" and self.value > 0xFF:
            raise ValueError("Unsigned byte probe values require a value in 0..255.")
        return self


class NativeSerializationComparison(FrozenContract):
    """A native Reader comparison, never submission or capability admission."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    status: Literal["unavailable", "source_parameter_gap", "reader_returned_null", "roundtrip_complete"]
    reason: str = ""
    native_writer_body_hex: str = Field(default="", max_length=16384)
    reserialized_body_hex: str = Field(default="", max_length=16384)
    bytes_equal: bool | None = None
    decoded_type_matches: bool = False
    destroyed: bool = False
    native_is_valid: bool | None = None
    submitted: Literal[False] = False
    effects_verified: Literal[False] = False


class NativeValidationFrame(FrozenContract):
    batch_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    request_id: str = Field(min_length=1, max_length=96)
    generation: int = Field(strict=True, ge=1)
    idle_sequence: int = Field(strict=True, ge=1)
    world_identity: int = Field(strict=True, ge=1)
    game_date: int = Field(strict=True, ge=0)
    frame_stable: Literal[True]


class NativeDiplomaticAcceptance(FrozenContract):
    total: int = Field(ge=-(1 << 31), lt=1 << 31)
    factors: str = Field(max_length=4096)


class NativeMarketQuote(FrozenContract):
    """Read-only engine market price quote for an exact market candidate.

    Informational pricing evidence from CMarket::CalcResourcePriceForAmount in
    the same current validation frame; never execution or affordability proof.
    All fixed-point values use scale 100000 raw units.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    resource_key: str = Field(min_length=1, max_length=128)
    direction: Literal["buy", "sell"]
    lots: int = Field(ge=1)
    # Total resource quantity: lots * recovered MarketBaseAmount (never lots * 100).
    quantity_fixed: int
    currency_key: str = Field(min_length=1, max_length=64)
    # Exact whole-order total in market currency; the engine prices the full
    # order once (lot-by-lot fluctuation accumulation), not unit price * lots.
    total_fixed: int
    before_fee_fixed: int | None = None
    # UI mirror of the exact total: buys display ceil, sells display floor.
    ui_price: int
    # Sells only: actual credit of a regular country without an active resource
    # converter, floor-truncated by CCountryResources::AddResource.
    credit_fixed: int | None = None
    scale: Literal[100000] = 100000


class NativeShipDesignImplementation(FrozenContract):
    """Evidence for the temporary design value used by a shipyard command."""

    path: Literal["default_setter", "borrowed_source", "unavailable"]
    fallback_reason: str | None
    design_resolved: bool
    factory_called: bool
    wrapper_vtable_matches: bool
    implementation_vtable_matches: bool
    setter_slot_matches: bool
    setter_prefix_matches: bool
    setter_called: bool
    wrapper_destroyed: bool


class NativeConstructionBaseline(FrozenContract):
    source: Literal["native_construction", "paused_native_construction"]
    queue_id: int = Field(ge=0, lt=2**32)
    colony_id: int = Field(ge=0, lt=2**32)
    zone_id: int = Field(ge=0, lt=2**32)
    queued_item_ids: tuple[int, ...] = Field(max_length=1024)
    existing_building_ids: tuple[int, ...] = Field(max_length=1024)


class NativeCommandValidation(FrozenContract):
    """Construction/legality evidence, never execution or live_verified evidence."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.native_command_validation.v2"]
    transport_process_id: int | None = Field(default=None, gt=0, exclude=True)
    transport_probe_revision: int | None = Field(default=None, gt=0, exclude=True)
    command_name: str
    class_name: str
    build_id: str
    # Added after guarded transport identity checks. Historical payloads without
    # these attestations remain explicitly unbound.
    sdk_fingerprint: str = ""
    instance_id: int = Field(default=0, ge=0)
    status: Literal[
        "native_valid",
        "native_invalid",
        "post_invoked",
        "submission_blocked",
        "candidate_approved",
        "structure_failed",
        "call_exception",
        "missing_parameters",
        "not_tested",
    ]
    reason: str
    country_id: int | None = Field(ge=0, le=0xFFFFFFFF)
    world_identity: int = Field(default=0, ge=0)
    candidate_index: int = Field(ge=0, lt=16384 * 4096)
    candidate_count: int = Field(ge=0, le=16384 * 4096)
    candidate_scan_truncated: bool
    scoped_lookup_calls: int = Field(default=0, ge=0, le=256)
    candidate_source: Literal["legacy_bounded", "native_domain", "constraint_plan", "native_typed_constructor"] = "legacy_bounded"
    parameter_source: str = Field(default="legacy_independent_pools", max_length=96)
    validation_scope: Literal["native_predicate_for_exact_candidate", "context_free_constant_only", "not_evaluated"] = "not_evaluated"
    producer_relationship_proven: bool = False
    candidate_identity: str = Field(default="", max_length=1024)
    domain_query_calls: int = Field(default=0, ge=0, le=64)
    native_rule_valid: bool | None = None
    structure_checked: bool
    constructed_from_generated_metadata: bool
    validated_object: Literal["factory_image", "reader_copy", "typed_constructor_object"] = "factory_image"
    construction_source: Literal['native_typed_constructor'] | None = None
    allocation_strategy: Literal['native_operator_new'] | None = None
    factory_invoked: bool | None = None
    constructed: bool = False
    fixture_unchanged: bool = False
    constructor_rva: int = Field(default=0, ge=0)
    constructor_profile_sha256: str = Field(default='', pattern=r'^(?:[0-9a-f]{64})?$')
    parameter_map_sha256: str = Field(default='', pattern=r'^(?:[0-9a-f]{64})?$')
    native_is_valid: bool | None
    # Exact bound definition evaluated by CColonyType::IsPotential in colony/FROM-country scope.
    native_colony_designation_eligible: bool | None = None
    native_reason: str = Field(default="", max_length=4096)
    ship_design_implementation: NativeShipDesignImplementation | None = None
    # Raw CFixedPoint units (1 resource = 100000), from the same current validation frame.
    native_cost: dict[str, int] | None = None
    # Station quote: engine command total, used solely to cross-check unit * eligible targets.
    native_cost_check: dict[str, int] | None = None
    # Market quote: engine read-only price evaluation for exact market candidates.
    native_market_quote: NativeMarketQuote | None = None
    native_market_condition_check: dict | None = None
    native_diplomatic_acceptance: NativeDiplomaticAcceptance | None = None
    native_monthly_upkeep: dict[str, int] | None = None
    # Current-engine progression values; per-field fixed-point scale is included.
    native_timing: dict[str, int] | None = None
    quote_unavailable_reason: str | None = None
    native_cost_source: Literal["unknown", "current_engine", "engine_no_cost"] = "unknown"
    native_cost_proof_sha256: str | None = None
    native_cost_state: dict | None = None
    # Exact quote evaluation can fail independently of native legality.
    quote_unavailable_reason: str | None = None
    validator_kind: Literal["native_predicate", "context_free_constant", "unknown"] = (
        "unknown"
    )
    parameters_populated: bool | None = None
    serialization_comparison: NativeSerializationComparison | None = None
    submission_writer: dict | None = None
    construction_baseline: NativeConstructionBaseline | None = None
    factory_rva: int = Field(ge=0)
    vtable_rva: int = Field(ge=0)
    object_size: int = Field(ge=0, le=1024 * 1024)
    submitted: Literal[False]
    execution_verified: Literal[False]
    post_invoked: bool = False
    ownership_transferred: bool = False
    command_identity: int = Field(default=0, ge=0)
    destroyed: bool
    run_game_update: bool
    fixture_paused: bool | None = None
    game_date_before: int | None = Field(default=None, ge=0)
    game_date_after: int | None = Field(default=None, ge=0)
    elapsed_us: int = Field(ge=0)
    create_us: int = Field(ge=0)
    populate_us: int = Field(ge=0)
    validate_us: int = Field(ge=0)
    destroy_us: int = Field(ge=0)
    bindings: tuple[NativeProbeBinding, ...]
    decision_frame: NativeValidationFrame | None = None

    @model_validator(mode="after")
    def check_evidence(self) -> NativeCommandValidation:
        if self.candidate_source != 'native_domain' and (self.candidate_index >= 16 or self.candidate_count > 16):
            raise ValueError('Legacy candidate domain exceeded its bounded contract.')
        if (
            self.parameters_populated is True
            and not self.constructed_from_generated_metadata
        ):
            raise ValueError("Population claimed without native construction.")
        if (
            self.constructed_from_generated_metadata
            and not self.destroyed
            and self.status not in {"call_exception", "post_invoked"}
        ):
            raise ValueError("Incomplete native object destruction evidence.")
        if self.status in {"native_valid", "native_invalid", "post_invoked", "submission_blocked", "candidate_approved"}:
            if self.candidate_source in {"native_domain", "constraint_plan", "native_typed_constructor"} and not self.candidate_identity:
                raise ValueError(
                    "Native domain validation lacks correlated input identity."
                )
            lifecycle_valid = (
                self.structure_checked
                and self.constructed_from_generated_metadata
                and self.native_is_valid is (self.status != "native_invalid")
                and self.parameters_populated is not False
            )
            if self.status in {"native_valid", "native_invalid"}:
                lifecycle_valid = lifecycle_valid and self.destroyed
            if self.status == "post_invoked":
                lifecycle_valid = lifecycle_valid and self.post_invoked and self.ownership_transferred
            if not lifecycle_valid:
                raise ValueError("Incomplete native validation lifecycle evidence.")
            if self.candidate_source=='native_typed_constructor' and not (
                    self.construction_source=='native_typed_constructor' and self.constructed
                    and self.allocation_strategy=='native_operator_new' and self.factory_invoked is False
                    and self.fixture_unchanged and self.constructor_rva and self.constructor_profile_sha256
                    and self.parameter_map_sha256 and self.validated_object=='typed_constructor_object'):
                raise ValueError('Incomplete native typed-constructor attestation')
        elif self.native_is_valid is not None:
            raise ValueError("Non-validation result claims native legality.")
        return self


class NativeOpenEvent(FrozenContract):
    """Stable, non-RNG-mutating view of one event awaiting a response."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    open_event_id: int = Field(ge=0, le=0xFFFFFFFF)
    event_definition_id: int = Field(ge=0, le=0xFFFFFFFF)
    title_key: str = Field(max_length=512)
    description_state: Literal["dynamic_unrendered"]
    options_truncated: bool
    options: tuple[NativeOpenEventOption, ...]


class NativeOpenEventState(FrozenContract):
    """Read-only event candidates for one country from the current game state."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.open_event_state.v1"]
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    content_mode: Literal["stable_keys_no_rng"]
    truncated: bool
    events: tuple[NativeOpenEvent, ...]


class NativePendingDiplomaticAction(FrozenContract):
    """One currently pending diplomatic action and its legal responses."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    pending_action_id: int = Field(ge=1, le=0xFFFFFFFFFFFFFFFF)
    action_tag: str = Field(min_length=1, max_length=512)
    actor_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    recipient_country_id: int = Field(ge=0, le=0xFFFFFFFF)
    can_accept: bool
    can_reject: bool
    expire_date_raw: int | None = None


class NativePendingDiplomaticActionState(FrozenContract):
    """Read-only response candidates for one country's diplomatic inbox."""

    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["iag.pending_diplomatic_action_state.v1"]
    country_id: int = Field(ge=0, le=0xFFFFFFFF)
    truncated: bool
    actions: tuple[NativePendingDiplomaticAction, ...]


def _require_token(value: str, *, maximum: int, label: str) -> str:
    if not value or len(value) > maximum or _TOKEN_RE.fullmatch(value) is None:
        raise NativeRuntimeError(f"Invalid {label} for native runtime protocol.")
    return value


class NativeCapabilityProvider(Protocol):
    """Candidate evidence integrated with this client's existing transport."""

    def manifest(self, compiled: NativeRuntimeManifest) -> NativeRuntimeManifest: ...
    def execute(self, *, request_id: str, action_type: str, country_id: int,
                target: Mapping[str, Any], candidate_id: str) -> NativeRuntimeResponse: ...

    def prepare(self, *, action_type: str, country_id: int, target: Mapping[str, Any]): ...


class NativeRuntimeClient:
    """Synchronous client for a Unix socket or Windows named pipe runtime."""

    def __init__(
        self,
        endpoint: str | os.PathLike[str] | None = None,
        *,
        timeout_seconds: float = 20.0,
        response_seconds: float | None = None,
    ) -> None:
        self.endpoint = str(
            endpoint
            if endpoint is not None
            else (
                DEFAULT_NATIVE_RUNTIME_PIPE
                if os.name == "nt"
                else DEFAULT_NATIVE_RUNTIME_SOCKET
            )
        )
        self.socket_path = Path(self.endpoint)
        self.timeout_seconds = max(1.0, min(float(timeout_seconds), 60.0))
        # The runtime answers an accepted request within its own budget: 20 s, or the
        # requested clock or menu wait, which callers cover with timeout_seconds. A
        # longer silence means the game is not serving the pipe, so the read ends.
        self.response_seconds = (max(1.0, float(response_seconds)) if response_seconds
                                 else max(self.timeout_seconds + 10.0, 30.0))
        self._manifest: NativeRuntimeManifest | None = None
        self._manifest_lock = threading.Lock()
        self._pipeline_lock = threading.Lock()
        self._diagnostic_lock = threading.Lock()
        self.request_diagnostics: list[dict] = []
        self._capabilities: NativeCapabilityProvider | None = None

    def configure_capabilities(self, provider: NativeCapabilityProvider) -> None:
        self._capabilities = provider

    def prepare_recovered_candidate(self, *, action_type: str, country_id: int, target: Mapping[str, Any]):
        if self._capabilities is None:
            raise NativeRuntimeError("No candidate-bound capability provider configured.")
        return self._capabilities.prepare(action_type=action_type,country_id=country_id,target=target)

    def execute_recovered(self, *, request_id: str, action_type: str, country_id: int,
                          target: Mapping[str, Any], candidate_id: str) -> NativeRuntimeResponse:
        if self._capabilities is None:
            raise NativeRuntimeError("No candidate-backed native capability provider.")
        return self._capabilities.execute(request_id=request_id,action_type=action_type,
            country_id=country_id,target=target,candidate_id=candidate_id)

    def available(self) -> bool:
        if os.name == "posix":
            try:
                return stat.S_ISSOCK(Path(self.endpoint).stat().st_mode)
            except OSError:
                return False
        if os.name == "nt":
            try:
                import ctypes

                if ctypes.windll.kernel32.WaitNamedPipeW(self.endpoint, 0):
                    return True
                # A busy single-instance pipe is already a loaded runtime, not
                # a reason to inject the DLL again.
                return int(ctypes.windll.kernel32.GetLastError()) in {121, 231}
            except (AttributeError, OSError):
                return False
        return False

    @staticmethod
    def _receive_line(connection: socket.socket, maximum=_MAX_RESPONSE_BYTES) -> str:
        payload = bytearray()
        while len(payload) <= maximum:
            chunk = connection.recv(4096)
            if not chunk:
                break
            payload.extend(chunk)
            newline = payload.find(b"\n")
            if newline >= 0:
                del payload[newline + 1 :]
                break
        return NativeRuntimeClient._decode_line(bytes(payload), maximum)

    @staticmethod
    def _decode_line(payload: bytes, maximum=_MAX_RESPONSE_BYTES) -> str:
        if not payload.endswith(b"\n"):
            raise NativeRuntimeError("Native runtime returned an incomplete response.")
        if len(payload) > maximum:
            raise NativeRuntimeError("Native runtime response exceeded its size limit.")
        try:
            return payload[:-1].decode("utf-8")
        except UnicodeDecodeError as error:
            raise NativeRuntimeError(
                "Native runtime response was not valid UTF-8."
            ) from error

    def _open_pipe(self):
        """Only an unopened request may wait for another pipe instance."""
        import _winapi as win
        from multiprocessing.connection import PipeConnection

        endpoint = str(self.endpoint)
        deadline = time.monotonic() + self.timeout_seconds
        while True:
            try:
                return PipeConnection(win.CreateFile(
                    endpoint, win.GENERIC_READ | win.GENERIC_WRITE, 0, 0,
                    win.OPEN_EXISTING, win.FILE_FLAG_OVERLAPPED, 0))
            except OSError as busy:
                remaining = int((deadline - time.monotonic()) * 1000)
                if busy.winerror != win.ERROR_PIPE_BUSY or remaining <= 0:
                    raise
                try:
                    win.WaitNamedPipe(endpoint, remaining)
                except OSError as error:
                    if error.winerror == 121:  # ERROR_SEM_TIMEOUT
                        raise busy from error
                    raise

    def _pipe_request(self, pipe, request, maximum):
        """Wait on completion events. Each command is written once, including on timeout."""
        import _winapi as win

        deadline = time.monotonic() + self.response_seconds

        def finish(op, status):
            if status == win.ERROR_IO_PENDING:
                remaining = max(0, int(1000 * (deadline - time.monotonic())))
                if win.WaitForSingleObject(op.event, remaining) == win.WAIT_TIMEOUT:
                    op.cancel()
                    op.GetOverlappedResult(True)
                    raise NativeRuntimeBusy(f"Native runtime did not answer within {self.response_seconds:g} s.")
            count, status = op.GetOverlappedResult(True)
            if status:
                raise OSError(None, "Native pipe transfer failed", self.endpoint, status)
            return count

        handle = pipe.fileno()
        with phase("pipe_write"):
            if finish(*win.WriteFile(handle, request, overlapped=True)) != len(request):
                raise NativeRuntimeError("Incomplete native request.")
        payload = bytearray()
        with phase("pipe_read"):
            while len(payload) <= maximum:
                op, status = win.ReadFile(handle, min(512 * 1024, maximum + 1 - len(payload)), overlapped=True)
                if not finish(op, status):
                    break
                chunk = op.getbuffer()
                payload.extend(chunk)
                if b"\n" in chunk:
                    break
        return bytes(payload)

    @timed("ipc")
    def _exchange(self, request: bytes) -> str:
        parts = request.split(b'\t', 3)
        maximum = (_MAX_BATCH_RESPONSE_BYTES if len(parts) == 4 and parts[2] in {
                       b'validate_constraint_candidates', b'inspect_request_result'}
                   else _MAX_RESPONSE_BYTES)
        if len(parts) == 4 and parts[2] in {b'inspect_native_object', b'inspect_native_objects'}:
            maximum = 8*1024*1024 + 4096
        if os.name == "posix":
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
                    connection.settimeout(self.timeout_seconds)
                    connection.connect(self.endpoint)
                    connection.sendall(request)
                    return self._receive_line(connection, maximum)
            except OSError as error:
                raise NativeRuntimeError(
                    f"Native runtime request failed: {error}"
                ) from error
        if os.name == "nt":
            try:
                with phase("pipe_open"):
                    connection = self._open_pipe()
                with connection:
                    payload = self._pipe_request(connection, request, maximum)
                return self._decode_line(payload, maximum)
            except OSError as error:
                # 231: every pipe instance stayed busy for the whole wait.
                kind = NativeRuntimeBusy if getattr(error, "winerror", None) == 231 else NativeRuntimeError
                raise kind(f"Native runtime request failed: {error}") from error
        raise NativeRuntimeError("Native runtime transport is unsupported.")

    @staticmethod
    def _parse_response(
        line: str,
        *,
        request_id: str,
        action: str,
        country_id: int,
        target_echo: str | None = None,
    ) -> NativeRuntimeResponse:
        fields = line.split("\t")
        if len(fields) not in (8, 9, 10) or fields[0] != _PROTOCOL_VERSION:
            raise NativeRuntimeError("Native runtime returned an invalid response.")
        if len(fields) == 9 and (action != "validate_move_fleet" or fields[3] != "confirmed"):
            raise NativeRuntimeError("Unexpected current fleet facts extension.")
        if len(fields) == 10 and (action not in ("validate_move_fleet", "submit_bound_move_fleet")
                or fields[8] != "-" and (action != "validate_move_fleet" or fields[3] != "confirmed")):
            raise NativeRuntimeError("Unexpected move intent comparison extension.")
        if fields[1] != request_id or fields[2] != action:
            raise NativeRuntimeError("Native runtime response correlation failed.")
        try:
            response_country_id = int(fields[5], 10)
        except ValueError as error:
            raise NativeRuntimeError(
                "Native runtime returned an invalid country id."
            ) from error
        try:
            response = NativeRuntimeResponse(
                request_id=fields[1],
                action=fields[2],
                outcome=NativeRuntimeOutcome(fields[3]),
                build_id=fields[4],
                country_id=response_country_id,
                target_echo=fields[6],
                detail=fields[7],
                current_fleet=(NativeCurrentFleetFacts.model_validate_json(fields[8])
                               if len(fields) >= 9 and fields[8] != "-" else None),
                move_condition_check=NativeMoveIntentCheck.model_validate_json(fields[9]) if len(fields) == 10 else None,
            )
        except ValueError as error:
            # A received but malformed response does not prove non-execution.
            # Use the same no-replay journal reconciliation as transport loss.
            raise NativeRuntimeError('Invalid native response contract: ' + str(error)) from error
        if response.build_id not in SUPPORTED_NATIVE_RUNTIME_BUILD_IDS:
            raise NativeRuntimeError("Native runtime build identity is unsupported.")
        if response.outcome not in {
            NativeRuntimeOutcome.REJECTED,
            NativeRuntimeOutcome.FAILED,
            NativeRuntimeOutcome.CONFLICT,
            NativeRuntimeOutcome.BUSY,
        }:
            if response.country_id != country_id:
                raise NativeRuntimeError(
                    "Native runtime echoed a different country id."
                )
            if target_echo is not None and response.target_echo != target_echo:
                raise NativeRuntimeError("Native runtime echoed a different target.")
        if response.current_fleet is not None:
            facts = response.current_fleet
            if (facts.build_id != response.build_id or facts.actor_country_id != response.country_id
                    or response.target_echo != f"{facts.fleet_id}:{facts.requested_destination_system_id}"):
                raise NativeRuntimeError("Current fleet facts belong to another validation.")
        return response

    def _request(
        self,
        *,
        request_id: str,
        action: str,
        country_id: int,
        target_fields: tuple[str, ...],
        target_echo: str | None = None,
    ) -> NativeRuntimeResponse:
        request = (
            "\t".join(
                (_PROTOCOL_VERSION, request_id, action, str(country_id), *target_fields)
            ).encode("ascii")
            + b"\n"
        )
        try:
            response = self._parse_response(self._exchange(request), request_id=request_id,
                action=action, country_id=country_id, target_echo=target_echo)
        except NativeRuntimeError:
            if action.startswith('inspect_request_') or action == 'validate_constraint_candidates':
                raise
            cached = self.reconcile_request(request_id=request_id, action=action,
                country_id=country_id, target_echo=target_echo,
                command_name=target_fields[0] if action in {'validate_recovered_command', 'submit_recovered_command'} else None)
            if cached is None:
                raise
            return cached
        if response.detail == 'runtime_response_timeout':
            cached = self.reconcile_request(request_id=request_id, action=action,
                country_id=country_id, target_echo=target_echo,
                command_name=target_fields[0] if action in {'validate_recovered_command', 'submit_recovered_command'} else None)
            if cached is not None:
                return cached
        return response

    def inspect_player_resources(self, *, country_id, session, game_date, resource_keys):
        """Bound local-player protected read, using current resource DB indices."""
        from .execution_scope import is_managed_session
        from .player_resources import PlayerResources

        keys = tuple(resource_keys)
        if (session["build_id"] != WINDOWS_462_NATIVE_RUNTIME_BUILD_ID
                or country_id != session["country_id"] or is_managed_session(session)
                or not 1 <= len(keys) <= 16
                or any(not isinstance(key, str) or not re.fullmatch(r"[A-Za-z0-9_]{1,128}", key) for key in keys)
                or len(set(keys)) != len(keys)
                or type(game_date) is not int or not 0 <= game_date <= 0xFFFFFFFF):
            raise NativeRuntimeError("Invalid player resources scope or selector")
        token = _require_token(session["token"], maximum=64, label="session")
        response = self._request(request_id="resources-" + uuid.uuid4().hex, action="inspect_player_resources",
            country_id=country_id, target_fields=(str(int(session["world_identity"])),
                str(int(session["instance_id"])), token, str(game_date), ",".join(keys)))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != session["build_id"]:
            raise NativeRuntimeError("Player resources unavailable: " + response.detail)
        try:
            value = PlayerResources.model_validate_json(response.target_echo)
        except ValueError as error:
            raise NativeRuntimeError("Invalid player resources response") from error
        if (value.country_id != country_id or value.world_identity != int(session["world_identity"])
                or value.instance_id != int(session["instance_id"]) or value.game_date != game_date
                or set(value.resources_fixed) != set(keys)):
            raise NativeRuntimeError("Player resources do not match the bound selection")
        return value.model_dump(by_alias=True)

    def inspect_player_topbar(self, *, country_id, session, game_date):
        from .diplomatic_menu import ManagedTopbar, Topbar
        from .execution_scope import is_managed_session
        from .product_actions import WINDOWS_462

        managed = is_managed_session(session)
        if session["build_id"] != WINDOWS_462 or country_id != session["country_id"]:
            raise NativeRuntimeError("Invalid player top bar scope")
        token = _require_token(session["token"], maximum=64, label="session")
        response = self._request(request_id="topbar-"+uuid.uuid4().hex, action="inspect_player_topbar",
            country_id=country_id, target_fields=(str(int(session["world_identity"])),
                str(int(session["instance_id"])), token, "live" if game_date is None else str(int(game_date))))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != WINDOWS_462:
            raise NativeRuntimeError("Player top bar unavailable: "+response.detail)
        try:
            payload = json.loads(response.target_echo)
            bar = (ManagedTopbar if managed else Topbar).model_validate(payload["bar"] if game_date is None else payload)
        except ValueError as error:
            raise NativeRuntimeError("Invalid player top bar response") from error
        if bar.country_id != country_id or any(not key.startswith("alert_") for key in (bar.alerts or ())):
            raise NativeRuntimeError("Invalid player top bar data")
        result = bar.model_dump(by_alias=True)
        if game_date is None:
            result["observed_date"] = payload["date"]
        return result

    def inspect_diplomatic_menu(self, *, country_id, target_country_id, session, game_date):
        from .diplomatic_menu import Menu
        from .product_actions import WINDOWS_462

        if (session["build_id"] != WINDOWS_462 or country_id != session["country_id"]
                or type(target_country_id) is not int or not 0 <= target_country_id < 0xFFFFFFFF
                or target_country_id == country_id):
            raise NativeRuntimeError("Invalid diplomatic menu selector")
        token = _require_token(session["token"], maximum=64, label="session")
        response = self._request(request_id="diplo-menu-"+uuid.uuid4().hex, action="inspect_diplomatic_menu",
            country_id=country_id, target_fields=(str(int(session["world_identity"])),
                str(int(session["instance_id"])), token, str(int(game_date)), str(target_country_id)))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != WINDOWS_462:
            raise NativeRuntimeError("Diplomatic menu unavailable: "+response.detail)
        try:
            menu = Menu.model_validate_json(response.target_echo)
        except ValueError as error:
            raise NativeRuntimeError("Invalid diplomatic menu response") from error
        if (menu.country_id != country_id or menu.target_country_id != target_country_id
                or (not menu.can_open and menu.items)):
            raise NativeRuntimeError("Diplomatic menu does not match its scope")
        return menu.model_dump(by_alias=True)

    def inspect_multiplayer_guard(self):
        """Read process-wide native admission without enqueuing game-thread work."""
        request_id = "guard-" + uuid.uuid4().hex
        response = self._parse_response(
            self._exchange(f"IAG1\t{request_id}\tinspect_multiplayer_guard\t0\n".encode("ascii")),
            request_id=request_id, action="inspect_multiplayer_guard", country_id=0,
        )
        if response.outcome != "confirmed":
            raise NativeRuntimeError("Multiplayer guard status unavailable")
        status = json.loads(response.target_echo)
        if status.get("schema") != "ogas.multiplayer_guard.v1":
            raise NativeRuntimeError("Multiplayer guard schema mismatch")
        return status

    def inspect_campaign_identity(self):
        """Read the game's current campaign identity without enqueuing game-thread work."""
        request_id = "campaign-" + uuid.uuid4().hex
        response = self._parse_response(
            self._exchange(f"IAG1\t{request_id}\tinspect_campaign_identity\t0\n".encode("ascii")),
            request_id=request_id, action="inspect_campaign_identity", country_id=0,
        )
        if response.outcome != "confirmed":
            raise NativeRuntimeError("Campaign identity status unavailable: " + response.detail)
        status = json.loads(response.target_echo)
        if status.get("schema") != "ogas.campaign_identity.v1":
            raise NativeRuntimeError("Campaign identity schema mismatch")
        return status

    def reconcile_request(self, *, request_id, action, country_id, target_echo=None, command_name=None):
        """Read the original ticket only. This cannot enqueue or replay its work."""
        diagnostic = dict(request_id=request_id, action=action, command_name=command_name,
            classification='unknown', replayed=False, unix_time=time.time())
        result = None
        try:
            query_id = 'reconcile-' + uuid.uuid4().hex
            actor_selector = f'\t{country_id}' if os.name == 'nt' else ''
            wire = f'IAG1\t{query_id}\tinspect_request_result\t0\t{request_id}{actor_selector}\n'.encode('ascii')
            response = self._parse_response(self._exchange(wire), request_id=query_id,
                action='inspect_request_result', country_id=0)
            if response.outcome != NativeRuntimeOutcome.CONFIRMED:
                raise NativeRuntimeError('Request result inspection was not available')
            payload = json.loads(response.target_echo)
            lifecycle = payload['lifecycle']
            diagnostic['lifecycle'] = lifecycle
            diagnostic['decision_frame'] = payload.get('decision_frame')
            if lifecycle.get('known'):
                if (lifecycle.get('request_id') != request_id or lifecycle.get('action') != action
                        or type(lifecycle.get('generation')) is not int or lifecycle['generation'] <= 0):
                    raise NativeRuntimeError('Recorded request identity changed')
                diagnostic['classification'] = lifecycle['state']
            raw = bytes.fromhex(payload.get('cached_response_hex', ''))
            if raw:
                if not lifecycle.get('known') or not lifecycle.get('response_ready_ns'):
                    raise NativeRuntimeError('Cached response has no completed request lifecycle')
                result = self._parse_response(self._decode_line(raw), request_id=request_id,
                    action=action, country_id=country_id, target_echo=target_echo)
                diagnostic['classification'] = ('not_started' if lifecycle['state'] == 'not_started'
                                                else 'returned_response_lost')
                diagnostic['cached_response'] = result.model_dump(mode='json')
                diagnostic['cached_response_sha256'] = hashlib.sha256(raw).hexdigest()
        except (NativeRuntimeError, ValueError, KeyError, TypeError) as error:
            diagnostic['inspection_error'] = str(error)
            result = None
        with self._diagnostic_lock:
            self.request_diagnostics.append(diagnostic)
            del self.request_diagnostics[:-128]
        return result

    def describe_tools(self, *, refresh: bool = False) -> NativeRuntimeManifest:
        compiled = self.compiled_manifest(refresh=refresh)
        return self._capabilities.manifest(compiled) if self._capabilities else compiled

    def compiled_manifest(self, *, refresh: bool = False) -> NativeRuntimeManifest:
        """Return the runtime-owned catalog, cached for one backend lifetime."""

        with self._manifest_lock:
            if self._manifest is not None and not refresh:
                return self._manifest
            request_id = "runtime-tool-manifest"
            request = (
                f"{_PROTOCOL_VERSION}\t{request_id}\t{_DESCRIBE_ACTION}\t0\n"
            ).encode("ascii")
            response = self._parse_response(
                self._exchange(request),
                request_id=request_id,
                action=_DESCRIBE_ACTION,
                country_id=0,
            )
            if response.outcome != NativeRuntimeOutcome.CONFIRMED:
                raise NativeRuntimeError(
                    f"Runtime tool manifest failed: {response.detail}"
                )
            try:
                manifest = NativeRuntimeManifest.model_validate_json(
                    response.target_echo
                )
            except (ValueError, TypeError, json.JSONDecodeError) as error:
                raise NativeRuntimeError(
                    "Native runtime returned an invalid tool manifest."
                ) from error
            if manifest.build_id != response.build_id:
                raise NativeRuntimeError("Runtime manifest build identity changed.")
            self._manifest = manifest
            return manifest

    def session_identity(self, *, request_id: str) -> dict:
        """Windows: current world identity, raw session date, local country and process."""
        request_id = _require_token(str(request_id), maximum=96, label="request id")
        response = self._request(request_id=request_id, action=_SESSION_IDENTITY_ACTION, country_id=0,
                                 target_fields=())
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Session identity query failed: {response.detail}")
        try:
            state = json.loads(response.target_echo)
            if state.get("schema") != "ogas.windows_session_identity.v1":
                raise ValueError("schema")
            return {key: int(state[key]) for key in ("world_identity", "game_date", "country_id", "process_id")} | {
                "paused": state.get("paused"), "runtime_revision": state.get("runtime_revision"),
                **({"world_generation": int(state["world_generation"])} if "world_generation" in state else {}),
            }
        except (ValueError, TypeError, KeyError) as error:
            raise NativeRuntimeError("Native runtime returned an invalid session identity.") from error

    def inspect_windows_test_state(self) -> dict:
        response = self._request(request_id="win-test-" + uuid.uuid4().hex, action="headless_query_state",
                                 country_id=0, target_fields=())
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Test instance state unavailable: {response.detail}")
        state = json.loads(response.target_echo)
        if state.get("schema") != "ogas.windows_headless_state.v1":
            raise NativeRuntimeError("Invalid Windows test instance state.")
        return state

    def bound_move_fleet(self, *, request_id: str, country_id: int, fleet_id: int, destination_system_id: int,
                         world_identity: int, instance_id: int, game_date: int, token: str,
                         validate_only: bool, expected_origin: int | None = None,
                         move_conditions: NativeMoveConditions | None = None) -> NativeRuntimeResponse:
        request_id = _require_token(request_id, maximum=96, label="request id")
        _require_token(token, maximum=64, label="research token")
        target = (str(fleet_id), str(destination_system_id))
        action = "validate_move_fleet" if validate_only else "submit_bound_move_fleet"
        if move_conditions is not None:
            if ((fleet_id, expected_origin, destination_system_id) !=
                    (move_conditions.fleet_id, move_conditions.expected_origin,
                     move_conditions.destination_system_id)):
                raise ValueError("move_intent_semantics_changed")
            if not validate_only and request_id != move_conditions.request_id:
                raise ValueError("move_intent_request_identity_mismatch")
        response = self._request(request_id=request_id, action=action, country_id=country_id,
                             target_fields=(*target, str(world_identity), str(instance_id), str(game_date), token,
                                            *((str(expected_origin),) if expected_origin is not None else ()),
                                            *((move_conditions.to_wire(),) if move_conditions is not None else ())),
                             target_echo=":".join(target))
        facts = response.current_fleet
        if facts is not None and (facts.world_identity != world_identity or facts.instance_id != instance_id
                                  or facts.native_date is not None and facts.native_date < game_date):
            raise NativeRuntimeError("Current fleet facts belong to a different or earlier validation.")
        if move_conditions is not None:
            original = move_conditions
            evidence = response.move_condition_check
            if evidence is not None:
                expected = {
                    "intent_id": original.intent_id, "fleet_id": original.fleet_id,
                    "expected_origin": original.expected_origin,
                    "destination_system_id": original.destination_system_id,
                    "allow_replace_order": original.allow_replace_order,
                    "decision_date": original.decision_date,
                    "valid_through_date": original.valid_through_date,
                    "deadline_qpc_ticks": original.deadline_qpc_ticks,
                }
                if any(getattr(evidence, key) != value for key, value in expected.items()):
                    raise NativeRuntimeError("Invalid native response contract: move intent correlation failed.")
            if response.outcome in (NativeRuntimeOutcome.CONFIRMED, NativeRuntimeOutcome.PENDING):
                if (evidence is None or not evidence.passed or evidence.reason
                        or not original.decision_date <= evidence.native_date <= original.valid_through_date
                        or not 0 <= evidence.check_qpc_ticks < original.deadline_qpc_ticks
                        or evidence.current_system_id != original.expected_origin
                        or evidence.has_current_order is None or evidence.queued_order_count is None
                        or evidence.already_in_effect and (
                            not evidence.has_current_order or evidence.queued_order_count != 0
                            or evidence.current_move_target != original.destination_system_id)
                        or not evidence.already_in_effect and not original.allow_replace_order and (
                            evidence.has_current_order or evidence.queued_order_count != 0)):
                    raise NativeRuntimeError("Invalid native response contract: missing successful move intent comparison.")
        return response

    def construction_positions(self, *, request_id: str, country_id: int) -> list[dict]:
        """Selector positions of BuildingCandidate, read in-process by the runtime.

        Same shape and order as ``ReadOnlyWorld.construction_positions``
        (``index = type * len(colonies) + colony``; empty definition slots keep
        their index). Positions are not legality proofs.
        """
        request_id = _require_token(str(request_id), maximum=96, label="request id")
        if country_id < 0 or country_id > 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid country id for native runtime protocol.")
        response = self._request(request_id=request_id, action=_CONSTRUCTION_POSITIONS_ACTION,
                                 country_id=country_id, target_fields=())
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Construction positions query failed: {response.detail}")
        try:
            state = json.loads(response.target_echo)
            colonies = [int(c) for c in state["colonies"]]
            keys = [str(k) for k in state["building_types"]]
        except (ValueError, TypeError, KeyError) as error:
            raise NativeRuntimeError("Native runtime returned invalid construction positions.") from error
        if (state.get("schema") != "ogas.construction_positions.v1" or state.get("country_id") != country_id
                or len(keys) * len(colonies) > 65536):
            raise NativeRuntimeError("Native construction positions belong to another query or exceed budget.")
        self.construction_slot_batch = state.get("slot_batch", 0)
        return [{"index": t * len(colonies) + c, "building": key, "colony": colony}
                for t, key in enumerate(keys) if key for c, colony in enumerate(colonies)]

    def unavailable_construction_slots(self, country, indices):
        """A negative selector result rules out a position. A hit grants no authority."""
        if not 0 < len(indices) <= self.construction_slot_batch:
            raise ValueError("Construction slot batch exceeds the runtime limit")
        response = self._request(request_id="slots-" + uuid.uuid4().hex, action=_CONSTRUCTION_POSITIONS_ACTION,
                                 country_id=country, target_fields=tuple(map(str, indices)))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Construction slot lookup failed: {response.detail}")
        data = json.loads(response.target_echo)
        if (data["schema"] != "ogas.construction_slots.v1" or data["country_id"] != country
                or not set(data["unavailable"]).issubset(indices)):
            raise NativeRuntimeError("Construction slots belong to another query")
        return set(data["unavailable"])

    def inspect_open_events(
        self,
        *,
        request_id: str,
        country_id: int,
    ) -> NativeOpenEventState:
        """Read stable event/option keys without evaluating dynamic game text."""

        request_id = _require_token(str(request_id), maximum=96, label="request id")
        if country_id < 0 or country_id > 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid country id for native runtime protocol.")
        response = self._request(
            request_id=request_id,
            action=_INSPECT_OPEN_EVENTS_ACTION,
            country_id=country_id,
            target_fields=(),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Open-event state query failed: {response.detail}"
            )
        try:
            state = NativeOpenEventState.model_validate_json(response.target_echo)
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            raise NativeRuntimeError(
                "Native runtime returned invalid open-event state."
            ) from error
        if state.country_id != country_id:
            raise NativeRuntimeError(
                "Native open-event state belongs to a different country."
            )
        return state

    def describe_recovered_commands(
        self, *, request_id: str, managed_country: int | None = None
    ) -> NativeRecoveredCommandCatalog:
        request_id = _require_token(request_id, maximum=96, label="request id")
        response = self._request(
            request_id=request_id,
            action="describe_recovered_commands" if managed_country is None else "describe_managed_recovered_commands",
            country_id=0 if managed_country is None else managed_country,
            target_fields=(),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Recovered catalog query failed: {response.detail}"
            )
        try:
            catalog = NativeRecoveredCommandCatalog.model_validate_json(
                response.target_echo
            )
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid recovered command catalog.") from error
        if catalog.build_id != response.build_id:
            raise NativeRuntimeError("Recovered catalog build identity changed.")
        return catalog

    def validate_recovered_command(
        self,
        *,
        request_id: str,
        command_name: str,
        country_id: int | None = None,
        leader_id: int | None = None,
        candidate_index: int = 0,
        candidate_source: Literal["legacy_bounded", "native_domain"] = "legacy_bounded",
        movement_target: tuple[int, int] | None = None,
        fleet_order_target: tuple[str, int, int] | None = None,
        building_target: tuple[int, int, str] | None = None,
        bound_catalog: NativeRecoveredCommandCatalog | None = None,
    ) -> NativeCommandValidation:
        """One automatically selected, typed candidate on the existing game-thread lane.

        No loader, submission, execution, raw pointer or arbitrary field write is
        exposed. Numeric/enum semantics and unresolved object types are skipped.
        """
        request_id = _require_token(request_id, maximum=96, label="request id")
        command_name = _require_token(command_name, maximum=96, label="command name")
        for value in (country_id, leader_id):
            if value is not None and (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not 0 <= value < 0xFFFFFFFF
            ):
                raise NativeRuntimeError("Invalid research probe object id.")
        if type(candidate_index) is not int or not 0 <= candidate_index < (16384 * 4096 if candidate_source == 'native_domain' else 16):
            raise NativeRuntimeError("Invalid research candidate index.")
        if candidate_source not in {"legacy_bounded", "native_domain"} or (
            candidate_source == "native_domain" and leader_id is not None
        ):
            raise NativeRuntimeError("Invalid correlated candidate source or override.")
        catalog = None
        if movement_target is not None and (
            candidate_source != 'native_domain' or command_name != 'fleet_fly_to_coordinates'
            or candidate_index != 0 or country_id is None or len(movement_target) != 2
            or any(type(value) is not int or not 0 <= value < 0xFFFFFFFF for value in movement_target)
        ):
            raise NativeRuntimeError('Invalid exact native movement target.')
        if fleet_order_target is not None and (
            movement_target is not None or candidate_source != 'native_domain'
            or command_name != 'queue_fleet_order_command' or candidate_index != 0 or country_id is None
            or len(fleet_order_target) != 3 or fleet_order_target[0] not in {'jump', 'catapult'}
            or any(type(value) is not int or not 0 <= value < 0xFFFFFFFF for value in fleet_order_target[1:])
        ):
            raise NativeRuntimeError('Invalid exact native fleet order target.')
        if building_target is not None and (
            movement_target is not None or fleet_order_target is not None
            or candidate_source != 'native_domain'
            or command_name != 'add_buildable_to_queue_command' or candidate_index != 0 or country_id is None
            or not isinstance(building_target, tuple) or len(building_target) != 3
            or any(type(value) is not int or not 0 <= value < 0xFFFFFFFF for value in building_target[:2])
            or not isinstance(building_target[2], str)
            or re.fullmatch(r'[A-Za-z0-9_]{1,160}', building_target[2]) is None
        ):
            raise NativeRuntimeError('Invalid exact native building target.')
        attestation_id = hashlib.sha256(request_id.encode("ascii")).hexdigest()
        if candidate_source == "native_domain":
            # New runtimes attest the validating process in the result itself.
            # Older runtimes still require an identity check on both sides.
            catalog = (bound_catalog if bound_catalog and bound_catalog.native_domain_identity else
                       self.describe_recovered_commands(request_id="domain-before-" + attestation_id))
            if not re.fullmatch(r"[0-9a-f]{64}", catalog.sdk_fingerprint) or command_name not in catalog.commands:
                raise NativeRuntimeError("Native-domain catalog identity is incomplete.")
            if candidate_index >= catalog.native_candidate_limit(command_name):
                raise NativeRuntimeError("Loaded native enumerator does not support this candidate index.")
            if movement_target is not None and catalog.native_movement_target_version != 1:
                raise NativeRuntimeError('Loaded Runtime lacks direct native movement target construction.')
            if fleet_order_target is not None and catalog.native_fleet_order_target_version != 1:
                raise NativeRuntimeError('Loaded Runtime lacks owned native fleet order construction.')
            if building_target is not None and catalog.native_building_target_version != 1:
                raise NativeRuntimeError('Loaded Runtime lacks exact native building zone construction.')
        response = self._request(
            request_id=request_id,
            action="validate_recovered_command",
            country_id=0xFFFFFFFF if country_id is None else country_id,
            target_fields=(
                command_name,
                "auto" if leader_id is None else str(leader_id),
                str(candidate_index),
            )
            + ((f'native_building.{building_target[0]}.{building_target[1]}.{building_target[2]}',)
               if building_target is not None else
               (f'native_fleet_order.{fleet_order_target[0]}.{fleet_order_target[1]}.{fleet_order_target[2]}',)
               if fleet_order_target is not None else (f'native_movement.{movement_target[0]}.{movement_target[1]}',)
               if movement_target is not None else ("native_domain",) if candidate_source == "native_domain" else ()),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Generated command validation failed: {response.detail}"
            )
        try:
            result = NativeCommandValidation.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError(
                "Invalid generated command validation result."
            ) from error
        if (
            result.command_name != command_name
            or result.build_id != response.build_id
            or result.candidate_index != candidate_index
            or result.candidate_source != candidate_source
            or (country_id is not None and result.country_id not in (country_id, None))
        ):
            raise NativeRuntimeError("Generated command validation target mismatch.")
        if leader_id is not None and result.constructed_from_generated_metadata:
            selected = [b for b in result.bindings if b.reference_type == "CLeader"]
            if not selected or any(b.value != leader_id for b in selected):
                raise NativeRuntimeError(
                    "Generated command validation target mismatch."
                )
        if movement_target is not None and result.native_is_valid is True and (
            result.parameter_source != 'controlled_fleet_semantic_target_native_point'
            or not result.candidate_identity.startswith(f'native_movement.{movement_target[0]}.{movement_target[1]};')
        ):
            raise NativeRuntimeError('Native movement target correlation failed.')
        if fleet_order_target is not None and result.native_is_valid is True and (
            result.parameter_source != 'controlled_fleet_typed_active_order'
            or not result.candidate_identity.startswith(
                f'native_fleet_order.{fleet_order_target[0]}.{fleet_order_target[1]}.{fleet_order_target[2]};')
        ):
            raise NativeRuntimeError('Native fleet order target correlation failed.')
        if building_target is not None and result.native_is_valid is True and (
            result.parameter_source != 'player_selected_exact_building_zone'
            or not result.candidate_identity.startswith(
                f'native_building.{building_target[0]}.{building_target[1]}.{building_target[2]};')
        ):
            raise NativeRuntimeError('Native building target correlation failed.')
        if catalog is not None and catalog.native_domain_identity:
            if (result.build_id, result.sdk_fingerprint, result.instance_id, result.transport_process_id,
                    result.transport_probe_revision) != (catalog.build_id, catalog.sdk_fingerprint, catalog.instance_id,
                                                         catalog.process_id, catalog.probe_revision):
                raise NativeRuntimeError("Native-domain transport identity changed during validation.")
        elif catalog is not None:
            current = self.describe_recovered_commands(request_id="domain-after-" + attestation_id)
            keys = ("build_id", "sdk_fingerprint", "instance_id", "process_id", "probe_revision")
            if (any(getattr(current, key) != getattr(catalog, key) for key in keys)
                    or result.build_id != catalog.build_id
                    or result.sdk_fingerprint not in ("", catalog.sdk_fingerprint)
                    or result.instance_id not in (0, catalog.instance_id)):
                raise NativeRuntimeError("Native-domain transport identity changed during validation.")
            result = result.model_copy(update={"sdk_fingerprint":catalog.sdk_fingerprint,
                                                "instance_id":catalog.instance_id})
        return result

    def pause_control_status(
        self, *, request_id: str, country_id: int | None = None, world_identity: int | None = None,
        instance_id: int | None = None, token: str | None = None,
    ) -> dict:
        """Windows pause status. A bound session also requests its local event evidence."""
        request_id = _require_token(str(request_id), maximum=96, label="request id")
        session = (country_id, world_identity, instance_id, token)
        if session == (None, None, None, None):
            country_id, fields = 0, ()
        elif country_id is None or world_identity is None or instance_id is None or token is None:
            raise NativeRuntimeError("Pause status event evidence requires a complete session.")
        else:
            fields = self._session_fields(country_id, world_identity, instance_id, token)
        response = self._request(request_id=request_id, action=_PAUSE_CONTROL_STATUS_ACTION, country_id=country_id,
                                 target_fields=fields)
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Pause control status failed: {response.detail}")
        try:
            state = json.loads(response.target_echo)
            if state.get("schema") != "ogas.pause_control.v1":
                raise ValueError("schema")
            return state
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Pause control status returned an invalid payload.") from error

    def capture_observation_save(
        self, *, request_id: str, country_id: int, world_identity: int,
        instance_id: int, token: str,
    ) -> dict:
        """Write one uniquely named current-campaign save under a granted pause.

        Internal platform control, not a model action or an execution grant.
        Current runtimes report state=completed after the engine save flag
        clears. Older runtimes only acknowledge start; their callers still
        observe the completed file before business quotations.
        """
        if not isinstance(request_id, str) or re.fullmatch(r"observation_[0-9a-f]{32}", request_id) is None:
            raise NativeRuntimeError("Invalid observation-save request identity.")
        fields = self._session_fields(country_id, world_identity, instance_id, token)
        response = self._request(request_id=request_id, action="capture_observation_save",
                                 country_id=country_id, target_fields=fields)
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError("Observation save not confirmed: " + response.detail)
        try:
            value = json.loads(response.target_echo)
            if value.get("schema") != "ogas.observation_save.v1" or value.get("name") != "ogas_" + request_id:
                raise ValueError("schema/identity")
            return value
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid observation-save response.") from error

    def pause_control(
        self,
        *,
        request_id: str,
        operation: Literal["grant", "revoke", "pause", "resume"],
        country_id: int,
        world_identity: int,
        instance_id: int,
        token: str,
    ) -> NativeRuntimeResponse:
        """Windows: grant/revoke OGAS pause control for the bound session, or pause/resume the game.

        A pause or resume returns confirmed only after the game's paused state changed; pending means
        the pause command was posted once and its effect was not seen within the runtime's wait.
        """
        request_id = _require_token(request_id, maximum=96, label="request id")
        if operation not in {"grant", "revoke", "pause", "resume"}:
            raise NativeRuntimeError("Invalid pause-control operation.")
        if type(country_id) is not int or not 0 <= country_id <= 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid pause-control country.")
        for value in (world_identity, instance_id):
            if type(value) is not int or not 0 < value <= 0xFFFFFFFFFFFFFFFF:
                raise NativeRuntimeError("Invalid pause-control session identity.")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise NativeRuntimeError("Invalid pause-control token.")
        session = (str(world_identity), str(instance_id), token)
        if operation in {"grant", "revoke"}:
            return self._request(request_id=request_id, action=_PAUSE_CONTROL_GRANT_ACTION, country_id=country_id,
                                 target_fields=(*session, "allow" if operation == "grant" else "revoke"))
        return self._request(request_id=request_id,
                             action=_REQUEST_PAUSE_ACTION if operation == "pause" else _REQUEST_RESUME_ACTION,
                             country_id=country_id, target_fields=session)

    @staticmethod
    def _session_fields(country_id: int, world_identity: int, instance_id: int, token: str) -> tuple[str, ...]:
        if type(country_id) is not int or not 0 <= country_id <= 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid session country.")
        for value in (world_identity, instance_id):
            if type(value) is not int or not 0 < value <= 0xFFFFFFFFFFFFFFFF:
                raise NativeRuntimeError("Invalid session identity.")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise NativeRuntimeError("Invalid session token.")
        return (str(world_identity), str(instance_id), token)

    def player_events(self, *, request_id: str, country_id: int, world_identity: int, instance_id: int,
                      token: str) -> dict:
        """Windows: the local player's open events and which options the game currently allows (read-only)."""
        request_id = _require_token(request_id, maximum=96, label="request id")
        response = self._request(request_id=request_id, action=_INSPECT_PLAYER_EVENTS_ACTION, country_id=country_id,
                                 target_fields=self._session_fields(country_id, world_identity, instance_id, token))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Player events query failed: {response.detail}")
        try:
            state = json.loads(response.target_echo)
            if state.get("schema") != "ogas.player_events.v1":
                raise ValueError("schema")
            return state
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Player events query returned an invalid payload.") from error

    def validate_player_event_option(self, *, request_id: str, country_id: int, world_identity: int,
                                     instance_id: int, token: str, open_event_id: int, option_index: int) -> dict:
        """Construct, ask the game IsValid and destroy; never clone or Post."""
        request_id = _require_token(request_id, maximum=96, label="request id")
        if (type(open_event_id) is not int or not 0 <= open_event_id <= 0xFFFFFFFF
                or type(option_index) is not int or not 0 <= option_index <= 63):
            raise NativeRuntimeError("Invalid player event selector.")
        fields = self._session_fields(country_id, world_identity, instance_id, token)
        response = self._request(request_id=request_id, action=_VALIDATE_PLAYER_EVENT_OPTION_ACTION,
                                 country_id=country_id, target_fields=(*fields, str(open_event_id), str(option_index)))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(f"Player event validation failed: {response.detail}")
        try:
            quote = json.loads(response.target_echo)
            expected = {"schema": "ogas.player_event_quote.v1", "country_id": country_id,
                        "world_identity": world_identity, "instance_id": instance_id,
                        "open_event_id": open_event_id, "option_index": option_index, "post_invoked": False}
            if (any(quote.get(key) != value for key, value in expected.items())
                    or quote.get("post_invoked") is not False
                    or type(quote.get("native_is_valid")) is not bool
                    or type(quote.get("human")) is not int
                    or (quote["human"] < 0 and not (quote["human"] == -1 and quote.get("managed_empire") is True))
                    or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", quote.get("game_date", ""))
                    or not re.fullmatch(r"[0-9a-f]{64}", quote.get("sdk_fingerprint", ""))
                    or not isinstance(quote.get("native_reason"), str)):
                raise ValueError("quote binding")
            return quote
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Player event validation returned an invalid payload.") from error

    def select_player_event_option(self, *, request_id: str, country_id: int, world_identity: int, instance_id: int,
                                   token: str, open_event_id: int, option_index: int,
                                   expected_binding: dict | None = None) -> NativeRuntimeResponse:
        """Windows test instance: answer one open event with one option through the game's own command."""
        request_id = _require_token(request_id, maximum=96, label="request id")
        if type(open_event_id) is not int or not 0 <= open_event_id <= 0xFFFFFFFF or                 type(option_index) is not int or not 0 <= option_index <= 63:
            raise NativeRuntimeError("Invalid player event selector.")
        fields = self._session_fields(country_id, world_identity, instance_id, token)
        guards = ()
        if expected_binding is not None:
            human = expected_binding.get("human")
            date = expected_binding.get("game_date")
            if (type(human) is not int or not -1 <= human <= 0x7FFFFFFF
                    or (human == -1 and expected_binding.get("managed_empire") is not True)
                    or not isinstance(date, str) or not re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", date)):
                raise NativeRuntimeError("Invalid frozen event quote binding.")
            guards = (date, str(human),
                _require_token(expected_binding.get("event_key"), maximum=512, label="event key"),
                _require_token(expected_binding.get("option_key"), maximum=512, label="option key"))
        return self._request(request_id=request_id, action=_SELECT_PLAYER_EVENT_OPTION_ACTION, country_id=country_id,
                             target_fields=(*fields, str(open_event_id), str(option_index), *guards))

    def describe_managed_empire_control(self):
        response = self._request(request_id="managed-cap-" + uuid.uuid4().hex,
            action="describe_managed_empire_control", country_id=0, target_fields=())
        if response.outcome.value != "confirmed":
            raise NativeRuntimeError("Managed capability query rejected: " + response.detail)
        return json.loads(response.target_echo)

    def managed_empire_control(self, *, context, country_id, operation):
        if operation not in {"claim", "status", "pause", "resume", "release", "retry_restore"}:
            raise NativeRuntimeError("Invalid managed-empire operation")
        from .native_session import fields_for
        fields_for(context, "status")
        if type(country_id) is not int or not 0 <= country_id < 0xffffffff:
            raise NativeRuntimeError("Invalid managed Country reference")
        response = self._request(request_id="managed-" + uuid.uuid4().hex,
            action="managed_empire_control", country_id=country_id,
            target_fields=(operation, str(context["world_identity"]), str(context["instance_id"]),
                           str(context["game_date"]), context["token"]))
        if response.outcome.value == "rejected":
            # An explicit native refusal: nothing was registered for this Country.
            raise NativeRuntimePrePostRejection("Managed control rejected: " + response.detail)
        if response.outcome.value != "confirmed":
            raise NativeRuntimeError("Managed control rejected: " + response.detail)
        return json.loads(response.target_echo)

    def research_session(
        self,
        *,
        request_id: str,
        country_id: int,
        operation: Literal[
            "bind",
            "status",
            "actor_status",
            "actor_claim",
            "actor_release",
            "check_pause_constructor",
            "inspect_federation_null",
            "pause",
            "resume",
            "capture_stop",
            "capture_resume",
        ],
        world_identity: int,
        instance_id: int,
        game_date: int,
        token: str,
    ) -> NativeRuntimeResponse:
        """Call the existing research-session control lane without submitting."""

        request_id = _require_token(request_id, maximum=96, label="request id")
        if operation not in {
            "bind",
            "status",
            "actor_status",
            "actor_claim",
            "actor_release",
            "check_pause_constructor",
            "inspect_federation_null",
            "pause",
            "resume",
            "capture_stop",
            "capture_resume",
        }:
            raise NativeRuntimeError("Invalid research-session operation.")
        for value, maximum in (
            (country_id, 0xFFFFFFFF),
            (game_date, 0xFFFFFFFF),
        ):
            if type(value) is not int or not 0 <= value <= maximum:
                raise NativeRuntimeError("Invalid research-session numeric field.")
        for value in (world_identity, instance_id):
            if type(value) is not int or not 0 < value <= 0xFFFFFFFFFFFFFFFF:
                raise NativeRuntimeError("Invalid research-session object identity.")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise NativeRuntimeError("Invalid research-session token.")
        return self._request(
            request_id=request_id,
            action="research_session",
            country_id=country_id,
            target_fields=(
                operation,
                str(world_identity),
                str(instance_id),
                str(game_date),
                token,
            ),
        )

    def submit_native_domain_candidate(
        self,
        *,
        request_id: str,
        country_id: int,
        command_name: str,
        candidate_index: int,
        world_identity: int,
        instance_id: int,
        game_date: int,
        token: str,
        candidate_identity: str,
    ) -> NativeDomainSubmission:
        """Submit one exact current native-domain candidate on the shared lane."""

        request_id = _require_token(request_id, maximum=96, label="request id")
        _require_token(command_name, maximum=96, label="command name")
        if type(candidate_index) is not int or not 0 <= candidate_index < 16384 * 4096:
            raise NativeRuntimeError("Invalid native-domain candidate index.")
        for value, maximum in (
            (country_id, 0xFFFFFFFF),
            (game_date, 0xFFFFFFFF),
        ):
            if type(value) is not int or not 0 <= value <= maximum:
                raise NativeRuntimeError("Invalid native-domain numeric field.")
        for value in (world_identity, instance_id):
            if type(value) is not int or not 0 < value <= 0xFFFFFFFFFFFFFFFF:
                raise NativeRuntimeError("Invalid native-domain object identity.")
        if re.fullmatch(r"[0-9a-f]{64}", token) is None:
            raise NativeRuntimeError("Invalid native-domain session token.")
        if (
            not candidate_identity
            or len(candidate_identity) > 512
            or any(character in candidate_identity for character in "\t\r\n\0")
        ):
            raise NativeRuntimeError("Invalid native-domain candidate identity.")
        response = self._request(
            request_id=request_id,
            action="submit_recovered_command",
            country_id=country_id,
            target_fields=(
                command_name,
                str(candidate_index),
                str(world_identity),
                str(instance_id),
                str(game_date),
                token,
                candidate_identity,
            ),
        )
        if response.outcome == NativeRuntimeOutcome.REJECTED:
            raise NativeRuntimePrePostRejection(response.detail)
        try:
            validation = NativeCommandValidation.model_validate_json(
                response.target_echo
            )
        except (TypeError, ValueError) as error:
            raise NativeRuntimeError(
                "Native-domain submission returned invalid lifecycle evidence."
            ) from error
        if (
            validation.command_name != command_name
            or validation.build_id != response.build_id
            or validation.candidate_index != candidate_index
            or validation.candidate_source != "native_domain"
            or validation.candidate_identity != candidate_identity
            or validation.country_id != country_id
        ):
            raise NativeRuntimeError("Native-domain submission correlation failed.")
        return NativeDomainSubmission(response=response, validation=validation)

    @staticmethod
    def _constraint_target_fields(
        *,
        command_name: str,
        catalog: NativeRecoveredCommandCatalog,
        expected_world: int,
        expected_date: int,
        candidate_identity: str,
        bindings: tuple[NativeProbeBinding, ...],
        country_id: int | None = None,
        constructor: NativeConstructorTransport | None = None,
        validation_only: bool = False,
    ) -> tuple[str, ...]:
        """One strict codec shared by validation and session-bound research."""
        _require_token(command_name, maximum=96, label="command name")
        if (
            catalog.probe_revision < 6
            or command_name not in catalog.commands
            or not re.fullmatch(r"[0-9a-f]{64}", catalog.sdk_fingerprint)
            or not re.fullmatch(r"[0-9a-f]{64}", candidate_identity)
            or type(expected_world) is not int or not 0 < expected_world <= 0xFFFFFFFFFFFFFFFF
            or type(expected_date) is not int or not 0 <= expected_date <= 0xFFFFFFFF
            or (country_id is not None and (type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF))
            or not 1 <= len(bindings) <= 32
            or len({b.field for b in bindings}) != len(bindings)
        ):
            raise NativeRuntimeError("Invalid or unsupported constraint-plan context.")
        if constructor is not None and (catalog.probe_revision < 37
                or not isinstance(constructor,NativeConstructorTransport)
                or constructor.command != command_name or not constructor.matches_bindings(bindings)
                or catalog.qualified_typed_constructors.count(constructor) != 1):
            raise NativeRuntimeError('No exact compiled typed-constructor semantic transport for these inputs.')
        encoded = []
        for binding in bindings:
            _require_token(binding.field, maximum=96, label="recovered field")
            kind = binding.storage_kind
            if kind not in {"ref", "i32", "i64", "u32", "u8", "bool", "definition_pointer", "string", "native_text_value", "reference_array", "game_date32", "definition_member", "buildable_producer", "fleet_order_producer", "diplomatic_proposal", "diplomacy_variant", "ship_design_value"}:
                raise NativeRuntimeError("Unsupported constraint-plan field kind.")
            if kind == "definition_member" and (kind not in catalog.constraint_storage_kinds or not 0 <= binding.value <= 4096):
                raise NativeRuntimeError("Definition member requires runtime support and an index from 0 to 4096.")
            if kind in {"buildable_producer", "fleet_order_producer", "diplomatic_proposal", "diplomacy_variant", "u8"} and kind not in catalog.constraint_storage_kinds:
                raise NativeRuntimeError("Producer and byte-enum bindings require an advertising runtime.")
            expanded = kind in {"string", "native_text_value", "reference_array", "game_date32", "ship_design_value"}
            if expanded and (catalog.probe_revision < 8 or catalog.constraint_codec_version < 2
                             or kind not in catalog.constraint_storage_kinds):
                raise NativeRuntimeError("Expanded constraint bindings require advertised codec 2 and revision 8.")
            if kind != "reference_array" and binding.reference_ids:
                raise NativeRuntimeError("Unexpected reference array values.")
            if kind == "i64" and catalog.probe_revision < 7:
                raise NativeRuntimeError("Signed i64 constraint bindings require probe revision 7.")
            if kind == "definition_pointer":
                value = _require_token(binding.text_value, maximum=128, label="definition key")
            elif kind == "buildable_producer":
                # "<producer>.<object id>.<definition key>": the runtime's exact-build producer resolves it
                value = _require_token(binding.text_value, maximum=160, label="buildable producer selector")
            elif kind == "fleet_order_producer":
                if binding.value != 0 or binding.text_value not in {"repair", "return"}:
                    raise NativeRuntimeError("Fleet order requires a compiled repair/return operation.")
                value = binding.text_value
            elif kind == "diplomatic_proposal":
                if binding.value != 0 or command_name != "diplo_action_propose_command":
                    raise NativeRuntimeError("Diplomatic proposal requires its reviewed command.")
                value = _require_token(binding.text_value, maximum=96, label="diplomatic proposal selector")
            elif kind == "diplomacy_variant":
                if binding.value != 0 or binding.field != "action" or command_name not in {
                        "assign_leader_command", "propose_resolution_command",
                        "add_system_claim_command", "remove_system_claim_command",
                        "freeze_proposed_resolution_command", "veto_resolution_command", "end_senate_session_command",
                        "borrow_diplo_weight_for_resolution_command",
                        "diplo_action_set_defender_war_goal_command",
                        "create_espionage_operation_command", "destroy_espionage_operation_command",
                        "set_espionage_operation_auto_accept_event_command",
                        "track_event_chain_command", "pin_event_chain_command",
                        "track_first_contact_command", "pin_first_contact_command"}:
                    raise NativeRuntimeError("Diplomacy variant requires its reviewed command.")
                value = _require_token(binding.text_value, maximum=96, label="diplomacy variant selector")
            elif kind == "ship_design_value":
                from .ship_design_integration_t378_targets import decode_value, COMMAND
                if (command_name != COMMAND or binding.field != "design" or binding.value
                        or binding.text_value or binding.reference_type):
                    raise NativeRuntimeError("Complete design value belongs only to its reviewed command.")
                decode_value(binding.complete_value)
                value = binding.complete_value
            elif kind in {"string", "native_text_value"}:
                if binding.value != 0:
                    raise NativeRuntimeError("Native text bindings require a zero numeric echo.")
                value = NativeRuntimeParameter(name="native_text", parameter_type="native_text", required=True,
                    description="Recovered native UTF-8 text", maximum_length=512).encode(binding.text_value)
            elif kind == "reference_array":
                if binding.text_value or not binding.reference_ids or binding.value != 0:
                    raise NativeRuntimeError("Inconsistent reference array binding.")
                value = NativeRuntimeParameter(name="native_refs", parameter_type="uint32_array", required=True,
                    description="Recovered native reference array", maximum_items=16).encode(binding.reference_ids)
            else:
                null_mega_site = (command_name == "build_megastructure_command" and
                    ((binding.field == "planet" and binding.reference_type == "CPlanet") or
                     (validation_only and binding.field == "coordinate_origin" and
                      binding.reference_type == "CGalacticObject")) and
                    catalog.build_id == "sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38")
                if binding.text_value or (kind == "ref" and binding.value == 0xFFFFFFFF and not null_mega_site) or (kind == "bool" and binding.value > 1):
                    raise NativeRuntimeError("Invalid constraint-plan field value.")
                if kind == "game_date32" and binding.value != expected_date:
                    raise NativeRuntimeError("Date binding must match the paused fixture date.")
                value = str(binding.value - 0x100000000 if kind == "i32" and binding.value > 0x7FFFFFFF else binding.value)
            encoded.append(f"{binding.field}~{kind}~{value}")
        document = "|".join(encoded)
        if len(document) > 8192:
            raise NativeRuntimeError("Constraint-plan binding document exceeds limit.")
        return (command_name, "auto", "0", constructor.selector if constructor else "constraint_plan", str(expected_world), str(expected_date),
                candidate_identity, catalog.sdk_fingerprint, document, str(catalog.instance_id))

    def validate_constraint_candidate(
        self,
        *,
        request_id: str,
        command_name: str,
        catalog: NativeRecoveredCommandCatalog,
        expected_world: int,
        expected_date: int,
        candidate_identity: str,
        bindings: tuple[NativeProbeBinding, ...],
        country_id: int | None = None,
        constructor: NativeConstructorTransport | None = None,
    ) -> NativeCommandValidation:
        """Generated typed bindings on Idle; never submit, reload or unpause.

        Native SDK gates recheck fields, enum domains, references and lifecycle.
        Matching world/date does not establish complete save-state equivalence.
        """
        _require_token(request_id, maximum=96, label="request id")
        fields = self._constraint_target_fields(command_name=command_name, catalog=catalog,
            expected_world=expected_world, expected_date=expected_date,
            candidate_identity=candidate_identity, bindings=bindings, country_id=country_id, constructor=constructor, validation_only=True)
        response = self._request(
            request_id=request_id, action="validate_recovered_command",
            country_id=0xFFFFFFFF if country_id is None else country_id,
            target_fields=fields,
        )
        return self._constraint_result(response, command_name=command_name, catalog=catalog,
            expected_world=expected_world, expected_date=expected_date,
            candidate_identity=candidate_identity, bindings=bindings, constructor=constructor)

    @staticmethod
    def _constraint_result(response, *, command_name, catalog, expected_world, expected_date,
                           candidate_identity, bindings, constructor=None):
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            if response.outcome == NativeRuntimeOutcome.REJECTED and response.detail in {
                    'runtime_queue_timeout_not_started', 'runtime_queue_capacity_reached',
                    'semantic_batch_budget_not_started', 'semantic_batch_isolated_not_started'}:
                raise NativeValidationNotStarted(response.detail, request_sent=True,
                    evidence=response.model_dump(mode='json'))
            raise NativeRuntimeError(f"Constraint-plan validation failed: {response.detail}")
        try:
            result = NativeCommandValidation.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid constraint-plan validation result.") from error
        if (response.build_id != catalog.build_id or result.build_id != catalog.build_id
                or result.command_name != command_name
                or result.candidate_source != ('native_typed_constructor' if constructor else "constraint_plan")
                or result.candidate_identity != candidate_identity):
            raise NativeRuntimeError("Constraint-plan identity changed.")
        if constructor is not None and (result.constructor_rva != constructor.constructor_rva
                or result.constructor_profile_sha256 != constructor.profile_sha256
                or result.parameter_map_sha256 != constructor.parameter_map_sha256):
            raise NativeRuntimeError('Native constructor identity changed.')
        if result.native_is_valid is not None and (
                result.world_identity != expected_world or result.game_date_before is None
                or result.game_date_after != result.game_date_before
                or result.bindings != bindings):
            raise NativeRuntimeError("Constraint-plan state or populated bindings changed.")
        return result.model_copy(update={"sdk_fingerprint": catalog.sdk_fingerprint,
                                         "instance_id": catalog.instance_id})

    def _validation_target_fields(self, *, catalog, row):
        if row.get('candidate_source') != 'native_domain':
            return self._constraint_target_fields(catalog=catalog, **{k:v for k,v in row.items() if k != 'request_id'})
        required = {'request_id', 'command_name', 'country_id', 'candidate_index', 'candidate_source',
                    'expected_world', 'expected_date'}
        if (set(row) != required or catalog.probe_revision < 25
                or 'native_domain' not in catalog.semantic_validation_sources
                or row['command_name'] not in catalog.native_candidate_commands
                or type(row['candidate_index']) is not int
                or not 0 <= row['candidate_index'] < catalog.native_candidate_limit(row['command_name'])
                or type(row['country_id']) is not int or not 0 <= row['country_id'] < 0xffffffff
                or type(row['expected_world']) is not int or not 0 < row['expected_world'] < 2**64
                or type(row['expected_date']) is not int or not 0 <= row['expected_date'] < 2**32
                or not re.fullmatch(r'[0-9a-f]{64}', catalog.sdk_fingerprint)):
            raise NativeValidationNotStarted('Invalid or unsupported native-domain decision tuple.')
        _require_token(row['request_id'], maximum=96, label='request id')
        _require_token(row['command_name'], maximum=96, label='command name')
        return (row['command_name'], 'auto', str(row['candidate_index']), 'native_domain',
                str(row['expected_world']), str(row['expected_date']), '-', catalog.sdk_fingerprint,
                '-', str(catalog.instance_id))

    def _validation_result(self, response, *, catalog, row):
        if row.get('candidate_source') != 'native_domain':
            return self._constraint_result(response, catalog=catalog,
                **{k:v for k,v in row.items() if k not in {'request_id','country_id'}})
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            if response.outcome == NativeRuntimeOutcome.REJECTED and response.detail in {
                    'runtime_queue_timeout_not_started', 'runtime_queue_capacity_reached',
                    'semantic_batch_budget_not_started', 'semantic_batch_isolated_not_started'}:
                raise NativeValidationNotStarted(response.detail, request_sent=True,
                    evidence=response.model_dump(mode='json'))
            raise NativeRuntimeError('Native-domain decision failed: ' + response.detail)
        result = NativeCommandValidation.model_validate_json(response.target_echo)
        if (response.build_id != catalog.build_id or result.build_id != catalog.build_id
                or result.command_name != row['command_name'] or result.candidate_source != 'native_domain'
                or result.candidate_index != row['candidate_index']
                or result.sdk_fingerprint not in ('', catalog.sdk_fingerprint)
                or result.instance_id not in (0, catalog.instance_id)
                or result.country_id not in (None, row['country_id'])):
            raise NativeRuntimeError('Native-domain decision identity changed.')
        if result.native_is_valid is not None and (
                result.country_id != row['country_id'] or result.world_identity != row['expected_world']
                or result.game_date_before != row['expected_date'] or result.game_date_after != row['expected_date']):
            raise NativeRuntimeError('Native-domain decision state changed.')
        return result.model_copy(update={'sdk_fingerprint':catalog.sdk_fingerprint, 'instance_id':catalog.instance_id})

    def validate_native_candidates(self, *, catalog, requests):
        """One native Provider page in one Idle frame; no Post or transport retry."""
        if (type(requests) is not tuple or not requests or len(requests) > catalog.semantic_validation_batch_limit
                or any(row.get('candidate_source') != 'native_domain' for row in requests)
                or len({row.get('request_id') for row in requests}) != len(requests)):
            raise NativeValidationNotStarted('Invalid native-domain validation page.')
        for row in requests:
            self._validation_target_fields(catalog=catalog, row=row)
        with self._pipeline_lock:
            return self._semantic_validation_batch(catalog=catalog, requests=requests)

    def _semantic_validation_batch(self, *, catalog, requests):
        if catalog.probe_revision < 22 or len(requests) > catalog.semantic_validation_batch_limit:
            raise NativeValidationNotStarted('Semantic validation page exceeds the mapped Runtime limit.')
        if len({(row['expected_world'], row['expected_date']) for row in requests}) != 1:
            raise NativeValidationNotStarted('Semantic validation requires one world/date decision frame.')
        targets = []
        for row in requests:
            fields = self._validation_target_fields(catalog=catalog, row=row)
            country = 0xFFFFFFFF if row.get('country_id') is None else row['country_id']
            targets.extend((row['request_id'], str(country), *fields))
        transport_id = 'validation-set-' + hashlib.sha256('|'.join(r['request_id'] for r in requests).encode()).hexdigest()
        wire = '\t'.join((_PROTOCOL_VERSION, transport_id, 'validate_constraint_candidates', '0', *targets))
        if len(wire.encode('ascii')) > 65_536:
            raise NativeValidationNotStarted('Semantic validation page exceeds the wire budget.')
        try:
            response = self._request(request_id=transport_id, action='validate_constraint_candidates',
                                     country_id=0, target_fields=tuple(targets))
        except NativeRuntimeError:
            recovered = []
            for row in requests:
                country = 0xFFFFFFFF if row.get('country_id') is None else row['country_id']
                cached = self.reconcile_request(request_id=row['request_id'], action='validate_recovered_command',
                    country_id=country, command_name=row['command_name'])
                if cached is None:
                    recovered.append(NativeRuntimeError('Validation result remains uncertain; original request retained'))
                    continue
                try:
                    result = self._validation_result(cached, catalog=catalog, row=row)
                    with self._diagnostic_lock:
                        evidence = next(d for d in reversed(self.request_diagnostics) if d['request_id'] == row['request_id'])
                    frame = NativeValidationFrame.model_validate(evidence['decision_frame'])
                    if (frame.batch_id != hashlib.sha256(wire.encode('ascii')).hexdigest()
                            or (frame.world_identity, frame.game_date) != (row['expected_world'],row['expected_date'])):
                        raise NativeRuntimeError('Recovered semantic frame changed')
                    recovered.append(result.model_copy(update={'decision_frame':frame}))
                except (NativeRuntimeError, ValueError, KeyError) as error:
                    recovered.append(error)
            frames = {r.decision_frame.idle_sequence for r in recovered if not isinstance(r, Exception)}
            if len(frames) > 1:
                raise NativeRuntimeError('Recovered semantic members crossed physical ticks')
            return tuple(recovered)
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            if response.detail in {'runtime_queue_capacity_reached', 'invalid_validation_batch',
                    'invalid_validation_batch_member', 'validation_batch_frame_mismatch'}:
                raise NativeValidationNotStarted(response.detail, request_sent=True,
                    evidence=response.model_dump(mode='json'))
            raise NativeRuntimeError('Semantic validation batch failed: ' + response.detail)
        try:
            envelope = json.loads(response.target_echo)
            if (response.build_id != catalog.build_id or envelope['batch_id'] != hashlib.sha256(wire.encode('ascii')).hexdigest()
                    or len(envelope['results']) != len(requests)):
                raise ValueError('Decision batch identity changed')
            frames, results = [], []
            for row, item in zip(requests, envelope['results'], strict=True):
                if item['request_id'] != row['request_id']:
                    raise ValueError('Decision batch member order changed')
                raw = bytes.fromhex(item['response_hex'])
                reply = self._parse_response(self._decode_line(raw), request_id=row['request_id'],
                    action='validate_recovered_command',
                    country_id=0xFFFFFFFF if row.get('country_id') is None else row['country_id'])
                if reply.detail in {'runtime_queue_timeout_not_started', 'semantic_batch_budget_not_started',
                                    'semantic_batch_isolated_not_started'} and reply.outcome == NativeRuntimeOutcome.REJECTED:
                    results.append(NativeValidationNotStarted(reply.detail, request_sent=True, evidence=item))
                    continue
                if reply.outcome != NativeRuntimeOutcome.CONFIRMED:
                    self.reconcile_request(request_id=row['request_id'], action='validate_recovered_command',
                        country_id=0xFFFFFFFF if row.get('country_id') is None else row['country_id'],
                        command_name=row['command_name'])
                    results.append(NativeRuntimeError('Semantic member uncertain: ' + reply.detail))
                    continue
                frame = NativeValidationFrame.model_validate({k:v for k,v in item.items() if k != 'response_hex'} |
                                                             {'batch_id':envelope['batch_id']})
                if (frame.world_identity, frame.game_date) != (row['expected_world'], row['expected_date']):
                    raise ValueError('Decision frame changed')
                frames.append(frame)
                result = self._validation_result(reply, catalog=catalog, row=row)
                results.append(result.model_copy(update={'decision_frame':frame}))
            if len({(f.idle_sequence, f.world_identity, f.game_date) for f in frames}) > 1:
                raise ValueError('Semantic validation crossed physical ticks')
            return tuple(results)
        except (ValueError, KeyError, TypeError) as error:
            raise NativeRuntimeError('Invalid semantic validation batch response: ' + str(error)) from error

    def validate_constraint_candidates(self, *, catalog: NativeRecoveredCommandCatalog,
                                       requests: tuple[dict, ...], max_in_flight: int = 8):
        """Bounded read/validation wave on the existing lane, never a Post batch.

        Results retain input order and per-request exceptions. A failed wave
        prevents later waves from starting; already admitted requests must be
        reconciled individually. No transport retry or new request IDs here.
        """
        if (type(requests) is not tuple or not 1 <= len(requests) <= 64
                or type(max_in_flight) is not int or not 1 <= max_in_flight <= 8):
            raise NativeValidationNotStarted("Invalid validation pipeline bounds.")
        identities = set()
        for request in requests:
            expected = {"request_id", "command_name", "expected_world", "expected_date",
                        "candidate_identity", "bindings"}
            if not expected <= set(request) or set(request) - expected - {"country_id", "constructor"}:
                raise NativeValidationNotStarted("Invalid validation pipeline fields.")
            try:
                identity = _require_token(request["request_id"], maximum=96, label="request id")
                self._constraint_target_fields(catalog=catalog, **{k: v for k, v in request.items() if k != "request_id"})
            except (NativeRuntimeError, ValueError, TypeError) as error:
                raise NativeValidationNotStarted(str(error)) from error
            if identity in identities:
                raise NativeValidationNotStarted("Duplicate validation request ID.")
            identities.add(identity)
        if catalog.semantic_validation_batch_limit:
            with self._pipeline_lock:
                return self._semantic_validation_batch(catalog=catalog, requests=requests)
        width = min(max_in_flight, catalog.request_pipeline_limit, catalog.request_lane_capacity)
        results = []
        with self._pipeline_lock, ThreadPoolExecutor(max_workers=width) as pool:
            for offset in range(0, len(requests), width):
                futures = []
                for request in requests[offset:offset + width]:
                    try:
                        futures.append(pool.submit(self.validate_constraint_candidate, catalog=catalog, **request))
                    except RuntimeError as error:
                        futures.append(NativeValidationNotStarted(str(error)))
                for future in futures:
                    if isinstance(future, NativeValidationNotStarted):
                        results.append(future)
                        continue
                    try:
                        results.append(future.result())
                    except Exception as error:
                        results.append(error)
                if any(isinstance(result, Exception) or result.status == "call_exception"
                       for result in results[-len(futures):]):
                    results.extend(NativeValidationNotStarted("Validation not started after earlier uncertain wave.")
                                   for _ in requests[offset + width:])
                    break
        return tuple(results)

    def inspect_typed_constructor(
        self, *, request_id: str, command_name: str, catalog: NativeRecoveredCommandCatalog,
        expected_world: int, expected_date: int, candidate_identity: str,
        bindings: tuple[NativeProbeBinding, ...], country_id: int | None = None,
        constructor_rva: int | None = None,
    ) -> NativeTypedConstructorProbe:
        """Exact-profile, IsValid-first constructor ABI experiment; never Post.

        Bindings identify constructor argument ordinals, not recovered object
        offsets. Native Writer comparison establishes field semantics later.
        This result cannot be imported as a generic flat capability contract.
        """
        if (catalog.probe_revision < 18 or not catalog.serialized_body_inspection
                or command_name not in catalog.typed_constructor_experiments):
            raise NativeRuntimeError("Mapped Runtime does not advertise this constructor experiment.")
        profiles = [int(rva) for rva, name in catalog.typed_constructor_profiles.items()
                    if name == command_name and rva.isdecimal() and 0 < int(rva) <= 0xFFFFFFFF]
        if constructor_rva is None and len(profiles) == 1:
            constructor_rva = profiles[0]
        if type(constructor_rva) is not int or constructor_rva not in profiles:
            raise NativeRuntimeError("Select one explicitly advertised constructor overload.")
        if tuple(b.field for b in bindings) != tuple(f"arg_{n}" for n in range(len(bindings))):
            raise NativeRuntimeError("Constructor arguments must be complete and ordered.")
        fields = self._constraint_target_fields(command_name=command_name, catalog=catalog,
            expected_world=expected_world, expected_date=expected_date, candidate_identity=candidate_identity,
            bindings=bindings, country_id=country_id)
        response = self._request(request_id=request_id, action="validate_recovered_command",
            country_id=0xFFFFFFFF if country_id is None else country_id,
            target_fields=(*fields[:3], "typed_constructor_" + str(constructor_rva), *fields[4:]))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id:
            raise NativeRuntimeError("Constructor experiment failed: " + response.detail)
        try:
            result = NativeTypedConstructorProbe.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid constructor experiment response") from error
        if result.status == "typed_constructor_probe_complete" and (
                result.command_name != command_name or result.candidate_identity != candidate_identity
                or result.world_identity != expected_world or result.game_date != expected_date
                or result.constructor_rva != constructor_rva):
            raise NativeRuntimeError("Constructor experiment identity changed")
        return result

    def bind_native_read(self, *, request_id, country_id, controller_country_id, catalog,
                         expected_world, expected_date, token):
        if (catalog.probe_revision < 24 or not catalog.native_object_read_only_grants
                or any(type(v) is not int or not 0 <= v < 0xFFFFFFFF for v in (country_id,controller_country_id))
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xFFFFFFFF
                or not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{64}',token)):
            raise NativeRuntimeError('Invalid read-only session authorization')
        response=self._request(request_id=request_id, action='bind_native_read', country_id=country_id,
            target_fields=(str(controller_country_id),str(expected_world),str(catalog.instance_id),str(expected_date),
                           token,catalog.sdk_fingerprint))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id:
            raise NativeRuntimeError('Read-only session authorization rejected: '+response.detail)
        try:
            result=json.loads(response.target_echo)
            if (result['schema'] != 'ogas.native_read_grant.v1' or result['world_identity'] != expected_world
                    or result['instance_id'] != catalog.instance_id or result['actor_country_id'] != country_id
                    or result['controller_country_id'] != controller_country_id or result['read_only'] is not True
                    or result['submitted'] is not False or result['post_budget'] is not None):
                raise ValueError('Grant identity changed')
        except (ValueError,KeyError,TypeError) as error:
            raise NativeRuntimeError('Invalid native read grant response') from error
        return result

    @staticmethod
    def _object_path_fields(paths):
        if (type(paths) is not tuple or len(paths)>128 or any(type(p) is not tuple or not 1<=len(p)<=64 for p in paths)
                or any(type(t) is not int or not 4<t<=65535 for p in paths for t in p)
                or len(set(paths)) != len(paths)):
            raise NativeRuntimeError('Invalid native token path selectors')
        return '+'.join('/'.join(str(t) for t in p) for p in paths) or '-'

    @staticmethod
    def _object_query_options(catalog, *, output_mode, paths, frozen, authorization, response_budget, time_budget_us):
        path_text=NativeRuntimeClient._object_path_fields(paths)
        if type(frozen) is not bool or authorization not in {'research','read_only'}:
            raise NativeRuntimeError('Invalid native query authorization or date policy')
        if catalog.probe_revision < 24:
            if output_mode!='hash' or paths or not frozen or authorization!='research' or response_budget is not None or time_budget_us is not None:
                raise NativeRuntimeError('Mapped Runtime lacks native state query contract v2')
            return ()
        if output_mode not in catalog.native_object_output_modes:
            raise NativeRuntimeError('Native output mode is not supported by mapped Runtime')
        if authorization=='read_only' and not catalog.native_object_read_only_grants:
            raise NativeRuntimeError('Mapped Runtime lacks read-only authorization')
        response_budget=catalog.native_object_response_budget if response_budget is None else response_budget
        time_budget_us=catalog.native_object_time_budget_us if time_budget_us is None else time_budget_us
        time_limit = max(catalog.native_object_time_budget_us, catalog.native_object_frozen_time_budget_us
                         if frozen and catalog.probe_revision >= 29 else 0)
        if (type(response_budget) is not int or not 4096<=response_budget<=catalog.native_object_response_budget
                or type(time_budget_us) is not int or not 0<time_budget_us<=time_limit):
            raise NativeRuntimeError('Native query time/response budget invalid')
        return (output_mode,path_text,str(response_budget),str(time_budget_us),authorization,'frozen' if frozen else 'running')

    def enumerate_native_references(self, *, request_id, country_id, catalog, expected_world,
                                    expected_date, token, native_type, frozen=True,
                                    authorization='read_only', response_budget=None, time_budget_us=None):
        """Read a typed DB on the existing D2 lane, with no prefix cutoff."""
        from .native_object_state import NativeReferenceDomain
        _require_token(request_id, maximum=96, label='request id')
        _require_token(native_type, maximum=96, label='native object type')
        options = self._object_query_options(catalog, output_mode='hash', paths=(), frozen=frozen,
            authorization=authorization, response_budget=response_budget, time_budget_us=time_budget_us)
        available = (catalog.native_reference_query_types if catalog.probe_revision >= 32
                     else catalog.native_object_query_types)
        if (catalog.probe_revision < 31 or native_type not in available
                or type(country_id) is not int or not 0 <= country_id < 0xffffffff
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xffffffff
                or not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{64}', token)
                or not re.fullmatch(r'[0-9a-f]{64}', catalog.sdk_fingerprint)):
            raise NativeRuntimeError('Mapped Runtime/context lacks complete native reference enumeration')
        response = self._request(request_id=request_id, action='inspect_native_object', country_id=country_id,
            target_fields=(native_type, str(expected_world), str(catalog.instance_id), str(expected_date),
                           token, catalog.sdk_fingerprint, '0', 'enumerate', '-', '0', *options))
        if (response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id
                or response.country_id != country_id):
            raise NativeRuntimeError('Native reference enumeration rejected: '+response.detail)
        try:
            result = NativeReferenceDomain.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError('Invalid native reference domain response') from error
        if (result.native_type != native_type or result.sdk_fingerprint != catalog.sdk_fingerprint
                or result.world_identity != expected_world or result.instance_id != catalog.instance_id
                or result.actor_country_id != country_id or result.authorization != authorization
                or result.frozen_date_required != frozen
                or frozen and result.game_date_before != expected_date
                or len(response.target_echo.encode()) > int(options[2])):
            raise NativeRuntimeError('Native reference enumeration identity changed')
        return result

    def scoped_native_parameters(self, *, request_id, country_id, catalog, expected_world,
                                 expected_date, token, command, field, response_budget=None,
                                 time_budget_us=None):
        """Reuse the D2 read grant and the guarded codec's current-member lookup."""
        from .native_object_state import NativeScopedDomain
        _require_token(request_id, maximum=96, label='request id')
        _require_token(command, maximum=96, label='SDK command')
        _require_token(field, maximum=96, label='SDK field')
        options = self._object_query_options(catalog, output_mode='hash', paths=(), frozen=True,
            authorization='read_only', response_budget=response_budget, time_budget_us=time_budget_us)
        if (catalog.probe_revision < 35 or not catalog.native_scoped_parameter_queries
                or type(country_id) is not int or not 0 <= country_id < 0xffffffff
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xffffffff
                or not isinstance(token,str) or not re.fullmatch(r'[0-9a-f]{64}',token)
                or not re.fullmatch(r'[0-9a-f]{64}',catalog.sdk_fingerprint)):
            raise NativeRuntimeError('Mapped Runtime/context lacks current scoped parameter queries')
        response = self._request(request_id=request_id, action='inspect_native_object', country_id=country_id,
            target_fields=(command,str(expected_world),str(catalog.instance_id),str(expected_date),token,
                catalog.sdk_fingerprint,str(country_id),'scoped_ids',field,'0',*options))
        if (response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id
                or response.country_id != country_id):
            raise NativeRuntimeError('Native scoped parameter query rejected: '+response.detail)
        try:
            result = NativeScopedDomain.model_validate_json(response.target_echo)
        except (ValueError,TypeError) as error:
            raise NativeRuntimeError('Invalid native scoped parameter response') from error
        if ((result.native_type,result.accessor,result.world_identity,result.instance_id,
             result.game_date_before,result.sdk_fingerprint,result.actor_country_id) !=
                (command,field,expected_world,catalog.instance_id,expected_date,catalog.sdk_fingerprint,country_id)
                or len(response.target_echo.encode()) > int(options[2])):
            raise NativeRuntimeError('Native scoped parameter identity changed')
        return result

    def inspect_native_navigation(
        self, *, request_id: str, country_id: int, catalog: NativeRecoveredCommandCatalog,
        expected_world: int, expected_date: int, token: str, fleet_id: int,
        destination_system_id: int,
    ):
        """Research-qualified native path query. Does not create an executable offer."""
        from .native_navigation import NativeNavigation

        _require_token(request_id, maximum=96, label="request id")
        if (catalog.native_navigation_query_version != 1
                or catalog.build_id not in {
                    '121ecb516cbc5f1d39917fbcc36620534384e2c2',
                    'd949b9e3c0f5b849e57bfcdd477c2eb9e4f20a46',
                }
                or any(type(v) is not int or not 0 <= v < 0xFFFFFFFF
                       for v in (country_id, fleet_id, destination_system_id, expected_date))
                or type(expected_world) is not int or expected_world <= 0
                or not isinstance(token, str) or not re.fullmatch(r'[0-9a-f]{64}', token)):
            raise NativeRuntimeError('Unqualified native navigation context')
        options = self._object_query_options(catalog, output_mode='hash', paths=(), frozen=True,
            authorization='research', response_budget=524288, time_budget_us=2_000_000)
        response = self._request(request_id=request_id, action='inspect_native_object', country_id=country_id,
            target_fields=('CFleet', str(expected_world), str(catalog.instance_id), str(expected_date),
                           token, catalog.sdk_fingerprint, str(fleet_id), 'navigation',
                           str(destination_system_id), '0', *options))
        if (response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id
                or response.country_id != country_id):
            raise NativeRuntimeError('Native navigation rejected: ' + response.detail)
        if len(response.target_echo.encode('utf-8')) > 524288:
            raise NativeRuntimeError('Native navigation response budget exceeded')
        result = NativeNavigation.model_validate_json(response.target_echo)
        if (result.reference != fleet_id or result.destination_system_id != destination_system_id
                or result.world_identity != expected_world or result.instance_id != catalog.instance_id
                or result.actor_country_id != country_id or result.game_date_before != expected_date
                or result.sdk_fingerprint != catalog.sdk_fingerprint):
            raise NativeRuntimeError('Native navigation identity changed')
        return result

    def inspect_native_object(
        self, *, request_id: str, country_id: int, catalog: NativeRecoveredCommandCatalog,
        expected_world: int, expected_date: int, token: str, native_type: str,
        reference: int | None, operation: Literal["resolve", "accessor", "serialize", "serialize_root"] = "serialize",
        accessor: str = "-", max_bytes: int = 8192,
        output_mode: Literal['hash','full','paths','text'] = 'hash', paths: tuple[tuple[int,...],...] = (),
        frozen: bool = True, authorization: Literal['research','read_only'] = 'research',
        response_budget: int | None = None, time_budget_us: int | None = None,
    ) -> NativeObjectState:
        """Read current native state; never authorizes a Command or accepts an address."""
        _require_token(request_id, maximum=96, label="request id")
        _require_token(native_type, maximum=96, label="native object type")
        root = operation == 'serialize_root'
        selector = operation == 'accessor' and accessor == 'nearest_shipyard_queue_ref'
        if selector and (catalog.probe_revision < 44 or authorization != 'research' or not frozen
                         or native_type != 'CFleet'):
            raise NativeRuntimeError('Native selector requires a qualified frozen research Runtime')
        selector_profile = None
        if selector:
            matches = [p for p in catalog.native_parameter_selectors
                       if p.receiver_type == native_type and p.accessor == accessor]
            if len(matches) != 1:
                raise NativeRuntimeError('Native selector requires one current Runtime profile')
            selector_profile = matches[0]
        serialized_operation = operation in {'serialize', 'serialize_root'}
        query_types = catalog.native_world_root_query_types if root else catalog.native_object_query_types
        options=self._object_query_options(catalog,output_mode=output_mode,paths=paths,frozen=frozen,
            authorization=authorization,response_budget=response_budget,time_budget_us=time_budget_us)
        if (catalog.probe_revision < (41 if root else 19) or native_type not in query_types
                or type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF
                or root and reference is not None
                or not root and (type(reference) is not int or not 0 <= reference < 0xFFFFFFFF)
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xFFFFFFFF
                or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token)
                or not re.fullmatch(r"[0-9a-f]{64}", catalog.sdk_fingerprint)
                or operation not in {"resolve", "accessor", "serialize", "serialize_root"}
                or type(max_bytes) is not int
                or serialized_operation and not 0 < max_bytes <= catalog.native_object_query_max_bytes
                or not serialized_operation and max_bytes != 0
                or operation != "accessor" and accessor != "-"
                or operation == "accessor" and accessor not in {
                    "owner_ref", "controller_ref", "nearest_shipyard_queue_ref"}):
            raise NativeRuntimeError("Invalid or unsupported native object query context.")
        if (output_mode=='paths') != bool(paths) or not serialized_operation and output_mode!='hash':
            raise NativeRuntimeError('Native path output requires serialize and explicit token paths')
        response = self._request(
            request_id=request_id, action="inspect_native_object", country_id=country_id,
            target_fields=(native_type, str(expected_world), str(catalog.instance_id), str(expected_date),
                           token, catalog.sdk_fingerprint, '0' if root else str(reference), operation, accessor, str(max_bytes), *options))
        if (response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id
                or response.country_id != country_id):
            raise NativeRuntimeError("Native object query rejected: " + response.detail)
        try:
            result = NativeObjectState.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid native object query response.") from error
        if (result.native_type != native_type or result.reference != reference or result.operation != operation
                or result.accessor != accessor or result.sdk_fingerprint != catalog.sdk_fingerprint
                or result.world_identity != expected_world or result.instance_id != catalog.instance_id
                or frozen and (result.game_date_before != expected_date or result.game_date_after != expected_date)
                or result.output_mode != output_mode
                or catalog.probe_revision>=24 and result.schema_version!='ogas.native_object.v2'
                or options and len(response.target_echo.encode('utf-8'))>int(options[2])
                or result.schema_version.endswith('v2') and (result.frozen_date_required!=frozen
                    or result.authorization!=authorization or result.actor_country_id!=country_id)
                or any(s.path not in paths for s in result.selections) or any(p not in paths for p in result.missing_paths)
                or serialized_operation and result.max_bytes != max_bytes or result.parameter_selectors):
            raise NativeRuntimeError("Native object query identity changed.")
        if selector_profile is not None and (
                result.function_rva != selector_profile.function_rva
                or result.value_type != selector_profile.result_type + '_ref'):
            raise NativeRuntimeError('Native selector differs from its current Runtime profile')
        return result

    def inspect_native_objects(
        self, *, request_id: str, country_id: int, catalog: NativeRecoveredCommandCatalog,
        expected_world: int, expected_date: int, token: str,
        objects: tuple[tuple[str, int | None], ...], max_bytes_per_object: int = 4096,
        output_mode: Literal['hash','full','paths','text'] = 'hash',
        paths_by_type: dict[str,tuple[tuple[int,...],...]] | None = None,
        paths_by_object: dict[tuple[str,int | None],tuple[tuple[int,...],...]] | None = None,
        selectors_by_object: dict[tuple[str,int],tuple[str,...]] | None = None,
        frozen: bool = True, authorization: Literal['research','read_only'] = 'research',
        response_budget: int | None = None, time_budget_us: int | None = None,
    ) -> NativeObjectBatch:
        """One game-thread window, including explicit world roots from revision 42."""
        _require_token(request_id, maximum=96, label="request id")
        options=self._object_query_options(catalog,output_mode=output_mode,paths=(),frozen=frozen,
            authorization=authorization,response_budget=response_budget,time_budget_us=time_budget_us)
        modern=catalog.probe_revision>=24
        if (catalog.probe_revision < 20 or type(objects) is not tuple
                or not objects or not modern and len(objects)>catalog.native_object_query_batch_max_objects
                or any(type(item) is not tuple or len(item) != 2 for item in objects)
                or any(type(kind) is not str or (
                    catalog.probe_revision < 42 or kind not in catalog.native_world_root_query_types
                    if ref is None else kind not in catalog.native_object_query_types
                        or type(ref) is not int or not 0 <= ref < 0xFFFFFFFF) for kind, ref in objects)
                or len(set(objects)) != len(objects)
                or type(max_bytes_per_object) is not int or max_bytes_per_object <= 0
                or max_bytes_per_object > catalog.native_object_query_max_bytes
                or not modern and max_bytes_per_object * len(objects) > catalog.native_object_query_max_bytes
                or type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xFFFFFFFF
                or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token)
                or not re.fullmatch(r"[0-9a-f]{64}", catalog.sdk_fingerprint)):
            raise NativeRuntimeError("Invalid or unsupported native object batch context.")
        paths_by_type={} if paths_by_type is None else paths_by_type
        if (not isinstance(paths_by_type,dict) or (output_mode=='paths') != bool(paths_by_type)
                or paths_by_type and set(paths_by_type)!={kind for kind,_ in objects}):
            raise NativeRuntimeError('Batch paths must cover exactly the selected object types')
        paths_by_object = {} if paths_by_object is None else paths_by_object
        if (not isinstance(paths_by_object,dict) or set(paths_by_object)-set(objects)
                or paths_by_object and (output_mode!='paths' or catalog.probe_revision<33)):
            raise NativeRuntimeError('Object path overrides require selected objects and grouped path transport')
        selectors_by_object = {} if selectors_by_object is None else selectors_by_object
        profiles = {(p.receiver_type,p.accessor):p for p in catalog.native_parameter_selectors}
        if (not isinstance(selectors_by_object,dict) or set(selectors_by_object)-set(objects)
                or len(profiles) != len(catalog.native_parameter_selectors)
                or selectors_by_object and (catalog.probe_revision < 45 or not frozen)):
            raise NativeRuntimeError('Native parameter selectors require a qualified frozen batch')
        for (kind,ref), names in selectors_by_object.items():
            if (ref is None or type(names) is not tuple or not 0 < len(names) <= 8
                    or any(type(name) is not str for name in names) or len(set(names)) != len(names)
                    or any((kind,name) not in profiles or profiles[kind,name].research_only
                           and authorization != 'research' for name in names)):
                raise NativeRuntimeError('Native parameter selector profile or authority is unqualified')
        object_paths = {item:paths_by_object.get(item,paths_by_type.get(item[0],())) for item in objects}
        encoded={kind:self._object_path_fields(paths) for kind,paths in paths_by_type.items()}
        encoded_objects = {item:self._object_path_fields(paths) for item,paths in object_paths.items()}
        if any(value=='-' for value in encoded.values()):
            raise NativeRuntimeError('Empty native batch path selector')
        if output_mode=='paths' and any(value=='-' for value in encoded_objects.values()):
            raise NativeRuntimeError('Empty native object path override')
        if catalog.probe_revision >= 33:
            groups = []
            previous = None
            for kind, ref in objects:
                names = selectors_by_object.get((kind,ref),())
                descriptor = kind + ('!' + '+'.join(names) if names else '')
                descriptor += '~'+encoded_objects[kind,ref] if encoded else ''
                selector = '@' if ref is None else str(ref)
                if descriptor == previous:
                    groups[-1][1].append(selector)
                else:
                    groups.append((descriptor, [selector]))
                    previous = descriptor
            selectors = ('v3;' if selectors_by_object else 'v2;') + ';'.join(
                kind+':'+ '+'.join(refs) for kind,refs in groups)
            selector_budget = 60000
        else:
            selectors = ",".join(f"{kind}:{ref}" + ('~'+encoded[kind] if encoded else '') for kind, ref in objects)
            selector_budget = 32768
        if len(objects)>16384 or len(selectors)>selector_budget:
            raise NativeRuntimeError('Native object selectors exceed request wire budget')
        response = self._request(
            request_id=request_id, action="inspect_native_objects", country_id=country_id,
            target_fields=("batch", str(expected_world), str(catalog.instance_id), str(expected_date),
                           token, catalog.sdk_fingerprint, selectors, "serialize", "-", str(max_bytes_per_object), *options))
        if (response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id
                or response.country_id != country_id):
            raise NativeRuntimeError("Native object batch rejected: " + response.detail)
        try:
            result = NativeObjectBatch.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid native object batch response.") from error
        expected_objects=objects[:result.completed_count] if modern else objects
        expected_schema = 'ogas.native_objects.v3' if catalog.probe_revision >= 34 else 'ogas.native_objects.v2'
        if (modern and (result.schema_version!=expected_schema
                or len(response.target_echo.encode('utf-8'))>int(options[2])
                or result.requested_count!=len(objects) or result.world_identity!=expected_world
                or result.instance_id!=catalog.instance_id or result.actor_country_id!=country_id
                or result.sdk_fingerprint!=catalog.sdk_fingerprint or frozen and result.game_date!=expected_date
                or result.response_budget!=int(options[2]) or result.time_budget_us!=int(options[3]))
                or tuple((item.native_type, item.reference) for item in result.objects) != expected_objects
                or any(item.sdk_fingerprint != catalog.sdk_fingerprint or item.world_identity != expected_world
                       or item.instance_id != catalog.instance_id or frozen and item.game_date_before != expected_date
                       or item.operation != ('serialize_root' if item.reference is None else 'serialize')
                       or item.max_bytes != max_bytes_per_object or item.output_mode!=output_mode
                       or modern and (item.schema_version != ('ogas.native_object.v2' if item.resolved
                                                              else 'ogas.native_object_unresolved.v1')
                                      or item.actor_country_id!=country_id or item.authorization!=authorization
                                      or item.frozen_date_required!=frozen)
                       or item.resolved and (any(s.path not in object_paths[item.native_type,item.reference] for s in item.selections)
                           or any(p not in object_paths[item.native_type,item.reference] for p in item.missing_paths))
                       for item in result.objects)):
            raise NativeRuntimeError("Native object batch identity changed.")
        for item in result.objects:
            if not item.resolved:
                continue
            requested = selectors_by_object.get((item.native_type,item.reference),())
            if tuple(selection.accessor for selection in item.parameter_selectors) != requested:
                raise NativeRuntimeError('Native parameter selectors differ from the explicit request')
            for selection in item.parameter_selectors:
                profile = profiles[item.native_type,selection.accessor]
                if (selection.function_rva != profile.function_rva
                        or selection.value_type != profile.result_type+'_ref'
                        or selection.research_only != profile.research_only):
                    raise NativeRuntimeError('Native parameter selector returned a different compiled profile')
        return result

    def inspect_serialized_command(
        self, *, request_id: str, command_name: str, country_id: int,
        catalog: NativeRecoveredCommandCatalog, expected_world: int, expected_date: int,
        token: str, body_hex: str, check_validity: bool = True,
        provenance: Literal["untrusted", "captured_native_writer"] = "untrusted",
        capture_sha256: str | None = None,
        affordance_family: Literal["economy_can_buy", "tradition_is_possible"] | None = None,
    ) -> NativeBodyInspection:
        """Explicitly armed, frozen Headless research; no Post/Execute route.

        Raw bodies are not parameters accepted by the Broker or an Application.
        The native grant and identity are checked again on the game thread.
        Untrusted inputs are diagnostic-only and always use IsValid-first in
        a disposable process. Native provenance is hash-bound but is supplied
        by the authorized research coordinator, not inferred from arbitrary hex.
        """
        _require_token(request_id, maximum=96, label="request id")
        _require_token(command_name, maximum=96, label="command name")
        if affordance_family is not None and (affordance_family not in {"economy_can_buy", "tradition_is_possible"}
                or catalog.probe_revision < 17 or affordance_family not in catalog.qualified_affordance_families
                or check_validity is not True):
            raise NativeRuntimeError("Qualified affordance family not available in this research Runtime.")
        digest = hashlib.sha256(bytes.fromhex(body_hex)).hexdigest() if (
            isinstance(body_hex, str) and len(body_hex)%2 == 0 and re.fullmatch(r"[0-9a-f]{4,5120}", body_hex)) else None
        if (catalog.probe_revision < 15 or not catalog.serialized_body_inspection
                or command_name not in catalog.commands
                or type(country_id) is not int or not 0 <= country_id < 0xFFFFFFFF
                or type(expected_world) is not int or expected_world <= 0
                or type(expected_date) is not int or not 0 <= expected_date <= 0xFFFFFFFF
                or not isinstance(token, str) or not re.fullmatch(r"[0-9a-f]{64}", token)
                or not re.fullmatch(r"[0-9a-f]{64}", catalog.sdk_fingerprint)
                or not isinstance(body_hex, str) or not 4 <= len(body_hex) <= 5120
                or len(body_hex)%2 or not re.fullmatch(r"[0-9a-f]+", body_hex)
                or type(check_validity) is not bool
                or provenance not in {"untrusted", "captured_native_writer"}
                or provenance == "untrusted" and (not check_validity or capture_sha256 is not None)
                or provenance == "captured_native_writer" and capture_sha256 != digest):
            raise NativeRuntimeError("Invalid serialized-body research context or body.")
        response = self._request(request_id=request_id, action="inspect_serialized_command", country_id=country_id,
            target_fields=(command_name, str(expected_world), str(catalog.instance_id), str(expected_date),
                           token, catalog.sdk_fingerprint, body_hex, "read_validate" if check_validity else "read_only",
                           provenance, capture_sha256 if capture_sha256 is not None else "-")
                          + ((affordance_family,) if affordance_family is not None else ()))
        if response.outcome != NativeRuntimeOutcome.CONFIRMED or response.build_id != catalog.build_id:
            raise NativeRuntimeError("Serialized-body inspection rejected: "+response.detail)
        try:
            result = NativeBodyInspection.model_validate_json(response.target_echo)
        except (ValueError, TypeError) as error:
            raise NativeRuntimeError("Invalid serialized-body inspection response.") from error
        if (response.country_id != country_id or result.world_identity != expected_world
                or result.instance_id != catalog.instance_id or result.game_date_before != expected_date
                or result.game_date_after != expected_date
                or result.status == "reader_probe_complete" and (
                    result.input_body_hex != body_hex or result.destroyed is not True
                    or result.validated_object != "native_reader"
                    or result.body_provenance != provenance or result.provenance_sha256 != digest
                    or provenance == "untrusted" and (result.native_is_valid is None
                        or result.native_is_valid is False and result.writer_invoked)
                    or check_validity and result.native_is_valid is None)):
            raise NativeRuntimeError("Serialized-body inspection identity changed.")
        if catalog.probe_revision >= 43 and result.status == 'reader_probe_complete' and (
                result.construction_attestation_revision != 1 or result.construction_source != 'captured_reader'
                or result.command_name != command_name or not result.class_name
                or result.build_id != catalog.build_id or result.sdk_fingerprint != catalog.sdk_fingerprint
                or result.country_id != country_id or not result.structure_checked or not result.constructed
                or result.is_valid_first != check_validity or not result.vtable_rva
                or not result.object_size or not result.deleting_destructor_rva):
            raise NativeRuntimeError('Serialized-body construction attestation changed.')
        observed = result.affordance_observation
        if (observed is not None and affordance_family is None
                or observed is not None and observed.called and (observed.family != affordance_family
                    or observed.country_id != country_id or result.reader_validate_ns is None)
                or affordance_family is not None and result.status == "reader_probe_complete" and observed is None):
            raise NativeRuntimeError("Qualified affordance observation context changed.")
        return result.model_copy(update={"body_sha256": hashlib.sha256(bytes.fromhex(body_hex)).hexdigest()})

    def probe_hire_leader(
        self, *, request_id: str, country_id: int, leader_id: int
    ) -> NativeCommandValidation:
        return self.validate_recovered_command(
            request_id=request_id,
            command_name="hire_leader",
            country_id=country_id,
            leader_id=leader_id,
        )

    def inspect_pending_diplomatic_actions(
        self,
        *,
        request_id: str,
        country_id: int,
    ) -> NativePendingDiplomaticActionState:
        """Read pending diplomacy IDs and responses without changing game state."""

        request_id = _require_token(str(request_id), maximum=96, label="request id")
        if country_id < 0 or country_id > 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid country id for native runtime protocol.")
        response = self._request(
            request_id=request_id,
            action=_INSPECT_PENDING_DIPLOMATIC_ACTIONS_ACTION,
            country_id=country_id,
            target_fields=(),
        )
        if response.outcome != NativeRuntimeOutcome.CONFIRMED:
            raise NativeRuntimeError(
                f"Pending-diplomacy state query failed: {response.detail}"
            )
        try:
            state = NativePendingDiplomaticActionState.model_validate_json(
                response.target_echo
            )
        except (ValueError, TypeError, json.JSONDecodeError) as error:
            raise NativeRuntimeError(
                "Native runtime returned invalid pending-diplomacy state."
            ) from error
        if state.country_id != country_id:
            raise NativeRuntimeError(
                "Native pending-diplomacy state belongs to a different country."
            )
        return state

    def execute(
        self,
        *,
        request_id: str,
        action_type: str,
        action_version: int,
        country_id: int,
        target: Mapping[str, Any],
    ) -> NativeRuntimeResponse:
        """Encode one reviewed semantic target using runtime-declared ordering."""

        request_id = _require_token(str(request_id), maximum=96, label="request id")
        action_type = _require_token(str(action_type), maximum=64, label="action type")
        if country_id < 0 or country_id > 0xFFFFFFFF:
            raise NativeRuntimeError("Invalid country id for native runtime protocol.")
        try:
            tool = self.describe_tools().get(action_type, action_version)
        except KeyError as error:
            raise NativeRuntimeError(str(error)) from error
        fields: list[str] = []
        for parameter in tool.parameters:
            value = target.get(parameter.name)
            if parameter.name not in target or value is None:
                if parameter.required:
                    raise NativeRuntimeError(
                        f"Missing runtime parameter {parameter.name!r}."
                    )
                fields.append("")
                continue
            fields.append(parameter.encode(value))
        return self._request(
            request_id=request_id,
            action=action_type,
            country_id=country_id,
            target_fields=tuple(fields),
        )

    # Compatibility wrappers remain private to the backend migration. New
    # action implementations use execute() and need no Python dispatch branch.
    def stop_research(
        self,
        *,
        request_id: str,
        country_id: int,
        technology_id: str,
    ) -> NativeRuntimeResponse:
        if (
            not technology_id
            or len(technology_id) > 160
            or _TECHNOLOGY_RE.fullmatch(technology_id) is None
        ):
            raise NativeRuntimeError(
                "Invalid technology id for native runtime protocol."
            )
        return self.execute(
            request_id=request_id,
            action_type="stop_research",
            action_version=1,
            country_id=country_id,
            target={"technology_id": technology_id},
        )

    def move_fleet(
        self,
        *,
        request_id: str,
        country_id: int,
        fleet_id: int,
        destination_system_id: int,
    ) -> NativeRuntimeResponse:
        return self.execute(
            request_id=request_id,
            action_type="move_fleet",
            action_version=1,
            country_id=country_id,
            target={
                "fleet_id": fleet_id,
                "destination_system_id": destination_system_id,
            },
        )

    def attack_fleet(
        self,
        *,
        request_id: str,
        country_id: int,
        fleet_id: int,
        target_fleet_id: int,
    ) -> NativeRuntimeResponse:
        return self.execute(
            request_id=request_id,
            action_type="attack_fleet",
            action_version=1,
            country_id=country_id,
            target={"fleet_id": fleet_id, "target_fleet_id": target_fleet_id},
        )
