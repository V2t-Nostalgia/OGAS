"""Bounded, context-bound read-only results from the native game-thread lane."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
import re
import struct
import math
from types import MappingProxyType
from typing import Mapping
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from iag.core.contracts import FrozenContract
from iag.stellaris.execution.native_sdk import catalog_fingerprint
from iag.stellaris.execution.serialized_scope import tokens


class NativePathSelection(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    path: tuple[int, ...] = Field(min_length=1, max_length=64)
    begin: int = Field(ge=0)
    end: int = Field(gt=0)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    data_hex: str = Field(max_length=1048576)

    @model_validator(mode="after")
    def verify(self):
        if (any(not 4 < token <= 65535 for token in self.path) or self.end <= self.begin
                or len(self.data_hex) % 2 or not re.fullmatch(r'[0-9a-f]+', self.data_hex)):
            raise ValueError('Invalid native path selection')
        data = bytes.fromhex(self.data_hex)
        if len(data) != self.end-self.begin or hashlib.sha256(data).hexdigest() != self.sha256:
            raise ValueError('Native selection range/hash changed')
        return self


class NativeObjectTiming(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    writer_ns: int = Field(ge=0)
    digest_ns: int = Field(ge=0)
    projection_ns: int = Field(ge=0)
    encoding_ns: int = Field(ge=0)


class NativeQualifiedAccessor(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    accessor: Literal['owner_ref', 'controller_ref', 'is_mobile', 'is_space_station',
                      'has_branch_office', 'branch_office_owner_ref', 'nearest_shipyard_queue_ref']
    value: int = Field(ge=0, le=0xffffffff)
    value_type: Literal['CCountry_ref', 'CConstructionQueue_ref', 'bool']
    function_rva: int | None = Field(default=None, gt=0)
    member_name: Literal['native_object_owner_ref'] | None = None
    member_offset: int | None = Field(default=None, ge=0)
    member_width: Literal[4] | None = None

    @model_validator(mode='after')
    def verify_type(self):
        predicate = self.accessor in {'is_mobile','is_space_station','has_branch_office'}
        expected = ('bool' if predicate else 'CConstructionQueue_ref'
                    if self.accessor == 'nearest_shipyard_queue_ref' else 'CCountry_ref')
        if (self.value_type != expected
                or predicate and self.value not in (0,1)):
            raise ValueError('Qualified getter result differs from its native return type')
        member_fields = (self.member_name, self.member_offset, self.member_width)
        if any(value is not None for value in member_fields):
            if (self.accessor != 'owner_ref' or self.value_type != 'CCountry_ref'
                    or self.function_rva is not None
                    or any(value is None for value in member_fields)):
                raise ValueError('Invalid recovered owner member provenance')
        elif self.function_rva is None:
            raise ValueError('Qualified getter requires its function RVA')
        return self


class NativeParameterSelectorProfile(FrozenContract):
    """An explicitly requested native parameter source, not an ownership rule."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    receiver_type: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    accessor: str = Field(pattern=r'^[a-z][a-z0-9_]*$', max_length=96)
    result_type: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    function_rva: int = Field(gt=0)
    research_only: bool


