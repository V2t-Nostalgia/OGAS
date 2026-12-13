"""Complete immutable blueprint input for the next own Native value producer.

This module does not construct a Native object or reuse the legacy packet path.
"""
import hashlib
from iag.stellaris.state.ship_profiles import _design_profile
from .ship_design_actions_t378 import catalog_state
from .ship_design_targets_t378 import ShipDesignBlueprint

MISSING_NATIVE_PRIMITIVE = (
    'MaterializeShipDesignValue(destination, complete_blueprint): construct native '
    'growth-stage/section/component/required-component aggregates and persistent name'
)

def owned_blueprint(index, owner, design_id):
    """Extract every declared blueprint field, not a mutable source/name pair."""
    state = catalog_state(index, owner)
    if state is None or state['design_ids'] is None or design_id not in state['design_ids']:
        raise ValueError('ship_blueprint_source_not_owned')
    raw = index.optional_numeric_map('ship_design').get(design_id)
    if raw is None:
        raise ValueError('ship_blueprint_source_missing')
    design = _design_profile(design_id, raw)
    if not design['name_is_literal']:
        raise ValueError('ship_blueprint_requires_literal_name_representation')
    stages = []
    for stage in design['growth_stages']:
        item = {k: stage[k] for k in ('ship_size', 'sections', 'required_components')}
        if stage['parent'] is not None:
            item['parent'] = stage['parent']
        stages.append(item)
    value = {'name': design['name_key'], 'graphical_culture': design['graphical_culture'],
             'upgrade_components_automatically': design['upgrade_components_automatically'],
             'growth_stages': stages}
    if design['entity'] is not None:
        value['entity'] = design['entity']
    return ShipDesignBlueprint.model_validate(value)

def blueprint_digest(blueprint: ShipDesignBlueprint):
    return hashlib.sha256(blueprint.model_dump_json().encode('utf-8')).hexdigest()
