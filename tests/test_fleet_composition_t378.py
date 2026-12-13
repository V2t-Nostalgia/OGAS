import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src'))
from iag.stellaris.execution import fleet_composition_t378_actions as hooks
from iag.stellaris.execution.fleet_composition_t378_targets import TARGET_MODELS
from iag.stellaris.state.state_index import WorldStateIndex
from test_fleet_manager_t378 import gamestate, block, DATE

def text(*,count=5,new=None,fleet7=(11,12),fleet8=(13,),design=100,stage=0,extra=''):
    raw=gamestate(count=count,new=new,fleet7=fleet7,fleet8=fleet8,extra=extra)
    raw=raw.replace('fleet_template_manager=\n', 'ship_design_collection={ship_design={100 101}}\nfleet_template_manager=\n',1)
    if design!=100 or stage!=0:
        # Change the template's direct implementation without modifying ships.
        start=raw.index('fleet_template=\n{')
        raw=raw[:start]+raw[start:].replace('design=100 upgrade=101 growth_stage=0',
                                           f'design={design} upgrade=101 growth_stage={stage}',1)
    stages='\n{\nship_size="corvette"\n}\n\n{\nship_size="corvette"\n}\n'
    raw+=block('ship_design',block('100',block('growth_stages',stages))+
                           block('101',block('growth_stages',stages)))
    return raw

def saved(raw=None):
    return SimpleNamespace(actor=0,same_version=True,visible={'country_id':0,'snapshot_id':'a'*64,'game_date':DATE},
        snapshot=SimpleNamespace(index=WorldStateIndex(raw or text())))

def receipt(action,target,before,after,mutate=None):
    proof=hooks.basis(action,target,0,saved(before))
    if mutate:mutate(proof)
    return hooks.read_effect(action,target,0,{'gamestate':after,'date':DATE,'name':'synthetic','sha256':'b'*64},
        {'game_date':DATE,'department_effect_basis':proof})

