"""Immutable targets for recovered army commands; no registry/domain imports."""
from typing import Annotated

from pydantic import ConfigDict, Field, field_validator

from iag.core.contracts import FrozenContract

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]


class ArmyManagementTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)


class ArmySelectionT378(ArmyManagementTargetT378):
    army_ids: tuple[Ref, ...] = Field(min_length=1, max_length=16)

    @field_validator("army_ids", mode="before")
    @classmethod
    def immutable_unique_refs(cls, value):
        if type(value) not in (tuple, list) or any(type(v) is not int for v in value):
            raise ValueError("army_ids requires full integer references")
        if len(set(value)) != len(value):
            raise ValueError("army_ids contains duplicate references")
        # Preserve order and the complete generation bits; never sort or mask.
        return tuple(value)


class EmbarkArmiesTargetT378(ArmySelectionT378):
    retreat: bool = False


class DisbandArmyTargetT378(ArmySelectionT378):
    pass


class TogglePlanetArmyDeployTargetT378(ArmyManagementTargetT378):
    planet_id: Ref
    colony_id: Ref


class ToggleColonyArmyBuilderTargetT378(ArmyManagementTargetT378):
    planet_id: Ref
    colony_id: Ref


class ToggleFleetRallyTroopsTargetT378(ArmyManagementTargetT378):
    fleet_id: Ref
