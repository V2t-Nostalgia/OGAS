"""Prepared for parent serial execution. Synthetic fixtures are not live IDs."""
from __future__ import annotations
from copy import deepcopy
import importlib.util
import json
import os
from pathlib import Path
from string import Template
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from iag.stellaris.execution import army_management_t378 as army
from iag.stellaris.execution.army_management_t378_integration import army_actor_contract, ARMY_ACTOR
from iag.stellaris.execution.army_management_t378_profile import BUILD
from iag.stellaris.execution.native_runtime import NativeProbeBinding
from iag.stellaris.state.state_index import WorldStateIndex

ROOT = Path(__file__).resolve().parents[1]
OUT = Path(os.environ.get("OGAS_ARMY_MANAGEMENT_OUTPUT",
                         ROOT.parent.parent/"theaters/actions/S-12/W8-army-management"))
ARMY = 0x02000014
COLONY = 0xC0000000
PLANET = 3
SHIP = 0x01000009
FLEET = 7
TARGETS = {army.EMBARK:{"army_ids":[ARMY],"retreat":False}, army.DISBAND:{"army_ids":[ARMY]},
           army.DEPLOY:{"planet_id":PLANET,"colony_id":COLONY},
           army.INCLUDE:{"planet_id":PLANET,"colony_id":COLONY}, army.RALLY:{"fleet_id":FLEET}}


def fixture(*, army_owner=0, army_slot=True, retired=False, transported=False,
            reverse_army=ARMY, reverse_ship=SHIP, fleet_owned=True, colony_ref=COLONY,
            carrier_planet=PLANET, planet_flags=64, colony_flags=8, rally=False, extra=""):
    """Tiny named fixture, never used as an actual-save target-group input."""
    army_body = (f'{ARMY}={{owner={army_owner} type="fixture_mobile_army" species=5 '
                 + (f"ship={SHIP}" if transported else f"colony={COLONY}")
                 + (" killed=yes" if retired else "") + "}") if army_slot else ""
    return Template('''date="2215.01.01"
country={0={fleets_manager={owned_fleets={$fleets}}} 8={}}
army={$army_body}
colony={$colony={carrier={type=planet reference=$carrier_planet} $cf}}
planets={planet={$planet={owner=0 colony=$colony_ref $pf}}}
ships={$ship={fleet=$fleet army=$reverse_army}}
fleet={$fleet={ships={$reverse_ship} ship_class=shipclass_transport properties={$rf}}}
$extra''').substitute(
        fleets=f"fleet={FLEET}" if fleet_owned else "", army_body=army_body, colony=COLONY,
        carrier_planet=carrier_planet, cf=f"binary_flags={colony_flags}" if colony_flags is not None else "",
        planet=PLANET,colony_ref=colony_ref,pf=f"binary_flags={planet_flags}" if planet_flags is not None else "",
        ship=SHIP,fleet=FLEET,reverse_army=reverse_army,reverse_ship=reverse_ship,
        rf="rally_troops=yes" if rally else "",extra=extra)


