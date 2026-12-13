"""Strict targets for additional own-command governance operations."""
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract


class UnlockCouncilPositionTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    council_position_type: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")


class AddCouncilPositionTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    council_position_id: int = Field(ge=0, lt=0xFFFFFFFF)
    leader_id: int = Field(ge=0, lt=0xFFFFFFFF)


class SelectLeaderTraitTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    leader_id: int = Field(ge=0, lt=0xFFFFFFFF)
    trait_key: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")
