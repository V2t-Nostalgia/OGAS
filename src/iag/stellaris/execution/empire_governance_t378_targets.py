"""Strict semantic targets for T-378.20; country comes from actor authority."""
from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract


class AgendaTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    agenda_key: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")


class AscendColonyTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    colony_id: int = Field(ge=0, lt=0xFFFFFFFF)


class SituationApproachTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    situation_id: int = Field(ge=0, lt=0xFFFFFFFF)
    approach_key: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_.-]+$")