def saved(text):
    return SimpleNamespace(same_version=True,snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id":0,"snapshot_id":"unit","game_date":"2215.01.01"})


def receipt(action,before,after,*,change_basis=None,after_date="2215.01.01"):
    proof=army.basis(action,TARGETS[action],0,saved(before))
    if change_basis: proof.update(change_basis)
    return army.read_effect(action,TARGETS[action],0,
        {"name":"synthetic.sav","sha256":"unit","date":after_date,"gamestate":after},
        {"game_date":"2215.01.01","department_effect_basis":proof})


@pytest.mark.parametrize("action",tuple(army.MODELS))
def test_strict_targets_unknown_fields_and_bool_refs(action):
    model=army.MODELS[action]
    with pytest.raises(ValidationError): model.model_validate(TARGETS[action]|{"native_rva":0})
    key="army_ids" if action in (army.EMBARK,army.DISBAND) else next(iter(TARGETS[action]))
    bad=[True] if key=="army_ids" else True
    with pytest.raises(ValidationError): model.model_validate(TARGETS[action]|{key:bad})


@pytest.mark.parametrize("values",[[],[ARMY,ARMY],[0xFFFFFFFF],[-1],["20"],list(range(17)),{ARMY}])
def test_army_selection_complete_unique_bounded(values):
    with pytest.raises(ValidationError):
        army.MODELS[army.DISBAND].model_validate({"army_ids":values})


def test_immutable_selection_and_generation_not_masked():
    model=army.MODELS[army.DISBAND].model_validate({"army_ids":[ARMY,20]})
    assert model.army_ids==(ARMY,20)
    with pytest.raises(ValidationError): model.army_ids=(20,)
    bound=army.bindings(army.EMBARK,TARGETS[army.EMBARK],0,WorldStateIndex(fixture()))
    assert bound[0].reference_ids==(ARMY,)
    assert bound[0].storage_kind=="reference_array" and bound[0].reference_type=="CArmy"
    assert bound[1].value==0 and bound[1].storage_kind=="bool"
    narrowed=army.candidates(army.EMBARK,saved(fixture()),where={"army_ids":[ARMY]})
    assert narrowed["candidates"][0]["parameters"]["army_ids"]==[ARMY]


@pytest.mark.parametrize("action",tuple(army.MODELS))
def test_candidate_schema_parameters_match_strict_target(action):
    rows=army.candidates(action,saved(fixture()),limit=8)["candidates"]
    assert rows
    for row in rows:
        target=army.target_for(action,row["parameters"])
        assert target==row["parameters"]
        assert row["evidence"]["price_status"]=="unknown"
    parameters=army.parameters(action)
    optional=False
    for parameter in parameters:
        assert not (optional and parameter.required)
        optional |= not parameter.required
        parameter.encode(TARGETS[action][parameter.name])


def test_native_actor_admission_is_exact_and_binding_identity_preserved():
    from iag.stellaris.execution.native_capabilities import (
        NativeCapabilityContext, generated_capability, OBJECT_ROLE_TYPES, actor_transport_supports,
    )
    context=NativeCapabilityContext(build_id=BUILD,sdk_fingerprint="a"*64,process_id=10,
         process_start_ticks="100",world_identity=20,instance_id=30,country_id=0)
    old_roles=frozenset(('CFleet.controlled','CFleet.owned','CShip.controlled','CShip.owned','CFleetTemplate.owned'))
    assert OBJECT_ROLE_TYPES==old_roles
    selected=army.bindings(army.EMBARK,TARGETS[army.EMBARK],0,WorldStateIndex(fixture()))
    assert army_actor_contract(BUILD,army.COMMANDS[army.EMBARK],"CMoveArmyToOrbitCommand",ARMY_ACTOR,selected)
    cap=generated_capability(context,army.COMMANDS[army.EMBARK],"CMoveArmyToOrbitCommand",
                             selected,ARMY_ACTOR,actor_country_id=0)
    assert actor_transport_supports(cap,SimpleNamespace(actor_binding="command_parameter_or_object_country",
                                                      object_role_types=()))
    changed=tuple(b.model_copy(update={"reference_ids":(20,)}) if b.field=="army" else b for b in selected)
    other=generated_capability(context,army.COMMANDS[army.EMBARK],"CMoveArmyToOrbitCommand",
                               changed,ARMY_ACTOR,actor_country_id=0)
    assert cap.candidate_id!=other.candidate_id
    assert not army_actor_contract(BUILD,"other_command","CMoveArmyToOrbitCommand",ARMY_ACTOR,selected)
    assert not army_actor_contract("other_build",army.COMMANDS[army.EMBARK],"CMoveArmyToOrbitCommand",ARMY_ACTOR,selected)
    with pytest.raises(ValueError):
        generated_capability(context,"other_command","CMoveArmyToOrbitCommand",selected,ARMY_ACTOR,actor_country_id=0)


def test_typed_planet_colony_join_and_exact_native_fields():
    deploy=army.bindings(army.DEPLOY,TARGETS[army.DEPLOY],0,WorldStateIndex(fixture()))
    include=army.bindings(army.INCLUDE,TARGETS[army.INCLUDE],0,WorldStateIndex(fixture()))
    assert [(b.field,b.reference_type,b.value) for b in deploy]==[("country","CCountry",0),("planet","CPlanet",3)]
    assert [(b.field,b.reference_type,b.value) for b in include]==[("country","CCountry",0),("colony","CColony",COLONY)]
    rally=army.bindings(army.RALLY,TARGETS[army.RALLY],0,WorldStateIndex(fixture()))
    assert [(b.field,b.reference_type,b.value) for b in rally]==[("fleet","CFleet",FLEET)]
    for action in (army.DEPLOY,army.INCLUDE):
        for changes in ({"colony_ref":3},{"carrier_planet":COLONY}):
            with pytest.raises(ValueError):
                army.bindings(action,TARGETS[action],0,WorldStateIndex(fixture(**changes)))
    with pytest.raises(ValueError):
        army.bindings(army.RALLY,TARGETS[army.RALLY],0,WorldStateIndex(fixture(fleet_owned=False)))


@pytest.mark.parametrize("action",(army.EMBARK,army.DISBAND))
def test_python_save_probes_do_not_admit_foreign_armies(action):
    with pytest.raises(ValueError):
        army.bindings(action,TARGETS[action],0,WorldStateIndex(fixture(army_owner=8)))


def test_disband_requires_retirement_or_absence_never_capture():
    assert receipt(army.DISBAND,fixture(),fixture(army_slot=False))["verified"] is True
    assert receipt(army.DISBAND,fixture(),fixture(retired=True))["verified"] is True
    assert receipt(army.DISBAND,fixture(),fixture(army_owner=8))["verified"] is None
    assert receipt(army.DISBAND,fixture(),fixture(army_owner=8,retired=True))["verified"] is None
    assert receipt(army.DISBAND,fixture(),fixture())["verified"] is None


def test_embark_requires_current_bidirectional_transport_binding():
    assert receipt(army.EMBARK,fixture(),fixture(transported=True))["verified"] is True
    assert receipt(army.EMBARK,fixture(),fixture(transported=True,reverse_army=20))["verified"] is None
    assert receipt(army.EMBARK,fixture(),fixture(transported=True,reverse_ship=9))["verified"] is None
    assert receipt(army.EMBARK,fixture(),fixture(transported=True,fleet_owned=False))["verified"] is None
    assert receipt(army.EMBARK,fixture(),fixture(army_slot=False))["verified"] is None


@pytest.mark.parametrize("action,after",[
    (army.DEPLOY,{"planet_flags":0}),(army.INCLUDE,{"colony_flags":0}),(army.RALLY,{"rally":True})])
def test_exact_selected_setting_only(action,after):
    assert receipt(action,fixture(),fixture(**after))["verified"] is True
    assert receipt(action,fixture(),fixture(extra='market={unrelated=999}\n'))["verified"] is None
    assert receipt(action,fixture(),fixture(**after,extra='research={unrelated=999}\n'))["verified"] is True


def test_unrelated_flag_bits_do_not_affect_declared_effect():
    assert receipt(army.DEPLOY,fixture(planet_flags=75),fixture(planet_flags=11|0x1000))["verified"] is True
    assert receipt(army.INCLUDE,fixture(colony_flags=72),fixture(colony_flags=64|0x2000))["verified"] is True
    assert army.measure(army.DEPLOY,TARGETS[army.DEPLOY],0,WorldStateIndex(fixture(planet_flags=None)))["enabled"] is True
    assert army.measure(army.INCLUDE,TARGETS[army.INCLUDE],0,WorldStateIndex(fixture(colony_flags=None)))["enabled"] is True


@pytest.mark.parametrize("proof",[{"owner":8},{"target":{}},{"before_game_date":"2214.01.01"}])
def test_misbound_basis_or_earlier_save_never_confirms(proof):
    assert receipt(army.DISBAND,fixture(),fixture(army_slot=False),change_basis=proof)["verified"] is None
    assert receipt(army.DISBAND,fixture(),fixture(army_slot=False),after_date="2214.01.01")["verified"] is None


def test_full_tools_bootstrap_default_off_and_old_interfaces_present():
    from iag.stellaris.execution import windows_department
    from iag.stellaris.execution.action_registry import builtin_action_registry
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    provider=SimpleNamespace(context={"platform":"windows-x64"},store=SimpleNamespace(
        context=SimpleNamespace(build_id=BUILD),contracts=lambda:[]))
    tools=windows_department.tools(provider)  # whole table, including adopted full-design object DTO
    by_action={tool.action_type:tool for tool in tools}
    assert len(by_action)==len(tools) and set(army.MODELS)<=by_action.keys()
    for action in army.MODELS:
        entry=PRODUCT_ACTIONS[action]
        assert not entry.default_enabled and not entry.managed_migrated and entry.presets==()
        assert entry.desktop_qualification_for(BUILD)=="qualification_pending"
        assert entry.desktop_quote_totals_pending and entry.desktop_evidence_builds==()
        assert entry.semantic_family=="army_management"
        assert builtin_action_registry().get(action).validate_target(TARGETS[action]).model_dump(mode="json")==TARGETS[action]
    assert {"recruit_army","cancel_army_recruitment","create_ship_design_value","update_ship_design_value"}<=by_action.keys()
    assert any(p.name=="blueprint" and p.parameter_type=="object" for p in by_action["create_ship_design_value"].parameters)


def test_catalog_increment_preserves_current_core_and_proves_real_array_path():
    path=ROOT/"services/stellaris_native_runtime/tools/sdk_recovery/army_management_t378_catalog.py"
    spec=importlib.util.spec_from_file_location("own_army_overlay",path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    old=json.loads((OUT/"inputs/catalog.json").read_text(encoding="utf-8"))
    profile=json.loads((OUT/"recovery/profile.json").read_text(encoding="utf-8"))
    new=module.extend_catalog(old,profile)
    assert old==json.loads((OUT/"inputs/catalog.json").read_text(encoding="utf-8"))
    assert module.extend_catalog(new,profile)==new
    assert [c for c in old["commands"] if c["token_name"] not in module.NAMES]==[
        c for c in new["commands"] if c["token_name"] not in module.NAMES]
    for key in old.keys()-{"commands","functions"}: assert old[key]==new[key]
    assert all(new["functions"][key]==value for key,value in old["functions"].items())
    from iag.stellaris.execution.native_sdk import field_layout,population_layout_complete
    for command in new["commands"]:
        if command["token_name"] not in module.NAMES: continue
        assert population_layout_complete(command,"windows-x64")
        if "army" not in [f["name"] for f in command["fields"]]: continue
        field=next(f for f in command["fields"] if f["name"]=="army")
        assert field_layout(field,"windows-x64")==("reference_array",profile["commands"][command["token_name"]]["fields"][0]["offset"],24,True)
        assert field["native_type"]=="CPdxArray" and field["assignment_rva"]==profile["array"]["allocator"]
    assert profile["array"]["indexed_callable"] is None
    assert profile["array"]["element_constructor"]=="inline_in_reader"
    bad=deepcopy(profile);bad["sha256"]="other"
    with pytest.raises(ValueError):module.extend_catalog(old,bad)


def test_patch_keeps_original_session_authorization_permit_mp_and_broker():
    patch=(OUT/"PATCH.diff").read_text(encoding="utf-8")
    changed=[line.removeprefix("--- a/") for line in patch.splitlines() if line.startswith("--- a/")]
    for unchanged in ("research_session.cpp","broker.py","native_session.py","multiplayer_guard.h",
                      "army_actions_t378.py","army_costs_t378.h","FRONTEND_BACKEND_HANDOFF.md"):
        assert unchanged not in [Path(path).name for path in changed]
    producer=(OUT/"patched/services/stellaris_native_runtime/command_producers.cpp").read_text(encoding="utf-8")
    assert "army_management_t378::ArmyActorMatches" in producer
    session=(OUT/"baseline/services/stellaris_native_runtime/research_session.cpp").read_text(encoding="utf-8")
    for text in ("NativeRoleActorMatches(game,ActiveRecoveredSdk(),meta,candidate,actor_field,country)",
                 "found->second != payload","permits_.erase(found);","PostCommandForActor(game, value, country)"):
        assert text in session
    assert "CArmy.owned" not in (OUT/"patched/src/iag/stellaris/execution/native_capabilities.py").read_text(encoding="utf-8")


def test_emitted_array_vtable_matches_named_recovery_fact():
    import re
    profile=json.loads((OUT/"recovery/profile.json").read_text(encoding="utf-8"))
    header=(ROOT/"services/stellaris_native_runtime/include/iag_native_runtime/army_management_t378_profile_generated.h").read_text(encoding="utf-8")
    emitted=int(re.search(r"kArrayVtable\s*=\s*(0x[0-9a-f]+)",header)[1],16)
    assert emitted==profile["array"]["vtable"]


def test_action_classes_match_current_core_catalog_not_token_name_expansion():
    from iag.stellaris.execution.product_actions import PRODUCT_ACTIONS
    catalog=json.loads((OUT/"inputs/catalog.json").read_text(encoding="utf-8"))
    names={row["token_name"]:row["class"] for row in catalog["commands"]}
    for action,command in army.COMMANDS.items():
        assert PRODUCT_ACTIONS[action].native_class==names[command]
