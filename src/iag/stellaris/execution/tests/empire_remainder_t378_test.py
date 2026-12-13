"""Prepared for parent serial execution. W8 did not execute this file."""
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.rules.parser import Node
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import empire_remainder_t378 as e
from iag.stellaris.execution.empire_remainder_t378_targets import ChangeCivicsTargetT378, civic_wire
from iag.stellaris.execution.empire_remainder_t378_integration import BUILD, FACTION_ACTOR, faction_actor_contract

# Synthetic fixture IDs are test memory only. Real acceptance groups come only
# from the retained-save materializer and are separately hashed in the output.
HIGH=0xF1000007
SHIP=0xE1000003
COLONY=0xC0000001
PLANET=33


def state(*, auto=False, election=True, support=0, ruler=4, hired=False,
          assigned=False, faction_owner=0, promote=False, civics=("civic_a",)):
    vote=(f'democratic_election={{candidates={{4 {HIGH}}} end="2255.02.01" '
          f'supported_leaders={{{HIGH}}} num_supported_times={{{support}}} chosen=4294967295}}') if election else ""
    location=f'location={{type=planet assignment=none id={COLONY} position=0}}' if assigned else ""
    return f'''
country={{
 0=
 {{
 {"autopick_leader_traits=yes" if auto else ""}
 ruler={ruler} {vote} owned_leaders={{4 {str(HIGH) if hired else ""}}}
 government={{authority="auth_a" civics={{ {" ".join('"'+k+'"' for k in civics)} }} }}
 fleets_manager={{owned_fleets={{fleet=5}}}}
 }}
 8={{}}
}}
leaders={{
 4={{country=0 class=official recruitment_date="2200.01.01"}}
 {HIGH}={{country=0 class=official recruitment_date="{"2255.01.01" if hired else "0.01.01"}" {location}}}
}}
pop_factions={{9={{country={faction_owner} type="test_faction" flags={{ {"promoted_faction=123" if promote else ""} }} }} }}
fleet={{5={{ships={{{SHIP}}} ship_class=shipclass_science_ship}}}}
ships={{{SHIP}={{fleet=5}}}}
colony={{{COLONY}={{carrier={{type=planet reference={PLANET}}} {"governor="+str(HIGH) if assigned else ""} }} }}
planets={{planet={{{PLANET}={{owner=0 colony={COLONY}}}}}}}
council_positions={{council_positions={{7={{country=0 type="councilor_state"}}}}}}
'''


def saved(text):
    effect=Node("effect",children=(Node("set_pop_faction_flag",value="promoted_faction"),))
    faction=Node("test_faction",children=(Node("actions",children=(Node("promote",children=(effect,)),)),))
    authority=Node("auth_a",children=())
    civics=[Node(key,children=()) for key in ("civic_a","civic_b")]
    rows={"pop_faction_types":[(SimpleNamespace(relative_path="common/pop_faction_types/test.txt"),faction)],
          "governments":[(SimpleNamespace(relative_path="common/governments/authorities/test.txt"),authority),
                        *((SimpleNamespace(relative_path="common/governments/civics/test.txt"),n) for n in civics)]}
    rules=SimpleNamespace(index=SimpleNamespace(effective_roots=lambda family: tuple(rows.get(family,())),
        inline_nodes=lambda script: None, variable_declarations=lambda f,k: ()))
    return SimpleNamespace(same_version=True,rules=rules,snapshot=SimpleNamespace(index=WorldStateIndex(text)),
        visible={"country_id":0,"snapshot_id":"synthetic-only","game_date":"2255.01.01"})


def test_complete_immutable_strict_targets_and_canonical_string_array():
    value=ChangeCivicsTargetT378(authority_key="auth_a",civic_keys=["civic_a","civic_b"])
    assert value.civic_keys==("civic_a","civic_b")
    assert civic_wire(value.civic_keys)=="civ1|civic_a,civic_b"
    assert civic_wire([])=="civ1|"
    for wrong in (["civic_a","civic_a"],["civic_a",1],["civic,a"],"civic_a"):
        with pytest.raises(ValueError):
            ChangeCivicsTargetT378(authority_key="auth_a",civic_keys=wrong)
    with pytest.raises(ValidationError):
        value.authority_key="auth_b"
    for wrong in (True,"9",-1,0xFFFFFFFF):
        with pytest.raises(ValidationError):
            e.target_for(e.FACTION,{"faction_id":wrong,"action_key":"promote"})
    with pytest.raises(ValidationError):
        e.target_for(e.HIRE,{"leader_id":HIGH,"destination_type":"entity","destination_id":COLONY})
    with pytest.raises(ValidationError):
        e.target_for(e.CIVICS,{"authority_key":"auth_a","civic_keys":[],"serialized_bytes":"untrusted"})


