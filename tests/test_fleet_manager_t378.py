"""Author offline tests, with synthetic saves only."""
import sys
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src'))
from iag.stellaris.execution import fleet_manager_t378_actions as hooks
from iag.stellaris.execution.fleet_manager_t378_state import state
from iag.stellaris.execution.fleet_manager_t378_targets import TARGET_MODELS
from iag.stellaris.state.state_index import WorldStateIndex

DATE = '2260.01.01'
def block(key, body):
    return f'{key}=\n{{\n'+''.join('\t'+s+'\n' for s in body.splitlines())+'}\n'

def gamestate(*, home=0, own=(7,8,9), fleet7=(11,12), fleet8=(13,), new=None,
              count=5, extra='', catalog=True, template_owner=0):
    fleet_ids = own + ((new,) if new is not None else ())
    manager = block('fleets_manager', block('owned_fleets', ''.join(f'fleet={i}\n' for i in fleet_ids))) if catalog else ''
    tm = block('fleet_template_manager', block('fleet_template', '20' if template_owner == 0 else ''))
    country = block('0', manager+tm+extra)+block('1',block('fleets_manager',block('owned_fleets','fleet=99'))+
        block('fleet_template_manager',block('fleet_template','20' if template_owner == 1 else '21')))
    fleets = (block('7',block('ships',' '.join(map(str,fleet7)))+'fleet_template=20')+
              block('8',block('ships',' '.join(map(str,fleet8))))+
              block('9',block('ships','90'))+block('99',block('ships','91')))
    if new is not None:
        fleets += block(str(new),block('ships','11'))
    ships = ''.join(block(str(i), f'fleet={9 if i==90 else 99 if i==91 else new if i==11 and new else 8 if i in fleet8 else 7}\n'
            +block('ship_design_implementation','design=100 upgrade=101 growth_stage=0')) for i in (11,12,13,90,91))
    templates = block('20','fleet=7\n'+block('home_base',block('orbitable',f'starbase={home}'))+
        block('fleet_template_design',block('',block('ship_design_implementation','design=100 upgrade=101 growth_stage=0')+f'count={count}').replace('=\n','\n',1)))
    return (f'date="{DATE}"\n'+block('country',country)+block('fleet',fleets)+block('ships',ships)+
            block('fleet_template',templates)+block('starbase_mgr',block('starbases',block('0','station=90')+block('1','station=91'))))

def saved(text=None):
    return SimpleNamespace(actor=0,same_version=True,
        visible={'country_id':0,'snapshot_id':'a'*64,'game_date':DATE},
        snapshot=SimpleNamespace(index=WorldStateIndex(text or gamestate())))

def receipt(action,target,after,before=None,mutate=None,date=DATE):
    proof=hooks.basis(action,target,0,saved(before))
    if mutate:mutate(proof)
    return hooks.read_effect(action,target,0,{'gamestate':after,'date':date,'name':'synthetic','sha256':'b'*64},
        {'game_date':DATE,'department_effect_basis':proof})

FIRST = [
    ('set_home_base',{'template_id':20,'starbase_id':0}),
    ('create_fleet',{'ship_id':11}),
    ('transfer_ships',{'ship_ids':[11,12],'fleet_id':8}),
    ('disband_fleet',{'fleet_id':7}),
    ('overwrite_fleet_template',{'template_id':20}),
    ('split_fleet_template',{'template_id':20}),
]
@pytest.mark.parametrize('action,target',FIRST)
def test_complete_offline_hooks(action,target):
    s=saved()
    assert hooks.candidates(action,s,target=target)['candidates'][0]['parameters']==target
    assert hooks.basis(action,target,0,s)['before']
    assert hooks.bindings(action,target,0,s.snapshot.index)
    for parameter in hooks.parameters(action):parameter.encode(target[parameter.name])

def test_typed_bindings_and_factory_defaults():
    s=saved()
    bindings=hooks.bindings('set_home_base',FIRST[0][1],0,s.snapshot.index)
    assert [(b.field,b.storage_kind,b.reference_type,b.value) for b in bindings]==[
        ('owner','ref','CCountry',0),('template','ref','CFleetTemplate',20),
        ('orbitable.starbase','ref','CStarbase',0),('is_human_request','bool','',1)]
    b=hooks.bindings('transfer_ships',FIRST[2][1],0,s.snapshot.index)
    assert b[-1].reference_ids==(11,12) and b[-1].reference_type=='CShip'
    assert not {'name','select'} & {v.field for v in b}
    b=hooks.bindings('disband_fleet',FIRST[3][1],0,s.snapshot.index)
    assert b[-1].reference_ids==(7,) and b[-1].reference_type=='CFleet'