class NativeParameterSelection(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    accessor: str = Field(pattern=r'^[a-z][a-z0-9_]*$', max_length=96)
    value: int = Field(ge=0, le=0xffffffff)
    value_type: str = Field(pattern=r'^C[A-Za-z0-9_]+_ref$')
    function_rva: int = Field(gt=0)
    research_only: bool
    elapsed_ns: int = Field(ge=0)


class NativeWorldRootProof(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    kind: Literal['game_state_persistent_member']
    token: int = Field(gt=4, le=65535)
    writer_load_rva: int = Field(gt=0)
    consumer_rva: int = Field(gt=0)
    vtable_rva: int = Field(gt=0)


class NativeObjectState(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["ogas.native_object.v1", "ogas.native_object.v2"] = Field(alias="schema")
    native_type: str
    reference: int | None = Field(ge=0, lt=0xFFFFFFFF)
    operation: Literal["resolve", "accessor", "serialize", "serialize_root"]
    world_root: NativeWorldRootProof | None = None
    accessor: str
    sdk_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0, le=0xFFFFFFFF)
    game_date_after: int = Field(ge=0, le=0xFFFFFFFF)
    tick: int | None = Field(default=None, gt=0)
    actor_country_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    frozen_date_required: bool | None = None
    authorization: Literal['research', 'read_only'] | None = None
    resolved: Literal[True]
    submitted: Literal[False]
    elapsed_ns: int = Field(ge=0)
    value: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    value_type: Literal["CCountry_ref", "CConstructionQueue_ref", "bool"] | None = None
    function_rva: int | None = Field(default=None, gt=0)
    encoding: Literal["cbinwriter_members", "cwriter_text_members"] | None = None
    total_bytes: int | None = Field(default=None, ge=0, le=16 * 1024 * 1024)
    returned_bytes: int | None = Field(default=None, ge=0, le=4 * 1024 * 1024)
    max_bytes: int | None = Field(default=None, gt=0, le=4 * 1024 * 1024)
    effective_max_bytes: int | None = Field(default=None, gt=0, le=4 * 1024 * 1024)
    truncated: bool | None = None
    sha256: str | None = None
    prefix_sha256: str | None = None
    data_hex: str | None = Field(default=None, max_length=8 * 1024 * 1024)
    output_mode: Literal['hash', 'full', 'paths', 'text'] = 'hash'
    expected_size_ceiling: int | None = Field(default=None, gt=0, le=16*1024*1024)
    previous_observed_bytes: int | None = Field(default=None, ge=0)
    profile_size_exceeded: bool | None = None
    matched_paths: int | None = Field(default=None, ge=0)
    selections: tuple[NativePathSelection, ...] = ()
    missing_paths: tuple[tuple[int, ...], ...] = ()
    timing: NativeObjectTiming | None = None
    qualified_accessors: tuple[NativeQualifiedAccessor, ...] = ()
    parameter_selectors: tuple[NativeParameterSelection, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def verify_content(self):
        root = self.operation == 'serialize_root'
        serialized_operation = self.operation in {'serialize', 'serialize_root'}
        if (root and (self.reference is not None or self.world_root is None
                      or self.schema_version != 'ogas.native_object.v2')
                or not root and (self.reference is None or self.world_root is not None)):
            raise ValueError('World roots are context-bound managers, never typed references')
        if (self.qualified_accessors and self.operation != 'serialize'
                or len({a.accessor for a in self.qualified_accessors}) != len(self.qualified_accessors)):
            raise ValueError('Qualified getters must be distinct and tied to a serialization snapshot')
        if (self.native_type != 'CFleet'
                and any(a.member_name is not None for a in self.qualified_accessors)):
            raise ValueError('Recovered owner member requires CFleet')
        if self.parameter_selectors and (
                self.operation != 'serialize' or self.schema_version != 'ogas.native_object.v2'
                or self.frozen_date_required is not True
                or len({s.accessor for s in self.parameter_selectors}) != len(self.parameter_selectors)
                or any(s.research_only and self.authorization != 'research' for s in self.parameter_selectors)
                or sum(s.elapsed_ns for s in self.parameter_selectors) > self.elapsed_ns):
            raise ValueError('Parameter selector needs an explicit authorized frozen snapshot')
        if (any(a.accessor == 'nearest_shipyard_queue_ref' for a in self.qualified_accessors)
                or self.accessor == 'nearest_shipyard_queue_ref' and (
                    self.native_type != 'CFleet' or self.authorization != 'research'
                    or self.frozen_date_required is not True)):
            raise ValueError('Native selector requires an explicit frozen research query')
        if self.timing is not None and (not serialized_operation or
                sum(self.timing.model_dump().values()) > self.elapsed_ns):
            raise ValueError('Native query timing exceeds its enclosing interval')
        if self.game_date_before != self.game_date_after:
            raise ValueError("Native object changed inside the game-thread query")
        if self.schema_version.endswith('v2') and any(value is None for value in (
                self.tick, self.actor_country_id, self.frozen_date_required, self.authorization)):
            raise ValueError('Missing native query decision identity')
        serialized = (self.encoding, self.total_bytes, self.returned_bytes, self.max_bytes,
                      self.truncated, self.sha256, self.prefix_sha256, self.data_hex)
        if serialized_operation:
            if (any(value is None for value in serialized) or self.function_rva is None
                    or self.accessor != "-" or self.value is not None or self.value_type is not None):
                raise ValueError("Incomplete serialization result")
            assert self.data_hex is not None and self.total_bytes is not None and self.max_bytes is not None
            limit = self.max_bytes
            if self.schema_version.endswith('v2'):
                if self.effective_max_bytes is None or self.effective_max_bytes > self.max_bytes:
                    raise ValueError('Missing effective native response budget')
                limit = self.effective_max_bytes
            if self.schema_version.endswith('v2') and (self.expected_size_ceiling is None
                    or self.previous_observed_bytes is None or self.profile_size_exceeded is None
                    or self.profile_size_exceeded != (self.total_bytes > self.expected_size_ceiling)):
                raise ValueError('Native object profile size evidence missing')
            # Canonical lowercase hex only. A round trip also rejects whitespace
            # without allocating a regex backtracking frame for every byte.
            try:
                data = bytes.fromhex(self.data_hex)
            except ValueError as error:
                raise ValueError("Invalid serialized bytes") from error
            if data.hex() != self.data_hex:
                raise ValueError("Invalid serialized bytes")
            if (not re.fullmatch(r"[0-9a-f]{64}", self.sha256 or "")
                    or hashlib.sha256(data).hexdigest() != self.prefix_sha256):
                raise ValueError("Serialization length, truncation or hash mismatch")
            if self.output_mode == 'paths':
                if (data or self.matched_paths is None or self.matched_paths < len(self.selections)
                        or sum(s.end-s.begin for s in self.selections) != self.returned_bytes
                        or self.returned_bytes > limit
                        or any(s.end > self.total_bytes for s in self.selections)
                        or self.truncated != (len(self.selections) < self.matched_paths)
                        or len({(s.path,s.begin,s.end) for s in self.selections}) != len(self.selections)
                        or any(not path or any(not 4<t<=65535 for t in path) for path in self.missing_paths)):
                    raise ValueError('Native path projection is incomplete or inconsistent')
            elif (len(data) != self.returned_bytes or len(data) != min(self.total_bytes,limit)
                    or self.truncated != (len(data)<self.total_bytes)
                    or not self.truncated and self.sha256 != self.prefix_sha256
                    or self.selections or self.missing_paths or self.matched_paths is not None):
                raise ValueError('Serialization length, truncation or projection mismatch')
        elif any(value is not None for value in serialized):
            raise ValueError("Unexpected serialization fields")
        elif self.operation == "accessor":
            if (self.value is None or self.value_type is None or self.function_rva is None
                    or self.accessor not in {"owner_ref", "controller_ref", "is_mobile", "is_space_station",
                                             "has_branch_office", "branch_office_owner_ref",
                                             "nearest_shipyard_queue_ref"}):
                raise ValueError("Incomplete qualified accessor result")
            NativeQualifiedAccessor(accessor=self.accessor,value=self.value,
                                    value_type=self.value_type,function_rva=self.function_rva)
        elif self.accessor != "-" or any(value is not None for value in (self.value, self.value_type, self.function_rva)):
            raise ValueError("Unexpected resolve fields")
        return self


class NativeReferenceDomain(FrozenContract):
    """A complete or explicitly interrupted native typed-database scan."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    schema_version: Literal['ogas.native_reference_domain.v1'] = Field(alias='schema')
    native_type: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    reference: Literal[0]
    operation: Literal['enumerate']
    accessor: Literal['-']
    output_mode: Literal['hash']
    sdk_fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    database_rva: int = Field(gt=0)
    slot_count: int = Field(ge=0, le=262144)
    scanned_slots: int = Field(ge=0, le=262144)
    references: tuple[int, ...] = Field(max_length=262144)
    complete: bool
    stop_reason: Literal['complete', 'time_budget', 'response_budget']
    submitted: Literal[False]
    elapsed_ns: int = Field(ge=0)
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0, le=0xffffffff)
    game_date_after: int = Field(ge=0, le=0xffffffff)
    tick: int = Field(gt=0)
    actor_country_id: int = Field(ge=0, lt=0xffffffff)
    frozen_date_required: bool
    authorization: Literal['research', 'read_only']

    @model_validator(mode='after')
    def coherent_scan(self):
        slots = [ref & 0xffffff for ref in self.references]
        if (self.game_date_before != self.game_date_after
                or self.scanned_slots > self.slot_count
                or self.complete != (self.stop_reason == 'complete')
                or self.complete != (self.scanned_slots == self.slot_count)
                or any(not 0 <= ref < 0xffffffff for ref in self.references)
                or any(slot >= self.scanned_slots for slot in slots)
                or slots != sorted(set(slots))):
            raise ValueError('Native reference scan identity or completeness changed')
        return self


class NativeScopedDomain(FrozenContract):
    """Current Country-scoped IDs verified by the SDK's native lookup recipe."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    schema_version: Literal['ogas.native_scoped_domain.v1'] = Field(alias='schema')
    native_type: str = Field(pattern=r'^[A-Za-z0-9_.]+$', max_length=96)
    command_class: str
    reference: int = Field(ge=0, lt=0xffffffff)
    operation: Literal['scoped_ids']
    accessor: str = Field(pattern=r'^[A-Za-z0-9_.]+$', max_length=96)
    storage_kind: Literal['u32']
    output_mode: Literal['hash']
    sdk_fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    country_field_offset: int = Field(ge=0)
    field_offset: int = Field(ge=0)
    lookup_rva: int = Field(gt=0)
    member_type: str
    member_count: int = Field(ge=0, le=1000000)
    scanned_members: int = Field(ge=0, le=256)
    lookup_calls: int = Field(ge=0, le=256)
    values: tuple[int, ...] = Field(max_length=256)
    complete: bool
    stop_reason: Literal['complete', 'scan_or_response_or_time_budget', 'member_lookup_unresolved']
    submitted: Literal[False]
    elapsed_ns: int = Field(ge=0)
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0, le=0xffffffff)
    game_date_after: int = Field(ge=0, le=0xffffffff)
    tick: int = Field(gt=0)
    actor_country_id: int = Field(ge=0, lt=0xffffffff)
    frozen_date_required: Literal[True]
    authorization: Literal['read_only']

    @model_validator(mode='after')
    def coherent_scope(self):
        if (self.game_date_before != self.game_date_after or self.reference != self.actor_country_id
                or self.field_offset == self.country_field_offset
                or self.scanned_members > self.member_count or self.lookup_calls > self.scanned_members
                or self.complete != (self.stop_reason == 'complete')
                or self.complete and self.scanned_members != self.member_count
                or len(self.values) > self.lookup_calls or len(set(self.values)) != len(self.values)
                or any(not 0 <= value <= 0xffffffff for value in self.values)):
            raise ValueError('Native scoped domain identity or completeness changed')
        return self


class NativeObjectUnresolved(FrozenContract):
    """A failed full-reference lookup, not an empty or successfully read object."""
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)
    schema_version: Literal['ogas.native_object_unresolved.v1'] = Field(alias='schema')
    native_type: str = Field(pattern=r'^C[A-Za-z0-9_]+$')
    reference: int = Field(ge=0, lt=0xffffffff)
    operation: Literal['serialize']
    resolved: Literal[False]
    submitted: Literal[False]
    reason: Literal['native_object_reference_stale']
    sdk_fingerprint: str = Field(pattern=r'^[0-9a-f]{64}$')
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0, le=0xffffffff)
    game_date_after: int = Field(ge=0, le=0xffffffff)
    tick: int = Field(gt=0)
    actor_country_id: int = Field(ge=0, lt=0xffffffff)
    frozen_date_required: bool
    authorization: Literal['research', 'read_only']
    output_mode: Literal['hash', 'full', 'paths', 'text']
    max_bytes: int = Field(gt=0, le=4 * 1024 * 1024)

    @model_validator(mode='after')
    def same_date(self):
        if self.game_date_before != self.game_date_after:
            raise ValueError('Unresolved native reference crossed query dates')
        return self


