"""Author offline tests: own PE replay and compiled fake-engine lifecycle."""
from pathlib import Path
import json
import os
import subprocess
import sys

WT=Path(__file__).resolve().parents[1]
ROOT=WT.parents[2]
OUT=ROOT/'.ogas-team/theaters/actions/S-12/W7-design-value'
RECOVERY=WT/'services/stellaris_native_runtime/tools/sdk_recovery'
INCLUDE=WT/'services/stellaris_native_runtime/include'
PE=ROOT/'.ogas-team/shared/windows-exes/stellaris-4.6.2-windows-steam-27144646.exe'
PRIOR=ROOT/'.ogas-team/theaters/actions/S-12/W7-ship-design/pe/recovery.json'
INSPECTION=OUT/'pe/values.json'
sys.path.insert(0,str(WT/'src'))


def run_logged(args, directory, filename):
    directory.mkdir(parents=True,exist_ok=True)
    log=directory/filename
    with log.open('w',encoding='utf-8') as f:
        f.write('COMMAND: '+' '.join(str(v) for v in args)+'\n');f.flush()
        result=subprocess.run([str(a) for a in args],cwd=directory,stdout=f,stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW,
                              env={**os.environ,'PYTHONDONTWRITEBYTECODE':'1'})
    assert result.returncode==0,log.read_text(encoding='utf-8',errors='replace')[-7000:]
    return log


def test_exact_own_pe_replay():
    replay=OUT/'tests/replay'
    header=replay/'ship_design_value_profile_t378.generated.h'
    run_logged([sys.executable,'-B',RECOVERY/'ship_design_value_profile_t378.py',
                '--exe',PE,'--prior',PRIOR,'--inspection',INSPECTION,
                '--out',replay,'--header',header],replay,'replay.log')
    assert header.read_bytes()==(INCLUDE/'iag_native_runtime'/header.name).read_bytes()
    definitions='ship_design_definitions_profile_t378.generated.h'
    assert (replay/definitions).read_bytes()==(INCLUDE/'iag_native_runtime'/definitions).read_bytes()
    profile=json.loads((replay/'profile.json').read_text(encoding='utf-8'))
    assert profile['execution']=='not performed'
    assert profile['profile']['design_size']==0x208
    assert profile['profile']['upgrade_mask']==0x40
    assert profile['profile']['stage_stride']==0x110
    assert profile['profile']['section_size']==0x60
    assert profile['profile']['component_stride']==0x20


def test_fake_engine_cpp_lifecycle():
    build=OUT/'tests/cpp'
    build.mkdir(parents=True,exist_ok=True)
    vc=Path('C:/Program Files (x86)/Microsoft Visual Studio/2022/BuildTools/VC/Auxiliary/Build/vcvars64.bat')
    assert vc.is_file(),'MSVC vcvars64.bat is required for this offline test'
    source=WT/'services/stellaris_native_runtime/tests/ship_design_value_t378_test.cpp'
    binary=build/'ship_design_value_t378_test.exe'
    fixture=build/'complete_blueprint.txt'
    from iag.stellaris.execution.ship_design_value_models_t378 import CompleteShipDesignBlueprintT378
    from iag.stellaris.execution.ship_design_value_codec_t378 import design_value_binding
    blueprint=CompleteShipDesignBlueprintT378.model_validate({
        'name':'Own immutable design with a long UTF-8 name 舰',
        'role':'own_role','fleet_specialization_tag':'own_fleet_specialization',
        'graphical_culture':'mammalian_01','upgrade_components_automatically':True,
        'growth_stages':[{
            'ship_size':size,'sections':[{
                'slot':slot,'template':'own_template',
                'components':[{'slot':'SMALL_GUN_01','component_id':'LASER_1'},
                              {'slot':'LONG_COMPONENT_SLOT_OWN_02','component_id':'MASS_DRIVER_1'}],
            } for slot in ('bow','stern')],
            'required_components':['FISSION_REACTOR','SHIP_THRUSTER_1'],
        } for size in ('corvette','destroyer')],
    })
    before=blueprint.model_dump_json()
    binding=design_value_binding(blueprint)
    assert blueprint.model_dump_json()==before
    assert binding['field']=='design' and binding['storage_kind']=='ship_design_value'
    fixture.write_text(binding['value'],encoding='utf-8')
    batch=build/'build_and_run.cmd'
    batch.write_text(
        '@echo off\n'
        f'call "{vc}" > "{build / "environment.log"}" 2>&1\n'
        'if errorlevel 1 exit /b %errorlevel%\n'
        f'cl /nologo /std:c++20 /EHsc /W4 /utf-8 /Od /I"{INCLUDE}" "{source}" '
        f'/Fo"{build / "value.obj"}" /Fe"{binary}" /link /INCREMENTAL:NO '
        f'> "{build / "compile.log"}" 2>&1\n'
        'if errorlevel 1 exit /b %errorlevel%\n'
        f'"{binary}" "{fixture}" > "{build / "run.log"}" 2>&1\n'
        'exit /b %errorlevel%\n',encoding='utf-8')
    run_logged(['cmd.exe','/d','/c',batch],build,'runner.log')
    assert (build/'run.log').read_text().startswith('PASS ')


def test_profile_identity_is_native_allocated():
    profile=json.loads((OUT/'generated/profile.json').read_text(encoding='utf-8'))
    p=profile['profile']
    assignment=profile['functions'][hex(p['assign'])]
    assert not any(w['field']==f"this+{p['design_id']:#x}" for w in assignment['writes'])
    prior=json.loads(PRIOR.read_text(encoding='utf-8'))
    assert prior['lifecycle']['constructor_default_id']==0xFFFFFFFF