@pytest.mark.parametrize('action,target',[
    ('add_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'count':3}),
    ('remove_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'count':3}),
    ('retrofit_template_design',{'template_id':20,'from_design_id':100,'to_design_id':101}),
    ('split_fleet_template',{'template_id':20}),
    ('upgrade_defense_platforms',{'starbase_id':0}),
])
def test_hooks_owned_bindings_and_runtime_models(action,target):
    s=saved(text(count=1) if action=='split_fleet_template' else None)
    selected=hooks.target_for(action,target)
    assert hooks.candidates(action,s,target=target)['candidates'][0]['parameters']==selected
    assert hooks.basis(action,target,0,s)['target']==selected
    assert hooks.bindings(action,target,0,s.snapshot.index)
    for p in hooks.parameters(action):p.encode(selected[p.name])

def test_quantity_native_count_and_nested_implementation_fields():
    b=hooks.bindings('add_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'growth_stage':1,'count':6},
                     0,saved().snapshot.index)
    assert [(r.field,r.storage_kind,r.reference_type,r.value) for r in b]==[
        ('fleet_template','ref','CFleetTemplate',20),('country','ref','CCountry',0),
        ('is_human_request','bool','',1),('ship_design.design','ref','CShipDesign',100),
        ('ship_design.growth_stage','u32','',1),('token_0xc','i32','',6)]
    b=hooks.bindings('remove_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'count':2},
                    0,saved().snapshot.index)
    assert 'country' not in {r.field for r in b}

@pytest.mark.parametrize('action,before,after',[
    ('add_fleet_template_ship',5,8),('remove_fleet_template_ship',5,2),
])
def test_exact_selected_quantity_only(action,before,after):
    target={'fleet_template_id':20,'design_id':100,'count':3}
    assert receipt(action,target,text(count=before),text(count=after,extra='resources={alloys=9999}'))['verified'] is True
    assert receipt(action,target,text(count=before),text(count=after+1))['verified'] is None

def test_removal_to_zero_can_remove_row_and_keep_global_design():
    target={'fleet_template_id':20,'design_id':100,'count':5}
    assert receipt('remove_fleet_template_ship',target,text(count=5),text(count=0))['verified'] is True

def test_quantity_scopes_do_not_choose_foreign_design_or_invalid_stage():
    for target in ({'fleet_template_id':20,'design_id':999,'count':1},{'fleet_template_id':20,'design_id':100,'growth_stage':2,'count':1},
                   {'fleet_template_id':21,'design_id':100,'count':1}):
        assert hooks.candidates('add_fleet_template_ship',saved(),target=target)['candidates']==[]
    assert hooks.candidates('remove_fleet_template_ship',saved(),target={'fleet_template_id':20,'design_id':100,'count':6})['candidates']==[]

def test_retrofit_declares_template_replacement_not_completed_ship_upgrade():
    target={'template_id':20,'from_design_id':100,'to_design_id':101}
    assert receipt('retrofit_template_design',target,text(count=5),text(count=5,design=101))['verified'] is True
    assert receipt('retrofit_template_design',target,text(count=5),text(count=4,design=101))['verified'] is None
    assert receipt('retrofit_template_design',target,text(count=5),text(count=5))['verified'] is None

def test_retrofit_source_is_owned_template_row_destination_is_current_catalog():
    old=text().replace('ship_design={100 101}', 'ship_design={101}')
    target={'template_id':20,'from_design_id':100,'to_design_id':101}
    assert hooks.candidates('retrofit_template_design',saved(old),target=target)['candidates']
    assert hooks.candidates('retrofit_template_design',saved(old),
        target={'template_id':20,'from_design_id':999,'to_design_id':101})['candidates']==[]
    assert hooks.candidates('retrofit_template_design',saved(old),
        target={'template_id':20,'from_design_id':100,'to_design_id':999})['candidates']==[]

def test_removal_can_reduce_an_owned_template_row_for_a_retired_design():
    old=text().replace('ship_design={100 101}', 'ship_design={101}')
    target={'fleet_template_id':20,'design_id':100,'count':1}
    assert hooks.candidates('remove_fleet_template_ship',saved(old),target=target)['candidates']
    assert hooks.bindings('remove_fleet_template_ship',target,0,saved(old).snapshot.index)
    for invalid in (dict(target,count=6),dict(target,growth_stage=1),dict(target,fleet_template_id=21)):
        assert hooks.candidates('remove_fleet_template_ship',saved(old),target=invalid)['candidates']==[]
    assert hooks.candidates('add_fleet_template_ship',saved(old),target=target)['candidates']==[]

def test_split_is_excess_over_quota_and_new_engine_fleet():
    target={'template_id':20}
    before=text(count=1)
    after=text(count=1,fleet7=(12,),new=25,extra='resources={energy=12345}')
    assert receipt('split_fleet_template',target,before,after)['verified'] is True
    assert receipt('split_fleet_template',target,before,text(count=1,fleet7=(12,),fleet8=(11,13)))['verified'] is None
    assert receipt('split_fleet_template',target,before,text(count=1))['verified'] is None
    assert hooks.candidates('split_fleet_template',saved(text(count=3)))['candidates']==[]

def test_provenance_and_missing_catalog_do_not_confirm():
    target={'fleet_template_id':20,'design_id':100,'count':3}
    assert receipt('add_fleet_template_ship',target,text(count=5),text(count=8),
                   lambda p:p.update(owner=1))['verified'] is None
    s=saved();s.visible['country_id']=1
    with pytest.raises(ValueError):hooks.candidates('remove_fleet_template_ship',s)
    s=saved();s.same_version=False
    assert hooks.candidates('remove_fleet_template_ship',s)['candidates']==[]

@pytest.mark.parametrize('action,target',[
    ('add_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'count':0}),
    ('remove_fleet_template_ship',{'fleet_template_id':20,'design_id':100,'count':True}),
    ('retrofit_template_design',{'template_id':20,'from_design_id':100,'to_design_id':100}),
    ('upgrade_defense_platforms',{'starbase_id':0,'country':1}),
])
def test_strict_targets(action,target):
    with pytest.raises(ValidationError):TARGET_MODELS[action].model_validate(target)

def platform_text(*,queued=False,paying=0,queue_owner=0,ship=11,orbit=0,kind='shipclass_military_station'):
    raw=text().replace('fleet_template=20',f'fleet_template=20\nship_class={kind}\n'+
        block('movement_manager',block('orbit',block('orbitable',f'starbase={orbit}'))),1)
    if queued:
        item='queue=5\npaying_country='+str(paying)+'\n'+block('buildable_ship_upgrade',
            f'ship={ship}\nship_design=101\n'+block('orbitable','starbase=0'))
        raw+=block('construction',block('queue_mgr',block('queues',block('5',
                f'owner={queue_owner}\ntype=ships\n'+block('items','501'))))+
                block('item_mgr',block('items',block('501',item))))
    return raw

def test_platform_upgrade_declares_new_queued_request_not_completion():
    target={'starbase_id':0}
    before=platform_text()
    after=platform_text(queued=True)
    assert receipt('upgrade_defense_platforms',target,before,after)['verified'] is True
    assert receipt('upgrade_defense_platforms',target,after,after)['verified'] is None
    assert receipt('upgrade_defense_platforms',target,before,before)['verified'] is None

@pytest.mark.parametrize('kwargs',[{'paying':1},{'queue_owner':1},{'ship':90},
    {'orbit':1},{'kind':'shipclass_military'}])
def test_platform_request_requires_exact_owned_platform_and_orbit(kwargs):
    before=platform_text(**{k:v for k,v in kwargs.items() if k in ('orbit','kind')})
    after=platform_text(queued=True,**kwargs)
    assert receipt('upgrade_defense_platforms',{'starbase_id':0},before,after)['verified'] is None

def test_missing_constructor_default_differs_from_malformed_count():
    target={'fleet_template_id':20,'design_id':100,'count':1}
    omitted=text(count=1).replace('count=1','')
    assert receipt('add_fleet_template_ship',target,omitted,text(count=2))['verified'] is True
    malformed=text(count=5).replace('count=5','count=unknown')
    assert hooks.candidates('remove_fleet_template_ship',saved(malformed))['candidates']==[]
    assert receipt('add_fleet_template_ship',target,text(count=1),malformed)['verified'] is None


def test_quantity_public_contract_has_no_template_id_alias():
    for action in ('add_fleet_template_ship','remove_fleet_template_ship'):
        with pytest.raises(ValidationError):
            TARGET_MODELS[action].model_validate({'template_id':20,'design_id':100,'count':1})
        target=TARGET_MODELS[action].model_validate({'fleet_template_id':20,'design_id':100,'count':1})
        assert target.growth_stage == 0
        assert {p.name:p.required for p in hooks.parameters(action)}['growth_stage'] is False
        assert [p.name for p in hooks.parameters(action) if p.required] == [
            'fleet_template_id', 'design_id', 'count']
    assert all(p.required for p in hooks.parameters('retrofit_template_design'))


def test_removal_discovery_emits_canonical_quantity_target():
    rows=hooks.candidates('remove_fleet_template_ship',saved())['candidates']
    assert rows[0]['parameters']=={
        'fleet_template_id':20,'design_id':100,'count':1,'growth_stage':0}
