"""Complete immutable ship-design value wire input for the existing binding codec."""
from __future__ import annotations
import struct
from .ship_design_value_models_t378 import CompleteShipDesignBlueprintT378


def encode_ship_design_value(blueprint: CompleteShipDesignBlueprintT378) -> str:
    """Return one canonical value; source/target Native IDs never enter the value."""
    output=bytearray(b'SDV1')
    def u32(value):output.extend(struct.pack('<I',value))
    def text(value):
        data=value.encode('utf-8')
        if b'\0' in data:raise ValueError('ship_design_embedded_nul')
        u32(len(data));output.extend(data)
    text(blueprint.name);text(blueprint.entity);text(blueprint.graphical_culture)
    text(blueprint.role);text(blueprint.fleet_specialization_tag)
    output.append(int(blueprint.upgrade_components_automatically))
    u32(len(blueprint.growth_stages))
    for stage in blueprint.growth_stages:
        text(stage.ship_size);u32(stage.parent);u32(len(stage.sections))
        for section in stage.sections:
            text(section.slot);text(section.template);u32(len(section.components))
            for component in section.components:
                text(component.slot);text(component.component_id)
        u32(len(stage.required_components))
        for component in stage.required_components:text(component)
    return 'sdv1:'+output.hex()


def design_value_binding(blueprint: CompleteShipDesignBlueprintT378):
    return {'field':'design','storage_kind':'ship_design_value','value':encode_ship_design_value(blueprint)}
