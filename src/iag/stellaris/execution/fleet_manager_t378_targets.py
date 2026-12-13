"""Strict immutable player intents for T-378.13; actor is supplied by the session."""
from typing import Annotated
from pydantic import ConfigDict, Field, model_validator
from iag.core.contracts import FrozenContract

ObjectId = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]

class Target(FrozenContract):
    model_config = ConfigDict(extra='forbid', frozen=True, strict=True)

class SetHomeBaseTarget(Target):
    template_id: ObjectId
    starbase_id: ObjectId

class CreateNewFleetTarget(Target):
    ship_id: ObjectId

class TransferShipsTarget(Target):
    ship_ids: tuple[ObjectId, ...] = Field(min_length=1, max_length=16, strict=False)
    fleet_id: ObjectId

    @model_validator(mode='after')
    def distinct(self):
        if len(set(self.ship_ids)) != len(self.ship_ids):
            raise ValueError('fleet_manager_duplicate_ship')
        return self

class DisbandFleetTarget(Target):
    fleet_id: ObjectId

class TemplateTarget(Target):
    template_id: ObjectId

TARGET_MODELS = {
    'set_home_base': SetHomeBaseTarget,
    'create_fleet': CreateNewFleetTarget,
    'transfer_ships': TransferShipsTarget,
    'disband_fleet': DisbandFleetTarget,
    'overwrite_fleet_template': TemplateTarget,
    'split_fleet_template': TemplateTarget,
}
