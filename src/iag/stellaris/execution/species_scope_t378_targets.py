"""One exact owned colony/species scope for species modification projects."""
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract


class SpeciesColonyScopeTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    source_colony_id: int = Field(ge=0, lt=0xFFFFFFFF)
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)


class ApplySpeciesTemplateTargetT378(SpeciesColonyScopeTargetT378):
    template_species_id: int = Field(ge=0, lt=0xFFFFFFFF)


class CreateAndApplySpeciesTemplateTargetT378(SpeciesColonyScopeTargetT378):
    source_species_id: int = Field(ge=0, lt=0xFFFFFFFF)