@pytest.mark.parametrize('action,target',[
    ('set_home_base',{'template_id':20,'starbase_id':1}),
    ('set_home_base',{'template_id':21,'starbase_id':0}),
    ('create_fleet',{'ship_id':91}),
    ('transfer_ships',{'ship_ids':[11,91],'fleet_id':8}),
    ('transfer_ships',{'ship_ids':[11],'fleet_id':99}),
    ('disband_fleet',{'fleet_id':99}),
])
def test_only_owned_current_candidates(action,target):
    s=saved()
    assert hooks.candidates(action,s,target=target)['candidates']==[]
    with pytest.raises(ValueError):hooks.bindings(action,target,0,s.snapshot.index)

def test_no_implicit_destination_or_ship_batch():
    assert hooks.candidates('set_home_base',saved())['candidates']==[]
    assert hooks.candidates('transfer_ships',saved())['candidates']==[]
    assert len(hooks.candidates('disband_fleet',saved(),limit=1)['candidates'])==1
    assert hooks.candidates('disband_fleet',saved(),limit=1)['truncated']
    assert hooks.candidates('disband_fleet',saved(),where={'fleet_id':8})['candidates'][0]['parameters']=={'fleet_id':8}

def test_exact_declared_homebase():
    target={'template_id':20,'starbase_id':0}
    assert receipt('set_home_base',target,gamestate(home=0),gamestate(home=1))['verified'] is True
    assert receipt('set_home_base',target,gamestate(home=1))['verified'] is None

def test_new_fleet_requires_new_engine_id_and_exact_ship_membership():
    target={'ship_id':11}
    assert receipt('create_fleet',target,gamestate(fleet7=(12,),new=25))['verified'] is True
    assert receipt('create_fleet',target,gamestate(fleet7=(12,),fleet8=(11,13)))['verified'] is None
    assert receipt('create_fleet',target,gamestate(new=25))['verified'] is None

def test_hidden_global_identity_baseline_is_hashed():
    observed=state(saved().snapshot.index,0)
    assert '99' not in observed['fleets'] and '91' not in observed['ship_memberships']
    assert 'seen_fleet_ids' not in observed
    assert all(len(value)==64 for value in observed['seen_fleet_id_hashes'])

def test_transfer_only_selected_ships_and_no_world_invariant():
    target={'ship_ids':[11,12],'fleet_id':8}
    assert receipt('transfer_ships',target,gamestate(fleet7=(),fleet8=(11,12,13),extra='resources={alloys=999}'))['verified'] is True
    assert receipt('transfer_ships',target,gamestate(fleet7=(12,),fleet8=(11,13)))['verified'] is None

def test_disband_retires_catalog_global_object_may_remain():
    target={'fleet_id':7}
    after=gamestate(own=(8,9),extra='resources={energy=12345}')
    assert '7=' in after
    assert receipt('disband_fleet',target,after)['verified'] is True
    assert receipt('disband_fleet',target,gamestate(catalog=False))['verified'] is None
    assert receipt('disband_fleet',target,gamestate())['verified'] is None

def test_disband_reads_native_killed_property_before_catalog_cleanup():
    target={'fleet_id':7}
    after=gamestate().replace('fleet_template=20',
        'fleet_template=20\n'+block('properties','killed=yes'),1)
    assert receipt('disband_fleet',target,after)['verified'] is True
    observed=state(saved(after).snapshot.index,0)
    assert observed['killed_owned_fleet_ids']==[7]
    assert hooks.candidates('disband_fleet',saved(after),target=target)['candidates']==[]
    assert hooks.candidates('create_fleet',saved(after),target={'ship_id':11})['candidates']==[]

def test_overwrite_uses_actual_ship_design_implementation_counts():
    target={'template_id':20}
    assert receipt('overwrite_fleet_template',target,gamestate(count=2))['verified'] is True
    assert receipt('overwrite_fleet_template',target,gamestate(count=4))['verified'] is None

@pytest.mark.parametrize('field,value',[('owner',1),('snapshot_id',None),('action_type','other'),
    ('target',{'fleet_id':8}),('game_date','2259.01.01')])
def test_receipt_provenance(field,value):
    assert receipt('disband_fleet',{'fleet_id':7},gamestate(own=(8,9)),
                   mutate=lambda p:p.update({field:value}))['verified'] is None

def test_old_date_version_and_actor():
    assert receipt('disband_fleet',{'fleet_id':7},gamestate(own=(8,9)),date='2259.01.01')['verified'] is None
    s=saved();s.visible['country_id']=1
    with pytest.raises(ValueError):hooks.candidates('disband_fleet',s)
    s=saved();s.same_version=False
    assert hooks.candidates('disband_fleet',s)['candidates']==[]

@pytest.mark.parametrize('action,target',[
    ('disband_fleet',{'fleet_id':True}),('disband_fleet',{'fleet_id':0xFFFFFFFF}),
    ('create_fleet',{'ship_id':11,'actor':1}),
    ('transfer_ships',{'ship_ids':[11,11],'fleet_id':8}),
    ('set_home_base',{'template_id':'20','starbase_id':0}),
])
def test_strict_immutable_targets(action,target):
    with pytest.raises(ValidationError):TARGET_MODELS[action].model_validate(target)
