"""Full current-species configuration copying; no arbitrary aggregate inputs."""
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract


class CreateSpeciesTemplateCopyTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    source_species_id: int = Field(ge=0, lt=0xFFFFFFFF)


class UpdateSpeciesTemplateCopyTargetT378(CreateSpeciesTemplateCopyTargetT378):
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)