class NativeObjectBatch(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["ogas.native_objects.v1", "ogas.native_objects.v2", "ogas.native_objects.v3"] = Field(alias="schema")
    submitted: Literal[False]
    objects: tuple[NativeObjectState | NativeObjectUnresolved, ...]
    unresolved_count: int | None = Field(default=None, ge=0)
    requested_count: int | None = Field(default=None, gt=0)
    completed_count: int | None = Field(default=None, ge=0)
    next_index: int | None = Field(default=None, ge=0)
    stop_reason: Literal['complete', 'time_budget', 'response_budget'] | None = None
    response_budget: int | None = Field(default=None, ge=4096, le=8*1024*1024)
    time_budget_us: int | None = Field(default=None, gt=0, le=2_000_000)
    elapsed_ns: int | None = Field(default=None, ge=0)
    world_identity: int | None = Field(default=None, gt=0)
    instance_id: int | None = Field(default=None, gt=0)
    game_date: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    tick: int | None = Field(default=None, gt=0)
    actor_country_id: int | None = Field(default=None, ge=0, lt=0xFFFFFFFF)
    sdk_fingerprint: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')

    @model_validator(mode="after")
    def verify_batch(self):
        failed = sum(isinstance(item, NativeObjectUnresolved) for item in self.objects)
        if (self.schema_version.endswith('v3') and self.unresolved_count != failed
                or not self.schema_version.endswith('v3') and (failed or self.unresolved_count is not None)):
            raise ValueError('Unresolved native selector count or schema changed')
        identities = {(item.native_type, item.reference) for item in self.objects}
        contexts = {(item.world_identity, item.instance_id, item.game_date_before, item.sdk_fingerprint,
                     item.tick, item.actor_country_id, item.authorization)
                    for item in self.objects}
        if (len(identities) != len(self.objects) or len(contexts) > 1
                or any(item.operation not in ('serialize','serialize_root') for item in self.objects)
                or not self.schema_version.endswith('v3') and any(item.operation=='serialize_root' for item in self.objects)):
            raise ValueError('Native object batch crossed decision identities')
        if self.schema_version.endswith('v1'):
            if (not 1 <= len(self.objects) <= 8 or sum(i.max_bytes or 0 for i in self.objects) > 24576
                    or len({i.max_bytes for i in self.objects}) != 1):
                raise ValueError('Legacy native object batch outside its budget')
        else:
            if (any(v is None for v in (self.requested_count,self.completed_count,self.stop_reason,
                                        self.response_budget,self.time_budget_us,self.elapsed_ns,self.world_identity,
                                        self.instance_id,self.game_date,self.tick,self.actor_country_id,self.sdk_fingerprint))
                    or self.completed_count != len(self.objects) or self.completed_count > self.requested_count
                    or self.next_index != (self.completed_count if self.completed_count < self.requested_count else None)
                    or (self.stop_reason == 'complete') != (self.next_index is None)):
                raise ValueError('Missing or inconsistent batch budget progress')
            if any((i.world_identity,i.instance_id,i.game_date_before,i.tick,i.actor_country_id,i.sdk_fingerprint) !=
                   (self.world_identity,self.instance_id,self.game_date,self.tick,self.actor_country_id,self.sdk_fingerprint)
                   for i in self.objects):
                raise ValueError('Object identity differs from its batch')
            if self.time_budget_us > 8000 and any(not item.frozen_date_required for item in self.objects):
                raise ValueError('Extended native batch budget requires a frozen snapshot')
        return self


@dataclass(frozen=True)
class NativeMemberDecoder:
    sdk_fingerprint: str
    token_name_source: str | None
    names: Mapping[int, str]

    @classmethod
    def from_sdk(cls, sdk: dict) -> NativeMemberDecoder:
        names: dict[int, str] = {}
        source = sdk.get('token_name_source')
        if source == 'current_matching_windows_token_registry':
            registry = sdk.get('native_object_query_tokens')
            if registry is not None:
                # Labels are the actual matching Windows registry, including
                # entity tokens absent from command/population metadata.
                for raw_token, name in registry.items():
                    token = int(raw_token)
                    if not 4 < token <= 65535 or not isinstance(name, str) or not name:
                        raise ValueError('Invalid native object registry label')
                    names[token] = name
            else:
                # Population fields may contain binding aliases, not registry labels.
                for command in sdk.get('commands', []):
                    for field in [command, *command.get('fields', [])]:
                        token = field.get('token')
                        name = field.get('token_name', field.get('name'))
                        if type(token) is int and 4 < token <= 65535 and isinstance(name, str) and name:
                            if token in names and names[token] != name:
                                raise ValueError('Conflicting SDK token labels')
                            names[token] = name
        return cls(catalog_fingerprint(sdk), source, MappingProxyType(names))

    def decode(self, state: NativeObjectState) -> dict:
        return decode_native_members(state, self)


def decode_native_members(state: NativeObjectState, sdk: dict | NativeMemberDecoder) -> dict:
    """Lossless member tree; labels come only from this exact recovered SDK.

    Repeated keys, mixed lists/maps and dynamic keys retain their order. Integer
    payloads retain their bits; field signedness, fixed-point scales and reference
    types belong to recovered Writer evidence, not a heuristic on field names.
    """
    decoder = sdk if isinstance(sdk, NativeMemberDecoder) else NativeMemberDecoder.from_sdk(sdk)
    if state.operation not in {'serialize', 'serialize_root'} or decoder.sdk_fingerprint != state.sdk_fingerprint:
        raise ValueError('Native members require the exact serialization SDK')
    source, names = decoder.token_name_source, decoder.names

    def decode(data: bytes):
        if not data:
            return []
        rows = tokens(data, byte_budget=524288, token_budget=262144)
        index = 0

        def atom(row):
            raw = data[row.begin+2:row.end]
            result = {'token': row.code, 'wire_hex': data[row.begin:row.end].hex()}
            if row.code in (0x0f, 0x17):
                result.update(kind='string_bytes', data_hex=raw[2:].hex())
                try:
                    result['text'] = raw[2:].decode('utf-8')
                except UnicodeDecodeError:
                    result['text'] = None
            elif row.code == 0x0e:
                result.update(kind='boolean', value=bool(raw[0]))
            elif row.code == 0x0d:
                value = struct.unpack('<f', raw)[0]
                result.update(kind='float32', value=value if math.isfinite(value) else None)
            elif raw:
                result.update(kind='integer_bits', width=len(raw)*8, value_uint=int.from_bytes(raw, 'little'))
            else:
                result.update(kind='token', name=names.get(row.code), labelled=row.code in names)
            return result

        def scope(depth=0, closed=False):
            nonlocal index
            if depth > 64:
                raise ValueError('Native member nesting budget exhausted')
            result = []
            while index < len(rows):
                if rows[index].code == 4:
                    if not closed:
                        raise ValueError('Unexpected native member scope end')
                    index += 1
                    return result
                begin = index
                key = None
                if index+1 < len(rows) and rows[index+1].code == 1:
                    if rows[index].code <= 4:
                        raise ValueError('Invalid native member key')
                    key = atom(rows[index])
                    index += 2
                if index == len(rows) or rows[index].code in (1, 4):
                    raise ValueError('Incomplete native member assignment')
                if rows[index].code == 3:
                    index += 1
                    value = {'kind': 'scope', 'entries': scope(depth+1, True)}
                else:
                    value = atom(rows[index])
                    index += 1
                result.append({'key': key, 'value': value, 'range': [rows[begin].begin, rows[index-1].end]})
            if closed:
                raise ValueError('Unclosed native member scope')
            return result

        return scope()

    if state.output_mode == 'paths':
        content = [{'path': list(s.path), 'range': [s.begin, s.end], 'members': decode(bytes.fromhex(s.data_hex))}
                   for s in state.selections]
    else:
        if state.truncated:
            raise ValueError('Truncated native members are not a complete state')
        content = [{'path': [], 'range': [0, state.total_bytes], 'members': decode(bytes.fromhex(state.data_hex or ''))}]
    return {'schema': 'ogas.native_members.v1', 'sdk_fingerprint': state.sdk_fingerprint,
            'token_name_source': source, 'native_type': state.native_type, 'reference': state.reference,
            'world_identity': state.world_identity, 'instance_id': state.instance_id,
            'tick': state.tick, 'game_date': state.game_date_after, 'sha256': state.sha256,
            'full_object': state.output_mode != 'paths', 'complete_projection': not state.truncated,
            'missing_paths': [list(p) for p in state.missing_paths], 'content': content}
