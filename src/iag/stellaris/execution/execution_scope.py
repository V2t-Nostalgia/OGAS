"""Versioned execution scope over the existing exact Native session identity.

Legacy local actions keep their serialization and request fingerprint. Scope
metadata adds world and claim generations; it never supplies an authorization.
"""
from __future__ import annotations

import hashlib
import json
from typing import Literal

from pydantic import Field, model_validator

from iag.core.contracts import FrozenContract
from .native_capabilities import NativeCapabilityContext

from .product_actions import PRODUCT_ACTIONS

MANAGED_ACTIONS = frozenset(key for key, row in PRODUCT_ACTIONS.items() if row.managed_migrated)


class ExecutionSource(FrozenContract):
    """Caller provenance; authentication and grants remain the admission layer's job."""
    kind: Literal["platform", "external_token"] = "platform"
    principal_id: str | None = Field(default=None, min_length=1)
    department: Literal["economy", "military", "diplomacy"] | None = None

    @model_validator(mode="after")
    def require_external_principal(self):
        if self.kind == "external_token" and self.principal_id is None:
            raise ValueError("External execution requires an authenticated principal")
        return self


class ExecutionScope(FrozenContract):
    schema_version: Literal["ogas.execution_scope.v1"] = "ogas.execution_scope.v1"
    kind: Literal["local_player", "managed_empire"]
    campaign_id: str = Field(min_length=1)
    identity: NativeCapabilityContext
    world_generation: int = Field(ge=0, strict=True)
    claim_sequence: int = Field(ge=0, strict=True)
    source: ExecutionSource = Field(default_factory=ExecutionSource)

    @model_validator(mode="after")
    def require_claim(self):
        if self.kind == "managed_empire" and (not self.world_generation or not self.claim_sequence):
            raise ValueError("Managed scopes require acknowledged world and claim generations")
        if self.kind == "local_player" and self.claim_sequence:
            raise ValueError("Local-player scopes do not claim native AI")
        return self

    @property
    def key(self):
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), sort_keys=True,
            separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

    def request_key(self, request_id):
        return request_id if self.kind == "local_player" else self.key + "/" + request_id


def session_scope(context, campaign_id):
    """Project the one existing session identity into the shared scope contract."""
    from .capability_provider import capability_context
    from .native_windows import windows_sdk

    metadata = context.get("execution_scope") or {
        "schema_version": "ogas.execution_scope.v1", "kind": "local_player",
        "world_generation": context.get("world_generation", 0), "claim_sequence": 0,
    }
    return ExecutionScope(**metadata, campaign_id=campaign_id,
        identity=capability_context(context, windows_sdk(context["build_id"])))


def is_managed_session(context):
    return isinstance(context, dict) and (context.get("execution_scope") or {}).get("kind") == "managed_empire"


def campaign_actor_matches(context, actor_country_id, live):
    controller = context.get("controller_country_id", actor_country_id) if is_managed_session(context) else actor_country_id
    return (live.get("player_country_id") == controller
        and (not is_managed_session(context) or context.get("country_id") == actor_country_id))


def qualify_managed_capabilities(capabilities, *, build_id, sdk_fingerprint):
    required_true = ("available", "hooks_installed", "shape_verified", "reload_restore")
    if (capabilities.get("schema") != "ogas.managed_empire_control.v1"
            or capabilities.get("build_id") != build_id
            or capabilities.get("sdk_fingerprint") != sdk_fingerprint
            or any(capabilities.get(key) is not True for key in required_true)
            or type(capabilities.get("test_instance_only")) is not bool
            or capabilities.get("event_auto_answer_covered") is not False
            or not {key for key, row in PRODUCT_ACTIONS.items() if row.managed_migrated
                    and row.managed_capability_group is None} <= set(capabilities.get("supported_actions", ()))
            or type(capabilities.get("world_generation")) is not int
            or capabilities["world_generation"] < 1):
        raise ValueError("managed_empire_control capability handshake is incomplete")
    return capabilities