def test_full_windows_department_boot_and_default_off_rows():
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS, WINDOWS_462
    from iag.stellaris.execution.windows_department import tools
    provider=SimpleNamespace(context={"platform":"windows-x64","mode":"session"},
        store=SimpleNamespace(context=SimpleNamespace(build_id=WINDOWS_462),contracts=lambda:()))
    descriptions=tools(provider)
    assert set(e.MODELS)<={t.action_type for t in descriptions}
    for action in e.MODELS:
        row=PRODUCT_ACTIONS[action]
        assert not row.default_enabled and not row.managed_migrated and not row.presets
        assert next(t for t in descriptions if t.action_type==action).verification_state=="build_validation_pending"
        assert builtin_action_registry().get(action).target_model.model_config["strict"]
    civic=e.parameters(e.CIVICS)[1]
    assert civic.parameter_type=="string_array"
    assert civic.encode(["civic_a","civic_b"])=="civ1|civic_a,civic_b"
    assert civic.model_dump(mode="json",by_alias=True).get("object_schema") is None


def test_broker_typed_array_consumer_and_unchanged_scalar_fingerprints():
    from iag.stellaris.execution.broker import _runtime_target_model, ExecutionToolParameter
    from iag.stellaris.execution.native_runtime import NativeRuntimeParameter, NativeRuntimeTool
    scalar=NativeRuntimeParameter(name="country_id",type="uint32",required=True,description="Country",
                                  minimum=0,maximum=0xFFFFFFFE)
    assert scalar.encode(0)=="0"
    assert "object_schema" not in scalar.model_dump(mode="json",by_alias=True)
    parameter=e.parameters(e.CIVICS)[1]
    ExecutionToolParameter.model_validate(parameter.model_dump(mode="json"))
    tool=NativeRuntimeTool(action_type=e.CIVICS,action_version=1,description="Complete reform",
        risk_class="state_change",verification_state="build_validation_pending",parameters=e.parameters(e.CIVICS))
    model=_runtime_target_model(tool)
    assert model.model_validate({"authority_key":"auth_a","civic_keys":["civic_a"]}).civic_keys==["civic_a"]
    with pytest.raises(ValidationError):
        model.model_validate({"authority_key":"auth_a","civic_keys":[1]})


def test_saved_election_kind_support_and_actual_ruler_are_separate():
    before=WorldStateIndex(state())
    target={"leader_id":HIGH}
    a=e.measure(e.SUPPORT,target,0,before)
    b=e.measure(e.SUPPORT,target,0,WorldStateIndex(state(support=1)))
    assert e.transition(e.SUPPORT,target,a,b)
    assert not e.transition(e.ELECT,target,a,b)  # support isn't election
    ruler=e.measure(e.ELECT,target,0,WorldStateIndex(state(ruler=HIGH,election=False)))
    assert e.transition(e.ELECT,target,a,ruler)
    empty=e.measure(e.EMERGENCY,{"country_id":0},0,WorldStateIndex(state(election=False)))
    assert e.transition(e.EMERGENCY,{"country_id":0},empty,a)
    assert not e.transition(e.EMERGENCY,{"country_id":0},a,b)
    assert e.candidates(e.ELECT,saved(state(election=False)))["candidates"]==[]
    assert e.bindings(e.ELECT,target,0,before)[1].value==HIGH
    for low in (HIGH & 0xFFFFFF,0xFFFFFFFF):
        with pytest.raises(ValueError):
            e.bindings(e.ELECT,{"leader_id":low},0,before)


def test_scoped_faction_key_binding_current_owner_adapter_and_effect():
    target={"faction_id":9,"action_key":"promote"}
    source=saved(state())
    rows=e.candidates(e.FACTION,source)["candidates"]
    assert rows[0]["parameters"]==target
    bound=e.bindings(e.FACTION,target,0,source.snapshot.index)
    assert bound[1].text_value=="promote" and bound[1].storage_kind=="native_text_value"
    assert faction_actor_contract(BUILD,e.COMMANDS[e.FACTION],"CExecuteFactionActionCommand",FACTION_ACTOR,bound)
    assert not faction_actor_contract(BUILD,"other","CExecuteFactionActionCommand",FACTION_ACTOR,bound)
    assert e.candidates(e.FACTION,saved(state(faction_owner=8)))["candidates"]==[]
    assert not e._declaration(Node("event_only",children=(Node("effect",children=(Node("pop_faction_event",children=()),)),)))
    proof=e.basis(e.FACTION,target,0,source)
    after=e.measure(e.FACTION,target,0,WorldStateIndex(state(promote=True)),proof["declared"])
    assert e.transition(e.FACTION,target,proof["before"],after)
    assert e.measure(e.FACTION,target,0,WorldStateIndex(state(promote=True,faction_owner=8)),proof["declared"]) is None


