"""Synthetic receipts and typed hooks only; never opens game/user save files."""
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.stellaris.execution.ship_design_actions_t378 import (
    COMMANDS, basis, bindings, candidates, catalog_state, parameters, read_effect,
)
from iag.stellaris.execution.ship_design_targets_t378 import (
    ConfigureAutoShipDesignTarget, DeleteShipDesignTarget, ShipDesignBlueprint,
    SetShipDesignUpgradeTarget, CreateShipDesignTargetT378, UpdateShipDesignTargetT378,
)
from iag.stellaris.state.state_index import WorldStateIndex

DATE = '2260.01.01'
def block(key, content):
    return f'{key}=\n{{\n'+ '\n'.join('\t'+line for line in content.splitlines())+'\n}\n'

def state(ids=(100, 101), flag='no', *, country=True, collection=True, id_field=True,
          global_design=True, foreign_ids=(200,), upgrade=0xFFFFFFFF, extra='',
          design12=100, upgrade12=None):
    listing=block('ship_design', ' '.join(map(str, ids))) if id_field else ''
    cat=block('ship_design_collection', listing + (f'auto_gen_design={flag}\n' if flag is not None else '')) if collection else ''
    actor=cat+block('fleets_manager',block('owned_fleets','fleet=7'))+extra
    countries=(block('0',actor) if country else '') + block('1',block('ship_design_collection',block('ship_design',' '.join(map(str,foreign_ids)))+'auto_gen_design=yes'))
    design=block('ship_design', block('100','name={key="A" literal=yes}')+block('101','name={key="B" literal=yes}')+block('200','name={key="Foreign" literal=yes}')) if global_design else ''
    return (f'date="{DATE}"\n'+block('country',countries)+design
            +block('fleet',block('7',block('ships','11 12'))+block('8',block('ships','99')))
            +block('ships',block('11',f'ship_design_implementation={{design=100 upgrade={upgrade}}}')
                          +block('12',f'ship_design_implementation={{design={design12} upgrade={upgrade if upgrade12 is None else upgrade12}}}')
                          +block('99','ship_design_implementation={design=200 upgrade=101}')))

def saved(text=None):
    return SimpleNamespace(actor=0, same_version=True, snapshot=SimpleNamespace(index=WorldStateIndex(text or state())),
                           visible={'country_id':0,'snapshot_id':'a'*64,'game_date':DATE})

def receipt(action, target, before, after, mutate=None, date=DATE):
    proof=basis(action,target,0,saved(before),request_id='test-request')
    if mutate:mutate(proof)
    return read_effect(action,target,0,{'gamestate':after,'date':date,'name':'synthetic','sha256':'b'*64},
                       {'department_effect_basis':proof,'game_date':DATE})

@pytest.mark.parametrize('action,target',[
    ('delete_ship_design',{'design_id':100}),
    ('configure_auto_ship_design',{'enabled':True}),
    ('set_ship_design_upgrade_target',{'design_id':101,'ship_ids':[11,12]}),
])
def test_full_offline_hooks(action,target):
    snap=saved()
    assert candidates(action,snap,target=target)['candidates'][0]['parameters']==target
    proof=basis(action,target,0,snap,request_id='r')
    assert proof['target']==target and proof['owner']==0 and proof['request_id']=='r'
    assert bindings(action,target,0,snap.snapshot.index)
    for parameter in parameters(action):parameter.encode(target[parameter.name])

def test_candidates_scope_and_exact_ref_types():
    snap=saved()
    assert [x['parameters'] for x in candidates('delete_ship_design',snap)['candidates']]==[{'design_id':100},{'design_id':101}]
    result=bindings('delete_ship_design',{'design_id':100},0,snap.snapshot.index)
    assert [(x.field,x.storage_kind,x.reference_type,x.value) for x in result]==[
        ('country','ref','CCountry',0),('design','ref','CShipDesign',100)]
    with pytest.raises(ValueError):bindings('delete_ship_design',{'design_id':200},0,snap.snapshot.index)
    with pytest.raises(ValueError):basis('delete_ship_design',{'design_id':200},0,snap)

def test_requested_auto_flag_and_own_owner_type():
    result=bindings('configure_auto_ship_design',{'enabled':False},0,saved().snapshot.index)
    assert [(r.field,r.value,r.storage_kind) for r in result]==[
        ('country',0,'ref'),('setting',0,'bool'),('ship_owner_type',0,'i32')]
    assert candidates('configure_auto_ship_design',saved())['already_in_effect']==[{'enabled':False}]
    assert receipt('configure_auto_ship_design',{'enabled':True},state(),state(flag='yes'))['verified'] is True
    assert receipt('configure_auto_ship_design',{'enabled':False},state(flag='yes'),state())['verified'] is True
    # The same requested state is an idempotent state observation, not a blind toggle.
    assert receipt('configure_auto_ship_design',{'enabled':False},state(),state())['verified'] is True

