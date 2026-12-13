"""Semantic targets for one local army recruitment and its queued cancellation."""
from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract


class RecruitArmyTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    army_type: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_-]+$")
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)
    # The native command enqueues exactly one buildable. Bulk scheduling belongs
    # to PlanBook/Broker, never an implicit loop inside this action.
    quantity: int = Field(default=1, ge=1, le=1)


class CancelArmyRecruitmentTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)

    source_colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    item_id: int = Field(ge=0, lt=0xFFFFFFFF)
    army_type: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_-]+$")
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)
