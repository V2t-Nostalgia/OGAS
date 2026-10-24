"""Bounded, context-bound read-only results from the native game-thread lane."""

from __future__ import annotations

import hashlib
import re
from typing import Literal

from pydantic import ConfigDict, Field, model_validator

from iag.core.contracts import FrozenContract


class NativeObjectState(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["ogas.native_object.v1"] = Field(alias="schema")
    native_type: str
    reference: int = Field(ge=0, lt=0xFFFFFFFF)
    operation: Literal["resolve", "accessor", "serialize"]
    accessor: str
    sdk_fingerprint: str = Field(pattern=r"^[0-9a-f]{64}$")
    world_identity: int = Field(gt=0)
    instance_id: int = Field(gt=0)
    game_date_before: int = Field(ge=0, le=0xFFFFFFFF)
    game_date_after: int = Field(ge=0, le=0xFFFFFFFF)
    resolved: Literal[True]
    submitted: Literal[False]
    elapsed_ns: int = Field(ge=0)
    value: int | None = Field(default=None, ge=0, le=0xFFFFFFFF)
    value_type: Literal["CCountry_ref"] | None = None
    function_rva: int | None = Field(default=None, gt=0)
    encoding: Literal["cbinwriter_members"] | None = None
    total_bytes: int | None = Field(default=None, gt=0, le=16 * 1024 * 1024)
    returned_bytes: int | None = Field(default=None, gt=0, le=24576)
    max_bytes: int | None = Field(default=None, gt=0, le=24576)
    truncated: bool | None = None
    sha256: str | None = None
    prefix_sha256: str | None = None
    data_hex: str | None = Field(default=None, max_length=49152)

    @model_validator(mode="after")
    def verify_content(self):
        if self.game_date_before != self.game_date_after:
            raise ValueError("Native object query did not stay in one frozen date")
        serialized = (self.encoding, self.total_bytes, self.returned_bytes, self.max_bytes,
                      self.truncated, self.sha256, self.prefix_sha256, self.data_hex)
        if self.operation == "serialize":
            if (any(value is None for value in serialized) or self.function_rva is None
                    or self.accessor != "-" or self.value is not None or self.value_type is not None):
                raise ValueError("Incomplete serialization result")
            assert self.data_hex is not None and self.total_bytes is not None and self.max_bytes is not None
            if not re.fullmatch(r"(?:[0-9a-f]{2})+", self.data_hex):
                raise ValueError("Invalid serialized bytes")
            data = bytes.fromhex(self.data_hex)
            if (len(data) != self.returned_bytes or len(data) != min(self.total_bytes, self.max_bytes)
                    or self.truncated != (len(data) < self.total_bytes)
                    or not re.fullmatch(r"[0-9a-f]{64}", self.sha256 or "")
                    or hashlib.sha256(data).hexdigest() != self.prefix_sha256
                    or not self.truncated and self.sha256 != self.prefix_sha256):
                raise ValueError("Serialization length, truncation or hash mismatch")
        elif any(value is not None for value in serialized):
            raise ValueError("Unexpected serialization fields")
        elif self.operation == "accessor":
            if (self.value is None or self.value_type is None or self.function_rva is None
                    or self.accessor not in {"owner_ref", "controller_ref"}):
                raise ValueError("Incomplete qualified accessor result")
        elif self.accessor != "-" or any(value is not None for value in (self.value, self.value_type, self.function_rva)):
            raise ValueError("Unexpected resolve fields")
        return self


class NativeObjectBatch(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    schema_version: Literal["ogas.native_objects.v1"] = Field(alias="schema")
    submitted: Literal[False]
    objects: tuple[NativeObjectState, ...] = Field(min_length=1, max_length=8)

    @model_validator(mode="after")
    def verify_batch(self):
        first = self.objects[0]
        identities = {(item.native_type, item.reference) for item in self.objects}
        contexts = {(item.world_identity, item.instance_id, item.game_date_before, item.sdk_fingerprint)
                    for item in self.objects}
        if (len(identities) != len(self.objects) or len(contexts) != 1
                or any(item.operation != "serialize" or item.max_bytes != first.max_bytes for item in self.objects)
                or sum(item.max_bytes or 0 for item in self.objects) > 24576):
            raise ValueError("Native object batch is not bounded to one frozen context")
        return self
