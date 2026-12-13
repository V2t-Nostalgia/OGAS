"""Shared diplomacy context: identities, policy provenance, and commitments."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import Enum
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from pydantic import BaseModel, ConfigDict, Field, model_serializer, model_validator

from .mail.base import PoliticalEntityRef
from .system.gameDate import GameDate
from .system.agreementExecution import ExecutionTerms


class IdentityControl(str, Enum):
    HUMAN = "human"
    LLM = "llm"
    ADMIN = "admin"


class CountryIdentity(BaseModel):
    """A game-country identity; communication handles apply only to interactive players."""

    model_config = ConfigDict(extra="forbid")

    country_id: str = Field(min_length=1)
    display_name: str = Field(min_length=1)
    entity_uuid: UUID | None = None
    mxid: str | None = None
    control: IdentityControl = IdentityControl.HUMAN
    model_role: str | None = None

    @model_validator(mode="after")
    def validate_mxid(self):
        if self.mxid is not None and not self.mxid.startswith("@"):
            raise ValueError("Diplomacy handles must start with @")
        if self.control in {IdentityControl.HUMAN, IdentityControl.LLM} and not self.mxid:
            raise ValueError("interactive countries require a diplomacy handle")
        return self

    def political_ref(self) -> PoliticalEntityRef:
        if not self.mxid:
            raise ValueError("this country has no diplomacy identity handle")
        entity_uuid = self.entity_uuid or uuid5(NAMESPACE_URL, f"ogas-country:{self.country_id}")
        return PoliticalEntityRef(uuid=entity_uuid, name=self.display_name, mxid=self.mxid)


class SourceRef(BaseModel):
    """Evidence attached to a durable political assertion."""

    model_config = ConfigDict(extra="forbid")

    kind: str = Field(min_length=1)
    reference: str = Field(min_length=1)
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    detail: str | None = None


class PolicyDocument(BaseModel):
    policy_id: UUID = Field(default_factory=uuid4)
    country_id: str
    revision: int = Field(default=1, ge=1)
    text: str = Field(min_length=1)
    effective_from: GameDate
    effective_to: GameDate | None = None
    provenance: SourceRef

    @model_validator(mode="after")
    def validate_window(self):
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("policy end precedes its start")
        return self


class CommitmentState(str, Enum):
    ACTIVE = "active"
    FULFILLED = "fulfilled"
    BROKEN = "broken"
    CANCELLED = "cancelled"


class Commitment(BaseModel):
    commitment_id: UUID = Field(default_factory=uuid4)
    country_id: str
    counterparty_ids: list[str] = Field(min_length=1)
    text: str = Field(min_length=1)
    due_game_date: GameDate | None = None
    state: CommitmentState = CommitmentState.ACTIVE
    provenance: SourceRef
    created_game_date: GameDate
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    fulfillment: list[SourceRef] = Field(default_factory=list)
    execution: ExecutionTerms | None = None

    @model_serializer(mode='wrap')
    def legacy_shape(self, handler):
        data = handler(self)
        if self.execution is None:
            data.pop('execution', None)
        return data

    @model_validator(mode="after")
    def validate_parties(self):
        if self.country_id in self.counterparty_ids:
            raise ValueError("a country cannot be its own counterparty")
        if self.execution is not None and (
            self.country_id != str(self.execution.actor_country_id)
            or self.counterparty_ids != [str(self.execution.target_country_id)]
        ):
            raise ValueError('execution terms must match the commitment owner and sole counterparty')
        return self


class RelationState(str, Enum):
    HOSTILE = "hostile"
    NEUTRAL = "neutral"
    FRIENDLY = "friendly"
    ALLIED = "allied"


class PoliticalRelation(BaseModel):
    relation_id: UUID = Field(default_factory=uuid4)
    from_country_id: str
    to_country_id: str
    state: RelationState
    score: int = Field(default=0, ge=-100, le=100)
    provenance: SourceRef
    updated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def validate_peers(self):
        if self.from_country_id == self.to_country_id:
            raise ValueError("relations require two countries")
        return self


class MeetingSettings(BaseModel):
    """Runtime thresholds. Unset casual thresholds deliberately trigger no model."""

    emergency_scope: Literal["requester", "participants", "session"] | None = None
    emergency_start: Literal["request", "convening", "active"] | None = None
    invitation_reminder: float = Field(default=1800, gt=0)
    invitation_timeout: float = Field(default=7200, gt=0)
    join_reminder: float = Field(default=600, gt=0)
    join_timeout: float = Field(default=2700, gt=0)
    hall_messages: int | None = Field(default=None, ge=1)
    hall_characters: int | None = Field(default=None, ge=1)
    private_messages: int | None = Field(default=None, ge=1)
    private_characters: int | None = Field(default=None, ge=1)
    private_idle_seconds: float | None = Field(default=None, gt=0)
    speech_merge_seconds: float = Field(default=120, gt=0)
