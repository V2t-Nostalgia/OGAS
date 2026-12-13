"""Replay exact own PE and compare generated producer profile; never loads a game."""
import json
from copy import deepcopy
import subprocess
import sys
from pathlib import Path

WT=Path(__file__).resolve().parents[1]
ROOT=WT.parents[2]
OUT=ROOT/'.ogas-team/theaters/actions/S-12/W7-fleet-manager'

def test_exact_own_pe_replay():
    out=OUT/'test-replay'
    out.mkdir(exist_ok=True)
    generated=out/'fleet_manager_t378_profile.generated.h'
    command=[sys.executable,'-B',str(WT/'services/stellaris_native_runtime/tools/sdk_recovery/fleet_manager_t378_profile.py'),
             '--exe',str(ROOT/'.ogas-team/shared/windows-exes/stellaris-4.6.2-windows-steam-27144646.exe'),
             '--commands',str(ROOT/'.ogas-team/theaters/pipeline/S-1/delivery-final-462/commands.json'),
             '--team',str(ROOT/'.ogas-team'),'--out',str(out),'--header',str(generated)]
    with (out/'replay.log').open('w',encoding='utf-8') as log:
        result=subprocess.run(command,cwd=WT,stdout=log,stderr=subprocess.STDOUT,
                              creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode==0,(out/'replay.log').read_text(encoding='utf-8')
    assert generated.read_bytes()==(WT/'services/stellaris_native_runtime/include/iag_native_runtime/fleet_manager_t378_profile.generated.h').read_bytes()
    profile=json.loads((out/'profile.json').read_text(encoding='utf-8'))
    assert len(profile['commands'])==8
    assert profile['starbase_kind']==2
    assert all(c['cost_status']=='unknown' for c in profile['commands'])

def _run(rule,out,*extra):
    out.mkdir(exist_ok=True)
    command=[sys.executable,'-B',str(WT/'services/stellaris_native_runtime/tools/sdk_recovery'/rule),
             '--exe',str(ROOT/'.ogas-team/shared/windows-exes/stellaris-4.6.2-windows-steam-27144646.exe'),*extra]
    with (out/'replay.log').open('w',encoding='utf-8') as log:
        result=subprocess.run(command,cwd=WT,stdout=log,stderr=subprocess.STDOUT,creationflags=subprocess.CREATE_NO_WINDOW)
    assert result.returncode==0,(out/'replay.log').read_text(encoding='utf-8')

def test_complete_composition_native_value_replay():
    out=OUT/'composition-test-replay'
    generated=out/'fleet_composition_t378_profile.generated.h'
    _run('fleet_composition_t378_locator.py',out,
         '--commands',str(ROOT/'.ogas-team/theaters/pipeline/S-1/delivery-final-462/commands.json'),
         '--team',str(ROOT/'.ogas-team'),'--out',str(out),'--header',str(generated))
    assert generated.read_bytes()==(WT/'services/stellaris_native_runtime/include/iag_native_runtime/fleet_composition_t378_profile.generated.h').read_bytes()
    profile=json.loads((out/'composition-profile.json').read_text(encoding='utf-8'))
    assert len(profile['commands'])==3
    assert all(c['quantity_loop'] for c in profile['commands'] if c['quantity_offset'] is not None)

def test_platform_callback_and_native_save_vocabulary_replay():
    out=OUT/'platform-test-replay'
    generated=out/'fleet_composition_t378_profile.py'
    _run('fleet_composition_t378_platform_locator.py',out,
         '--recovery',str(OUT/'test-replay/recovery.json'),'--out',str(out),
         '--python-profile',str(generated))
    assert generated.read_bytes()==(WT/'src/iag/stellaris/execution/fleet_composition_t378_profile.py').read_bytes()
    result=json.loads((out/'platform-recovery.json').read_text(encoding='utf-8'))
    assert len(result['callbacks'])==1 and result['candidate_selectors']

def test_sdk_overlay_is_scoped_nonmutating_and_producer_bound():
    sys.path.insert(0,str(WT/'services/stellaris_native_runtime/tools/sdk_recovery'))
    from fleet_manager_t378_catalog import extend_catalog
    base=json.loads((ROOT/'.ogas-team/theaters/pipeline/S-1/delivery-final-462/windows_sdk.json').read_text(encoding='utf-8'))
    before=deepcopy(base)
    fleet=json.loads((OUT/'pe/profile.json').read_text(encoding='utf-8'))
    composition=json.loads((OUT/'pe/composition-profile.json').read_text(encoding='utf-8'))
    result=extend_catalog(base,fleet,composition)
    assert base==before
    changed={c['token_name'] for c,old in zip(result['commands'],base['commands']) if c!=old}
    assert len(changed)==11 and 'merge_fleets_command' not in changed
    command=next(c for c in result['commands'] if c['token_name']=='retrofit_design_from_fleet_template')
    value=next(f for f in command['fields'] if f['name']=='to_design.design')
    assert value['native_assignment_required'] and value['ref']=='CShipDesign'
    wrong=deepcopy(fleet);wrong['executable_sha256']='0'*64
    import pytest
    with pytest.raises(ValueError):extend_catalog(base,wrong)
