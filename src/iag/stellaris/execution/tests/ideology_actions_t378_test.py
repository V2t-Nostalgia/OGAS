"""Prepared for serial parent execution. W8 does not execute tests."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.stellaris.execution import ideology_actions_t378 as ideology
from iag.stellaris.execution.ideology_actions_t378_targets import (
    AdoptIdeologyTargetT378, SelectIdeologyTenetTargetT378, RerollIdeologyTenetsTargetT378,
)
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.state.state_index import WorldStateIndex

# Synthetic fixtures below are solely test memory. Actual-save group generation
# never uses these IDs or substitutes them for absent game objects.
HIGH=0xF1000007


def state(*,adopted=HIGH,selected="tenet_a",rerolls=0,queue=True,literal="Old",custodian=0):
    active='12' if selected else ''
    queue_text=f'ideology_action={{ {HIGH}={{ value={{ "test_lasting" }} }} }}' if queue else ''
    return f'''
country={{
 0=
 {{
 modules={{ standard_ideology_module={{
 adopted_ideology={adopted if adopted is not None else 4294967295}
 detected_ideologies={{ {HIGH} }} active_tenets={{ {active} }} {queue_text}
 }} }}
 }}
 8={{ modules={{ standard_ideology_module={{}} }} }}
}}
ideologies={{ ideologies={{
 {HIGH}={{ origin=8 custodian={custodian} name={{ key="{literal}" literal=yes }}
 pending_tenets={{ {{ tenets={{ "tenet_a" "tenet_b" }} tenets_rerolls_count={rerolls} }} }}
 }}
}} }}
tenets={{ 12={{ type="{selected or 'tenet_a'}" tier=1 }} }}
'''


def saved(text,definitions=("action_adopt_ideology","action_abandon_ideology","tenet_a","tenet_b","test_lasting")):
    class Node:
        def scalar(self,key):
            return "1" if key=="first_tier" else None
        def all(self,key):
            return [object()] if key=="tier" else []
    rules=SimpleNamespace(families={"ideologies":{key:(SimpleNamespace(),Node()) for key in definitions}})
    return SimpleNamespace(same_version=True,rules=rules,
        snapshot=SimpleNamespace(index=WorldStateIndex(text)),
        visible={"country_id":0,"snapshot_id":"synthetic-only","game_date":"2255.01.01"})


def test_strict_immutable_complete_targets():
    with pytest.raises(ValidationError):
        AdoptIdeologyTargetT378(ideology_id=True)
    with pytest.raises(ValidationError):
        SelectIdeologyTenetTargetT378(ideology_id=HIGH,tenet_id=12)
    model=SelectIdeologyTenetTargetT378(ideology_id=HIGH,tenet_key="tenet_a",tier=1,index=0)
    assert model.ideology_id==HIGH
    with pytest.raises(ValidationError):
        model.index=1
    for amendment in (0,"false"):
        with pytest.raises(ValidationError):
            RerollIdeologyTenetsTargetT378(ideology_id=HIGH,tier=1,index=0,amendment=amendment)
    assert RerollIdeologyTenetsTargetT378(ideology_id=HIGH,tier=1,index=0,amendment=True).amendment


def test_all_tools_boot_and_defaultoff_registry_once():
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS,WINDOWS_462
    from iag.stellaris.execution.windows_department import tools
    provider=SimpleNamespace(context={"platform":"windows-x64","mode":"session"},
        store=SimpleNamespace(context=SimpleNamespace(build_id=WINDOWS_462),contracts=lambda:()))
    # Use the actual Windows-session context contract, not a six-row tool mock.
    descriptions=tools(provider)
    assert set(ideology.MODELS)<= {t.action_type for t in descriptions}
    for action in ideology.MODELS:
        row=PRODUCT_ACTIONS[action]
        assert not row.default_enabled and not row.managed_migrated and not row.presets
        assert row.actor_field=="country"
        assert next(t for t in descriptions if t.action_type==action).verification_state=="build_validation_pending"
        assert builtin_action_registry().get(action).target_model.model_config["strict"]


def test_real_definition_keys_and_index_are_bound_without_ID_alias():
    source=saved(state(selected=None))
    result=ideology.candidates(ideology.SELECT,source)
    assert result["candidates"]
    target=result["candidates"][0]["parameters"]
    assert target=={"ideology_id":HIGH,"tenet_key":"tenet_a","tier":1,"index":0}
    bindings=ideology.bindings(ideology.SELECT,target,0,source.snapshot.index)
    assert {b.field for b in bindings}=={"country","ideology","tenet","tier","index"}
    assert next(b for b in bindings if b.field=="ideology").value==HIGH
    tenet=next(b for b in bindings if b.field=="tenet")
    assert tenet.storage_kind=="definition_pointer" and tenet.text_value=="tenet_a" and not tenet.value
    payload=json.dumps([b.model_dump(mode="json") for b in bindings],sort_keys=True)
    assert payload!=json.dumps([b.model_dump(mode="json") for b in ideology.bindings(
        ideology.SELECT,{**target,"tenet_key":"tenet_b"},0,source.snapshot.index)],sort_keys=True)
    with pytest.raises(ValueError):
        ideology.bindings(ideology.SELECT,{**target,"index":1},0,source.snapshot.index)


def test_foreign_current_custody_has_no_select_or_rename_candidate():
    source=saved(state(custodian=8))
    assert ideology.candidates(ideology.SELECT,source)["candidates"]==[]
    assert ideology.candidates(ideology.RENAME,source,target={"ideology_id":HIGH,"new_name":"New"})["candidates"]==[]
    with pytest.raises(ValueError):
        ideology.bindings(ideology.RENAME,{"ideology_id":HIGH,"new_name":"New"},0,source.snapshot.index)


def test_amendment_uses_real_current_active_slot_and_tier():
    source=saved(state())
    target={"ideology_id":HIGH,"tier":1,"index":0,"amendment":True}
    assert target in [r["parameters"] for r in ideology.candidates(ideology.REROLL,source)["candidates"]]
    binding=ideology.bindings(ideology.REROLL,target,0,source.snapshot.index)[-1]
    assert binding.field=="amendment" and binding.value==1
    with pytest.raises(ValueError):
        ideology.bindings(ideology.REROLL,{**target,"index":2},0,source.snapshot.index)


def test_cancel_only_current_saved_action_identity():
    target={"ideology_id":HIGH,"action_key":"test_lasting"}
    source=saved(state())
    assert ideology.candidates(ideology.CANCEL,source)["candidates"][0]["parameters"]==target
    assert ideology.bindings(ideology.CANCEL,target,0,source.snapshot.index)[-1].text_value=="test_lasting"
    assert ideology.candidates(ideology.CANCEL,saved(state(queue=False)))["candidates"]==[]


def receipt(action,target,before,after):
    source=saved(before)
    proof=ideology.basis(action,target,0,source)
    post={"game_date":"2255.01.01","department_effect_basis":proof}
    save={"gamestate":after,"date":"2255.01.01","sha256":"after","name":"synthetic"}
    return ideology.read_effect(action,target,0,save,post)


def test_exact_declared_transitions_without_unrelated_resource_comparisons():
    target={"ideology_id":HIGH}
    old=ideology.measure(ideology.ADOPT,target,0,WorldStateIndex(state(adopted=None)))
    new=ideology.measure(ideology.ADOPT,target,0,WorldStateIndex(state()))
    assert ideology.transition(ideology.ADOPT,target,old,new)
    assert not ideology.transition(ideology.ADOPT,target,old,old)
    select={"ideology_id":HIGH,"tenet_key":"tenet_b","tier":1,"index":0}
    a=ideology.measure(ideology.SELECT,select,0,WorldStateIndex(state()))
    b=ideology.measure(ideology.SELECT,select,0,WorldStateIndex(state(selected="tenet_b")))
    assert ideology.transition(ideology.SELECT,select,a,b)
    assert not ideology.transition(ideology.SELECT,{**select,"tier":2},a,b)
    reroll={"ideology_id":HIGH,"tier":1,"index":0,"amendment":False}
    a=ideology.measure(ideology.REROLL,reroll,0,WorldStateIndex(state(rerolls=3)))
    b=ideology.measure(ideology.REROLL,reroll,0,WorldStateIndex(state(rerolls=4)))
    assert ideology.transition(ideology.REROLL,reroll,a,b)  # same draw is allowed
    assert not ideology.transition(ideology.REROLL,reroll,a,a)
    cancel={"ideology_id":HIGH,"action_key":"test_lasting"}
    a=ideology.measure(ideology.CANCEL,cancel,0,WorldStateIndex(state()))
    b=ideology.measure(ideology.CANCEL,cancel,0,WorldStateIndex(state(queue=False)))
    assert ideology.transition(ideology.CANCEL,cancel,a,b)
    rename={"ideology_id":HIGH,"new_name":"New"}
    a=ideology.measure(ideology.RENAME,rename,0,WorldStateIndex(state()))
    b=ideology.measure(ideology.RENAME,rename,0,WorldStateIndex(state(literal="New")))
    assert ideology.transition(ideology.RENAME,rename,a,b)


def test_name_binding_uses_W6_codec_transport_and_complete_utf8_identity():
    source=saved(state())
    target={"ideology_id":HIGH,"new_name":"\u661f\u6d77"}
    binding=ideology.bindings(ideology.RENAME,target,0,source.snapshot.index)[-1]
    assert binding.storage_kind=="native_text_value" and binding.text_value==target["new_name"]
    assert ideology.parameters(ideology.RENAME)[-1].encode(target["new_name"])=="hex:"+target["new_name"].encode().hex()
    with pytest.raises(ValidationError):
        ideology.target_for(ideology.RENAME,{**target,"new_name":"\u661f"*171})


def test_tampered_or_missing_basis_never_confirms_recorded_command():
    target={"ideology_id":HIGH,"action_key":"test_lasting"}
    save={"gamestate":state(queue=False),"date":"2255.01.01","sha256":"after","name":"synthetic"}
    post={"game_date":"2255.01.01","department_effect_basis":{}}
    result=ideology.read_effect(ideology.CANCEL,target,0,save,post)
    assert result["verified"] is not True


@pytest.mark.parametrize(("action","target","before","after"),(
    (ideology.ADOPT,{"ideology_id":HIGH},state(adopted=None),state()),
    (ideology.ABANDON,{"ideology_id":HIGH},state(),state(adopted=None)),
    (ideology.SELECT,{"ideology_id":HIGH,"tenet_key":"tenet_b","tier":1,"index":0},
     state(),state(selected="tenet_b")),
    (ideology.REROLL,{"ideology_id":HIGH,"tier":1,"index":0,"amendment":False},
     state(rerolls=2),state(rerolls=3)),
    (ideology.CANCEL,{"ideology_id":HIGH,"action_key":"test_lasting"},state(),state(queue=False)),
    (ideology.RENAME,{"ideology_id":HIGH,"new_name":"New"},state(),state(literal="New")),
))
def test_actual_reader_requires_the_declared_saved_delta(action,target,before,after):
    assert receipt(action,target,before,after)["verified"] is True
    assert receipt(action,target,before,before)["verified"] is not True


def test_overlay_preserves_current_core_and_rejects_mismatched_exact_PE():
    # Parent supplies the frozen artifacts, not a reconstructed fixture catalog.
    import os
    out=Path(os.environ["OGAS_IDEOLOGY_T378_OUTPUT"])
    root=Path(__file__).resolve().parents[5]
    path=root/"services/stellaris_native_runtime/tools/sdk_recovery/ideology_actions_t378_catalog.py"
    spec=importlib.util.spec_from_file_location("ideology_overlay_test",path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    base=json.loads((out/"inputs/catalog.json").read_text(encoding="utf-8"))
    profile=json.loads((out/"recovery/profile.json").read_text(encoding="utf-8"))
    result=module.extend_catalog(base,profile)
    selected=set(profile["commands"])
    assert len(base["commands"])==len(result["commands"])==364
    assert [c for c in base["commands"] if c["token_name"] not in selected]==[
        c for c in result["commands"] if c["token_name"] not in selected]
    assert all(result[k]==v for k,v in base.items() if k not in (
        "commands","object_databases","definition_databases","functions","ideology_actions_t378"))
    wrong=deepcopy(profile);wrong["sha256"]="0"*64
    with pytest.raises(ValueError):
        module.extend_catalog(base,wrong)
