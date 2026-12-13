"""Player-owned construction commands; semantic targets contain no PE offsets."""
from typing import Annotated, Literal
from pydantic import Field

Ref = Annotated[int, Field(ge=0, lt=0xFFFFFFFF)]
Key = Annotated[str, Field(min_length=1, max_length=160, pattern=r'^[A-Za-z0-9_-]+$')]

_TARGETS = None


def target_models(base=None):
    """The registry supplies its base during initialization, avoiding a cycle."""
    global _TARGETS
    if _TARGETS is not None:
        return _TARGETS
    if base is None:
        from .action_registry import SemanticTarget
        base = SemanticTarget

    class CancelConstructionTarget(base):
        queue_id: Ref
        queue_item_id: Ref

    class ReorderConstructionTarget(CancelConstructionTarget):
        priority: Annotated[Literal['raise_once', 'raise_max', 'lower_once', 'lower_max'],
                            Field(max_length=10)]

    class ToggleBuildingEnabledTarget(base):
        colony_id: Ref
        building_object_id: Ref
        enabled: bool

    class DemolishDistrictTarget(base):
        colony_id: Ref
        district_type: Key

    class DowngradeBuildingTarget(base):
        colony_id: Ref
        building_object_id: Ref

    class DismantleStarbaseTarget(base):
        starbase_id: Ref

    class DowngradeStarbaseTarget(DismantleStarbaseTarget):
        pass

    class DismantleStarbaseComponentTarget(DismantleStarbaseTarget):
        component_type: Annotated[Literal['module', 'building'], Field(max_length=8)]
        slot_index: Annotated[int, Field(ge=0, le=0x7FFFFFFF)]

    class ReplaceBuildingTarget(base):
        colony_id: Ref
        building_object_id: Ref
        building_type: Key

    _TARGETS = dict(zip((
        'cancel_construction', 'reorder_construction', 'toggle_building_enabled',
        'demolish_district', 'downgrade_building', 'dismantle_starbase',
        'downgrade_starbase', 'dismantle_starbase_component', 'replace_building',
    ), (
        CancelConstructionTarget, ReorderConstructionTarget, ToggleBuildingEnabledTarget,
        DemolishDistrictTarget, DowngradeBuildingTarget, DismantleStarbaseTarget,
        DowngradeStarbaseTarget, DismantleStarbaseComponentTarget, ReplaceBuildingTarget,
    )))
    return _TARGETS

def target_data(action, value):
    return target_models()[action].model_validate(value).model_dump(mode='json')


PRIORITY_COMMANDS = {
    'raise_once':'increase_once_buildable_priority_command',
    'raise_max':'increase_max_buildable_priority_command',
    'lower_once':'decrease_once_buildable_priority_command',
    'lower_max':'decrease_max_buildable_priority_command',
}
COMMANDS = {
    'cancel_construction':'remove_buildable_from_queue_command',
    'reorder_construction':PRIORITY_COMMANDS['raise_once'],
    'toggle_building_enabled':'toggle_building_enabled_command',
    'demolish_district':'destroy_district_command',
    'downgrade_building':'downgrade_building_command',
    'dismantle_starbase':'dismantle_starbase_command',
    'downgrade_starbase':'downgrade_starbase_command',
    'dismantle_starbase_component':'dismantle_starbase_component_command',
    'replace_building':'add_buildable_to_queue_command',
}

def descriptor_rows():
    """Literal ProductAction kwargs; parent inserts them in its owned registry."""
    prefix='iag.stellaris.execution.'
    dependencies = {
        'cancel_construction': 'actor-owned construction queue and its exact linked buildable item',
        'reorder_construction': 'actor-owned construction queue, exact linked item and requested priority direction',
        'toggle_building_enabled': 'actor-owned colony, exact building object and current enabled state',
        'demolish_district': 'actor-owned colony, existing district type and current district count',
        'downgrade_building': 'actor-owned building object, colony membership and current downgrade target',
        'dismantle_starbase': 'actor-owned starbase and current Native dismantling eligibility',
        'downgrade_starbase': 'actor-owned starbase, current level and Native downgrade eligibility',
        'dismantle_starbase_component': 'actor-owned starbase, component type, occupied slot and current component',
        'replace_building': 'actor-owned colony, exact existing building, replacement definition and construction queue',
    }
    definitions=(
        ('cancel_construction','CancelConstructionTarget','economy','取消施工','Cancel construction','country',True),
        ('reorder_construction','ReorderConstructionTarget','economy','调整施工顺序','Reorder construction','country',False),
        ('toggle_building_enabled','ToggleBuildingEnabledTarget','economy','切换建筑启用状态','Set building enabled','country',False),
        ('demolish_district','DemolishDistrictTarget','economy','拆除地区','Demolish a district','object_country.colony',True),
        ('downgrade_building','DowngradeBuildingTarget','economy','降级建筑','Downgrade a building','building_owner',True),
        ('dismantle_starbase','DismantleStarbaseTarget','military','拆除星基','Dismantle a starbase','actor',True),
        ('downgrade_starbase','DowngradeStarbaseTarget','military','降级星基','Downgrade a starbase','actor',True),
        ('dismantle_starbase_component','DismantleStarbaseComponentTarget','military','拆除星基组件','Dismantle a starbase component','object_country.starbase',True),
        ('replace_building','ReplaceBuildingTarget','economy','替换建筑','Replace a building','country',True),
    )
    for action,model,role,zh,en,actor,destructive in definitions:
        yield dict(action_type=action,semantic_model=model,role=role,command=COMMANDS[action],
            name_zh=zh,name_en=en,description_zh=zh+'；使用当前引擎规则和精确对象。',
            description_en=en+' using current engine rules and the exact owned object.',
            native_commands=tuple(PRIORITY_COMMANDS.values()) if action=='reorder_construction' else (COMMANDS[action],),
            actor_field=actor,declared_risk='destructive_state_change' if destructive else 'state_change',
            candidate_source=prefix+'construction_actions_t378:candidates',
            parameters=prefix+'construction_actions_t378:parameters',
            binding_builder=prefix+'construction_actions_t378:bindings',
            effect_basis=prefix+'construction_actions_t378:basis',
            effect_reader=prefix+'construction_actions_t378:read_effect',
            actor_dependencies=(dependencies[action], 'managed scope not migrated'),
            managed_migrated=False,
            semantic_candidate_filters=True,native_resource_quote=True,
            builds=('sha256:acacab222b23eac42b350ce6f0eb951b036cde3c6f282625dee33b2b3e710f38',),
            desktop_evidence_builds=(),desktop_quote_verified_builds=(),presets=())
