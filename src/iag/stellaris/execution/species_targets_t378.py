"""Actor-scoped species targets; no transport addresses are public parameters."""
from decimal import Decimal
from typing import Annotated
from pydantic import AfterValidator, ConfigDict, Field
from iag.core.contracts import FrozenContract


class SpeciesTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)


class SetSpeciesRightsTargetT378(SpeciesTargetT378):
    template_species_id: int = Field(ge=0, lt=0xFFFFFFFF)


class SetDefaultSpeciesRightsTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    template_species_id: int = Field(ge=0, lt=0xFFFFFFFF)


def canonical_quantity(value):
    number = Decimal(value)
    if not -(1 << 63) <= number * 100000 <= (1 << 63)-1:
        raise ValueError("Robot setting exceeds engine fixed-point range")
    if number == 0:
        return "0"
    return format(number, "f").rstrip("0").rstrip(".") if "." in format(number, "f") else format(number, "f")


FixedQuantity = Annotated[str, Field(min_length=1, max_length=25, pattern=r"^-?[0-9]+(?:\.[0-9]{1,5})?$"),
                          AfterValidator(canonical_quantity)]


class AiRobotSettingsTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    can_build_robots: bool
    robot_colonies: FixedQuantity
    robot_colonies_with_free_buildings: FixedQuantity
