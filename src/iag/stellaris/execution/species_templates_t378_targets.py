"""Current actor template identities; complete generation-bearing references."""
from pydantic import ConfigDict, Field
from iag.core.contracts import FrozenContract


class DeleteSpeciesTemplateTargetT378(FrozenContract):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True)
    species_id: int = Field(ge=0, lt=0xFFFFFFFF)
