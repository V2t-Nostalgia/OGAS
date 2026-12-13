"""Current own-PE complete player design values; prior adopted models stay intact."""
from pydantic import Field
from .ship_design_targets_t378 import ShipDesignBlueprint, ShipDesignTarget, ObjectId
from .ship_design_blueprint_t378 import owned_blueprint
from iag.stellaris.state.ship_profiles import quoted_value


class CompleteShipDesignBlueprintT378(ShipDesignBlueprint):
    role: str = Field(default='', max_length=160)
    fleet_specialization_tag: str = Field(default='', max_length=160)


class CreateShipDesignValueTargetT378(ShipDesignTarget):
    blueprint: CompleteShipDesignBlueprintT378


class UpdateShipDesignValueTargetT378(ShipDesignTarget):
    design_id: ObjectId
    blueprint: CompleteShipDesignBlueprintT378


def complete_owned_blueprint(index, country, design_id):
    """Freeze declared values from an exact actor-owned saved catalog candidate."""
    base=owned_blueprint(index,country,design_id)
    raw=index.optional_numeric_map('ship_design')[design_id]
    return CompleteShipDesignBlueprintT378.model_validate({
        **base.model_dump(),
        'role':quoted_value(raw,'role') or '',
        'fleet_specialization_tag':quoted_value(raw,'fleet_specialization_tag') or '',
    })
