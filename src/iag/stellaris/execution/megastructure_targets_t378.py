"""Strict semantic targets independent of the shared action registry."""
from typing import Annotated

from pydantic import ConfigDict, Field

from iag.core.contracts import FrozenContract

ObjectId = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
DefinitionKey = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^[A-Za-z0-9_.-]+$")]
FixedCoordinate = Annotated[int, Field(ge=-(1 << 63), lt=1 << 63)]


class MegastructureTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    megastructure_id: ObjectId


class BuildMegastructureTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    fleet_id: ObjectId
    system_id: ObjectId
    # UINTMAX is the engine's free-placement/no-planet reference.
    planet_id: int = Field(ge=0, le=0xFFFFFFFF)
    structure_key: DefinitionKey
    x: FixedCoordinate
    y: FixedCoordinate


class UpgradeMegastructureTarget(MegastructureTarget):
    structure_key: DefinitionKey


class DismantleMegastructureTarget(MegastructureTarget):
    pass


class AbortDismantleMegastructureTarget(MegastructureTarget):
    pass


class MegastructureModuleTarget(MegastructureTarget):
    slot_index: int = Field(ge=0, lt=0x80000000)


class BuildMegastructureModuleTarget(MegastructureModuleTarget):
    module_key: DefinitionKey


class DismantleMegastructureModuleTarget(MegastructureModuleTarget):
    # Bind the observed module to the ordinal; do not dismantle a replacement.
    expected_module_key: DefinitionKey


class OverclockMegastructureTarget(MegastructureTarget):
    overclock_key: DefinitionKey


class TerraformFleetTarget(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    fleet_id: ObjectId
    planet_id: ObjectId


TARGET_MODELS = {
    "build_megastructure": BuildMegastructureTarget,
    "upgrade_megastructure": UpgradeMegastructureTarget,
    "dismantle_megastructure": DismantleMegastructureTarget,
    "abort_dismantle_megastructure": AbortDismantleMegastructureTarget,
    "build_megastructure_module": BuildMegastructureModuleTarget,
    "dismantle_megastructure_module": DismantleMegastructureModuleTarget,
    "overclock_megastructure": OverclockMegastructureTarget,
    "terraform_fleet": TerraformFleetTarget,
}
