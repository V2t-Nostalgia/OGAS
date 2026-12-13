"""Immutable semantic ship-design intents; no actor or memory addresses in targets."""
from __future__ import annotations
from typing import Annotated
from pydantic import ConfigDict, Field, model_validator
from iag.core.contracts import FrozenContract

ObjectId = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
DefinitionKey = Annotated[str, Field(min_length=1, max_length=160)]

# Recovered by ship_design_locator_t378: Execute -> collection getter,
# test owner_type==0 -> return actor's own collection; exact 4.6.2 build only.
PLAYER_SHIP_OWNER_TYPE = 0
WINDOWS_462 = 'sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38'

class ShipDesignTarget(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)

class DeleteShipDesignTarget(ShipDesignTarget):
    design_id: ObjectId

class ConfigureAutoShipDesignTarget(ShipDesignTarget):
    enabled: bool

class SetShipDesignUpgradeTarget(ShipDesignTarget):
    design_id: ObjectId
    ship_ids: tuple[ObjectId, ...] = Field(min_length=1, max_length=16, strict=False)

    @model_validator(mode='after')
    def distinct_ships(self):
        if len(set(self.ship_ids)) != len(self.ship_ids):
            raise ValueError('ship_design_duplicate_ship')
        return self

class BlueprintComponent(ShipDesignTarget):
    slot: DefinitionKey
    component_id: DefinitionKey

class BlueprintSection(ShipDesignTarget):
    slot: DefinitionKey
    template: DefinitionKey
    components: tuple[BlueprintComponent, ...] = Field(default=(), strict=False)

    @model_validator(mode='after')
    def distinct_slots(self):
        if len({c.slot for c in self.components}) != len(self.components):
            raise ValueError('ship_design_duplicate_component_slot')
        return self

class BlueprintGrowthStage(ShipDesignTarget):
    ship_size: DefinitionKey
    parent: int = Field(default=0xFFFFFFFF, ge=0, le=0xFFFFFFFF)
    sections: tuple[BlueprintSection, ...] = Field(min_length=1, strict=False)
    required_components: tuple[DefinitionKey, ...] = Field(default=(), strict=False)

    @model_validator(mode='after')
    def distinct_slots(self):
        if len({s.slot for s in self.sections}) != len(self.sections):
            raise ValueError('ship_design_duplicate_section_slot')
        return self

class ShipDesignBlueprint(ShipDesignTarget):
    name: DefinitionKey
    entity: str = Field(default='', max_length=160)
    graphical_culture: DefinitionKey
    upgrade_components_automatically: bool = False
    growth_stages: tuple[BlueprintGrowthStage, ...] = Field(min_length=1, strict=False)

class CreateShipDesignTargetT378(ShipDesignTarget):
    blueprint: ShipDesignBlueprint

class UpdateShipDesignTargetT378(DeleteShipDesignTarget):
    blueprint: ShipDesignBlueprint

TARGET_MODELS = {
    'delete_ship_design': DeleteShipDesignTarget,
    'configure_auto_ship_design': ConfigureAutoShipDesignTarget,
    'set_ship_design_upgrade_target': SetShipDesignUpgradeTarget,
}
