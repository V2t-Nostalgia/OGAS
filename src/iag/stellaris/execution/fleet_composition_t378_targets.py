"""Quantity and design replacement intents; no actor override or native addresses."""
from typing import Annotated
from pydantic import Field, model_validator
from .fleet_manager_t378_targets import Target, ObjectId, TemplateTarget

class QuantityTarget(Target):
    fleet_template_id: ObjectId
    design_id: ObjectId
    count: Annotated[int, Field(ge=1, le=0x7FFFFFFF)]
    growth_stage: Annotated[int, Field(ge=0, le=0x7FFFFFFF)] = 0

class RetrofitTemplateTarget(TemplateTarget):
    from_design_id: ObjectId
    to_design_id: ObjectId
    from_growth_stage: Annotated[int, Field(ge=0, le=0x7FFFFFFF)] = 0
    to_growth_stage: Annotated[int, Field(ge=0, le=0x7FFFFFFF)] = 0

    @model_validator(mode='after')
    def actual_replacement(self):
        if (self.from_design_id,self.from_growth_stage)==(self.to_design_id,self.to_growth_stage):
            raise ValueError('fleet_composition_same_design')
        return self

class UpgradeDefensePlatformsTarget(Target):
    starbase_id: ObjectId

TARGET_MODELS = {
    'add_fleet_template_ship': QuantityTarget,
    'remove_fleet_template_ship': QuantityTarget,
    'retrofit_template_design': RetrofitTemplateTarget,
    'split_fleet_template': TemplateTarget,
    'upgrade_defense_platforms': UpgradeDefensePlatformsTarget,
}