def test_delete_catalog_retirement_preserves_global_and_ship_refs():
    out=receipt('delete_ship_design',{'design_id':100},state(),state(ids=(101,)))
    assert out['verified'] is True and out['reason']=='exact_design_left_actor_catalog'
    assert '100' in state(ids=(101,))  # the global design and ship implementation remain

def test_unrelated_changes_do_not_invalidate_declared_effect():
    before=state(extra='resources={minerals=500 energy=20}')
    after=state(ids=(101,500),flag='yes',foreign_ids=(),extra='resources={minerals=700 energy=1}')
    assert receipt('delete_ship_design',{'design_id':100},before,after)['verified'] is True
    assert receipt('configure_auto_ship_design',{'enabled':True},state(),after)['verified'] is True

@pytest.mark.parametrize('kwargs',[{'country':False},{'collection':False},{'id_field':False}])
def test_absent_catalog_evidence_is_unknown(kwargs):
    assert receipt('delete_ship_design',{'design_id':100},state(),state(**kwargs))['verified'] is None

def test_empty_explicit_catalog_proves_retirement():
    assert receipt('delete_ship_design',{'design_id':100},state(),state(ids=()))['verified'] is True

@pytest.mark.parametrize('flag',['maybe','0'])
def test_missing_or_non_boolean_auto_setting_not_false(flag):
    snap=saved(state(flag=flag))
    assert candidates('configure_auto_ship_design',snap)['candidates']==[]
    assert receipt('configure_auto_ship_design',{'enabled':False},state(flag='yes'),state(flag=flag))['verified'] is None

def test_omitted_auto_setting_is_writer_default_true():
    after = state(flag=None)
    assert catalog_state(WorldStateIndex(after), 0)['automatic_design_enabled'] is True
    assert receipt('configure_auto_ship_design', {'enabled': True}, state(), after)['verified'] is True
    assert candidates('configure_auto_ship_design', saved(after))['already_in_effect'] == [{'enabled': True}]
    duplicate = state(flag='no\nauto_gen_design=yes')
    assert catalog_state(WorldStateIndex(duplicate), 0)['automatic_design_enabled'] is None
    assert receipt('configure_auto_ship_design', {'enabled': True}, state(), duplicate)['verified'] is None

def test_foreign_flag_and_global_disappearance_are_not_actor_effect():
    assert receipt('delete_ship_design',{'design_id':100},state(),state(global_design=False))['verified'] is None
    assert receipt('configure_auto_ship_design',{'enabled':True},state(),state())['verified'] is None

@pytest.mark.parametrize('field,value',[('owner',1),('action_type','other'),('snapshot_id',None),('game_date','2250.01.01'),('target',{'design_id':101})])
def test_basis_provenance_is_bound(field,value):
    assert receipt('delete_ship_design',{'design_id':100},state(),state(ids=(101,)),lambda p:p.update({field:value}))['verified'] is None

def test_older_save_and_wrong_visible_actor_do_not_confirm():
    assert receipt('delete_ship_design',{'design_id':100},state(),state(ids=(101,)),date='2259.01.01')['verified'] is None
    snap=saved();snap.visible['country_id']=1
    with pytest.raises(ValueError):candidates('delete_ship_design',snap)
    snap=saved();snap.same_version=False
    assert candidates('delete_ship_design',snap)['candidates']==[]

def test_strict_targets_reject_actor_override_coercion_and_duplicate_ships():
    for model,value in [(DeleteShipDesignTarget,{'design_id':True}),(DeleteShipDesignTarget,{'design_id':0xFFFFFFFF}),
                        (DeleteShipDesignTarget,{'design_id':1,'country':1}),
                        (ConfigureAutoShipDesignTarget,{'enabled':'yes'}),
                        (SetShipDesignUpgradeTarget,{'design_id':101,'ship_ids':[11,11]})]:
        with pytest.raises(ValidationError):model.model_validate(value)

def test_models_fit_existing_action_spec_contract():
    from iag.stellaris.execution.action_registry import _pending_native, SemanticTarget
    # The shared registry wraps independent models after defining SemanticTarget;
    # the model module can then be imported first without a registry cycle.
    class RegistryDeleteTarget(DeleteShipDesignTarget, SemanticTarget):
        pass
    class RegistryAutoTarget(ConfigureAutoShipDesignTarget, SemanticTarget):
        pass
    assert _pending_native('delete_ship_design',RegistryDeleteTarget).validate_target({'design_id':100}).design_id==100
    assert _pending_native('configure_auto_ship_design',RegistryAutoTarget).validate_target({'enabled':True}).enabled is True

def test_filters_and_nested_flag_do_not_escape_scope():
    snap=saved()
    assert candidates('delete_ship_design',snap,where={'design_id':101})['candidates'][0]['parameters']=={'design_id':101}
    assert candidates('delete_ship_design',snap,limit=1)['truncated'] is True
    with pytest.raises(ValueError):candidates('delete_ship_design',snap,where={'country':1})
    text=state(flag='no').replace('ship_design_collection=\n\t{', 'ship_design_collection=\n\t{\n\t\tnested={auto_gen_design=yes}',1)
    assert catalog_state(WorldStateIndex(text),0)['automatic_design_enabled'] is False