def test_complete_reform_and_typed_hire_join_without_numeric_alias():
    source=saved(state(election=False))
    civic={"authority_key":"auth_a","civic_keys":["civic_b"]}
    assert e.candidates(e.CIVICS,source,target=civic)["candidates"]
    assert e.candidates(e.CIVICS,source,where=civic)["candidates"]
    assert e.candidates(e.CIVICS,source)["candidates"]==[]  # no invented policy choice
    bindings=e.bindings(e.CIVICS,civic,0,source.snapshot.index)
    assert bindings[1].text_value=="auth_a" and bindings[2].text_value=="civ1|civic_b"
    assert bindings[2].text_value!=e.bindings(e.CIVICS,{**civic,"civic_keys":["civic_b","civic_a"]},0,source.snapshot.index)[2].text_value
    hire={"leader_id":HIGH,"destination_type":"colony","destination_id":COLONY,"reset_cooldown":True}
    proof=e.basis(e.HIRE,hire,0,source)
    assert proof["before"]["destination"]["planet_id"]==PLANET
    assert e.bindings(e.HIRE,hire,0,source.snapshot.index)[2].text_value==f"loc1|colony|{COLONY}|none|0"
    with pytest.raises(ValueError):
        e.bindings(e.HIRE,{**hire,"destination_id":PLANET},0,source.snapshot.index)
    after=e.measure(e.HIRE,hire,0,WorldStateIndex(state(hired=True,assigned=True)))
    assert e.transition(e.HIRE,hire,proof["before"],after)
    hired=e.measure(e.HIRE,hire,0,WorldStateIndex(state(hired=True)))
    assert not e.transition(e.HIRE,hire,proof["before"],hired)  # hiring alone isn't assignment


@pytest.mark.parametrize(("action","target","before","after"),(
    (e.AUTO,{"country_id":0},state(auto=False),state(auto=True)),
    (e.EMERGENCY,{"country_id":0},state(election=False),state(election=True)),
    (e.ELECT,{"leader_id":HIGH},state(),state(ruler=HIGH,election=False)),
    (e.SUPPORT,{"leader_id":HIGH},state(support=2),state(support=3)),
    (e.FACTION,{"faction_id":9,"action_key":"promote"},state(),state(promote=True)),
    (e.CIVICS,{"authority_key":"auth_a","civic_keys":["civic_b"]},state(),state(civics=("civic_b",))),
    (e.HIRE,{"leader_id":HIGH,"destination_type":"colony","destination_id":COLONY,"reset_cooldown":True},
     state(),state(hired=True,assigned=True)),
))
def test_actual_reader_requires_only_declared_effect_and_exact_basis(action,target,before,after):
    proof=e.basis(action,target,0,saved(before))
    post={"game_date":"2255.01.01","department_effect_basis":proof}
    receipt=lambda text:e.read_effect(action,target,0,
        {"gamestate":text,"name":"synthetic","date":"2255.01.01","sha256":"after"},post)
    assert receipt(after)["verified"] is True
    assert receipt(before)["verified"] is not True
    post["department_effect_basis"]={**proof,"owner":8}
    assert receipt(after)["verified"] is not True


def test_additive_overlay_preserves_frozen_core():
    out=Path(os.environ["OGAS_EMPIRE_REMAINDER_T378_OUTPUT"])
    path=Path(__file__).resolve().parents[5]/"services/stellaris_native_runtime/tools/sdk_recovery/empire_remainder_t378_catalog.py"
    spec=importlib.util.spec_from_file_location("empire_overlay_test",path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    base=json.loads((out/"inputs/catalog.json").read_text(encoding="utf-8"))
    profile=json.loads((out/"recovery/profile.json").read_text(encoding="utf-8"))
    result=module.extend_catalog(base,profile)
    selected=set(profile["commands"])
    assert len(result["commands"])==len(base["commands"])==364
    assert [c for c in result["commands"] if c["token_name"] not in selected]==[
        c for c in base["commands"] if c["token_name"] not in selected]
    assert all(result[k]==v for k,v in base.items() if k not in (
        "commands","object_databases","definition_databases","functions","empire_remainder_t378"))
    wrong=deepcopy(profile);wrong["sha256"]="0"*64
    with pytest.raises(ValueError):
        module.extend_catalog(base,wrong)