def test_upgrade_targets_are_exact_owned_ships_not_completed_refits():
    target={'design_id':101,'ship_ids':[11,12]}
    out=receipt('set_ship_design_upgrade_target',target,state(),state(upgrade=101))
    assert out['verified'] is True
    assert out['observed']['after']['ships']['11']['design']==100
    with pytest.raises(ValueError):bindings('set_ship_design_upgrade_target',{'design_id':101,'ship_ids':[99]},0,saved().snapshot.index)
    # One selected ship still has its old target: cannot prove the requested set.
    after=state(upgrade=101, upgrade12=4294967295)
    assert receipt('set_ship_design_upgrade_target',target,state(),after)['verified'] is None


def test_current_design_and_already_selected_upgrade_are_not_new_upgrade_candidates():
    action = 'set_ship_design_upgrade_target'
    assert not candidates(action, saved(), target={'design_id':100,'ship_ids':[11]})['candidates']
    assert not candidates(action, saved(state(upgrade=101)),
                          target={'design_id':101,'ship_ids':[11]})['candidates']
    assert not candidates(action, saved(state(design12=101)),
                          target={'design_id':101,'ship_ids':[11,12]})['candidates']

def blueprint():
    return {'name':'Complete design','entity':'','graphical_culture':'humanoid_01',
            'growth_stages':[{'ship_size':'corvette','sections':[{'slot':'mid','template':'CORVETTE_MID_M1S1',
                'components':[{'slot':'SMALL_GUN_01','component_id':'SMALL_LASER_1'}]}],
                'required_components':['CORVETTE_FISSION_REACTOR','SHIP_THRUSTER_1']}]}

def test_blueprint_is_deeply_immutable_and_not_a_rename_only_copy():
    data=blueprint();model=ShipDesignBlueprint.model_validate(data)
    data['growth_stages'][0]['sections'][0]['components'][0]['component_id']='MODIFIED'
    assert model.growth_stages[0].sections[0].components[0].component_id=='SMALL_LASER_1'
    with pytest.raises(ValidationError):model.growth_stages[0].sections[0].template='OTHER'
    assert CreateShipDesignTargetT378(blueprint=model).blueprint==model
    assert UpdateShipDesignTargetT378(design_id=100,blueprint=model).design_id==100
    with pytest.raises(ValidationError):CreateShipDesignTargetT378.model_validate({'name':'Renamed only','source_design_id':100})
    bad=blueprint();bad['growth_stages'][0]['sections']*=2
    with pytest.raises(ValidationError):ShipDesignBlueprint.model_validate(bad)

def test_owned_blueprint_preserves_components_and_required_components():
    from iag.stellaris.execution.ship_design_blueprint_t378 import owned_blueprint, blueprint_digest
    raw=('name={key="A" literal=yes}\ngraphical_culture="humanoid_01"\n'
         'growth_stages={ { ship_size="corvette" parent=4294967295\n'
         'section={template="CORVETTE_MID_M1S1" slot="mid"\n'
         'component={slot="SMALL_GUN_01" template="SMALL_LASER_1"} }\n'
         'required_component="CORVETTE_FISSION_REACTOR"\nrequired_component="SHIP_THRUSTER_1" } }')
    text=state().replace('name={key="A" literal=yes}',raw)
    value=owned_blueprint(WorldStateIndex(text),0,100)
    assert value.name=='A'
    assert value.growth_stages[0].sections[0].components[0].component_id=='SMALL_LASER_1'
    assert value.growth_stages[0].required_components==('CORVETTE_FISSION_REACTOR','SHIP_THRUSTER_1')
    assert len(blueprint_digest(value))==64
    with pytest.raises(ValueError):owned_blueprint(WorldStateIndex(text),0,200)

def test_catalog_overlay_leaves_parent_input_unchanged():
    import importlib.util
    from pathlib import Path
    path=Path(__file__).resolve().parents[1]/'services/stellaris_native_runtime/tools/sdk_recovery/ship_design_catalog_t378.py'
    spec=importlib.util.spec_from_file_location('t378_catalog',path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    catalog={'sha256':'own','commands':[{'token_name':'set_ship_design_upgrade_command',
               'fields':[{'name':'ships','ref':''}]}]}
    recovery={'exe_sha256':'own','commands':[{'name':'set_ship_design_upgrade_command','fields':[]}],
        'reference_arrays':[{'command':'set_ship_design_upgrade_command','field':'ships',
        'element_type':'CShip','allocator':'0x123','field_offset':32,'array_vtable':'0x456','free_data':'0x789','rule':'own test'}]}
    result=module.extend_catalog(catalog,recovery)
    assert catalog['commands'][0]['fields'][0]['ref']==''
    field=result['commands'][0]['fields'][0]
    assert field['ref']=='CShip' and field['assignment_rva']==0x123 and field['native_assignment_required'] is False
    with pytest.raises(ValueError):module.extend_catalog(catalog,{**recovery,'exe_sha256':'another'})
