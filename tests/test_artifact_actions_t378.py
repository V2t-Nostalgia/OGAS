from types import SimpleNamespace as S
import json
import pytest
from pydantic import ValidationError
from iag.rules.parser import Node as N
from iag.stellaris.execution import artifact_actions_t378 as a
from iag.stellaris.execution.artifact_targets_t378 import TARGET_MODELS
from iag.stellaris.execution.artifact_profile_t378 import BINARY_SHA256,HUMAN_FACTORY_DEFAULT
from iag.stellaris.state.state_index import WorldStateIndex

TARGETS={a.RELIC:{"relic_key":"r_owned"},a.ARTIFACT:{"action_key":"artifact_work"},
         a.ASTRAL:{"action_key":"action_boost","system_id":7},
         a.ACCORD:{"relation_id":16,"patron_key":"our_patron","accord_key":"ACCORD_WORK"}}


def modifier(key):
    return N("add_modifier",children=(N("modifier",value=key),N("days",value="3600")))


def definitions(family):
    rows={"relics":[N("r_owned",children=(N("active_effect",children=(modifier("relic_effect"),)),))],
          "artifact_actions":[N("artifact_work",children=(N("effect",children=(modifier("artifact_effect"),)),)),
                              N("artifact_flag",children=(N("effect",children=(N("hidden_effect",children=(
                                  N("set_country_flag",value="artifact_granted"),)),)),)),
                              N("artifact_conditional",children=(N("effect",children=(N("if",children=(
                                  modifier("unproven_branch"),)),)),))],
          "astral_actions":[N("action_boost",children=(N("effect",children=(modifier("astral_effect"),)),))],
          "patrons":[N("our_patron",children=(N("active_accord",children=(N("name",value="ACCORD_WORK"),)),))]}
    return [(None,node) for node in rows.get(family,[])]


def world(*,owner=0,relic=True,modifier_key=None,days=3600,flag="",dates=("0.01.01","0.01.01"),
          patron="our_patron",extra="",relic_history=False):
    states=" ".join('{ date="'+date+'" notification=no }' for date in dates)
    return f'''country={{
0=
{{
relics={{ {"r_owned" if relic else ""} }}
timed_modifier={{ items={{ {"{ modifier="+modifier_key+" days="+str(days)+" }" if modifier_key else ""} }} }}
flags={{ {flag} }}
{"last_activated_relic=r_owned" if relic_history else ""}
{extra}
}}
}}
patron_relations={{
16=
{{
owner={owner}
patron="{patron}"
unlocked_active_accords={{ {states} }}
}}
}}
galactic_object={{
7={{planet=12}}
}}
'''


@pytest.fixture(autouse=True)
def territory(monkeypatch):
    monkeypatch.setattr(WorldStateIndex,"starbase_identities",
                        lambda self:{20:{"system_id":7,"owner_country_id":0}})


def saved(**kw):
    return S(same_version=True,snapshot=S(index=WorldStateIndex(world(**kw))),
             rules=S(index=S(effective_roots=definitions)),
             visible={"country_id":0,"snapshot_id":"before","game_date":"2220.10.01"})


def catalog(*,owner=0,index=1,rows=None):
    return S(build_id="sha256:"+BINARY_SHA256,artifact_current_values={
        "schema_version":"ogas.artifact_current_values.v1","owner":owner,
        "accords":rows if rows is not None else [{"relation_id":16,"owner":owner,
            "patron_key":"our_patron","accord_key":"ACCORD_WORK","native_index":index}],
        "truncated":False})


def proof(action,source=None,target=None):
    target=target or TARGETS[action];source=source or saved()
    bindings=a.bindings(action,target,0,source.snapshot.index,catalog=catalog())
    return a.basis(action,target,0,source,native_bindings=[b.model_dump(mode="json") for b in bindings])


def effect(action,after,*,source=None,target=None,basis=None,date="2220.10.01"):
    target=target or TARGETS[action]
    return a.read_effect(action,target,0,{"gamestate":after,"date":date,"name":"after.sav","sha256":"after"},
                         {"game_date":"2220.10.01","department_effect_basis":
                          proof(action,source,target) if basis is None else basis})


@pytest.mark.parametrize("action",TARGETS)
def test_strict_models_and_registry_wrappers(action):
    from iag.stellaris.execution.action_registry import SemanticTarget
    cls=type("T378Target",(TARGET_MODELS[action],SemanticTarget),{})
    assert cls.model_validate(TARGETS[action]).model_dump(mode="json")==TARGETS[action]
    with pytest.raises(ValidationError):cls.model_validate({**TARGETS[action],"country_id":1})
    key="relic_key" if action==a.RELIC else "action_key" if action!=a.ACCORD else "accord_key"
    for invalid in ("",True,"x\ninjected"):
        with pytest.raises(ValidationError):cls.model_validate({**TARGETS[action],key:invalid})


@pytest.mark.parametrize("action",TARGETS)
def test_saved_candidates_are_current_observations_not_engine_feasibility(action):
    source=saved()
    c=a.candidates(action,source,target=TARGETS[action])
    assert c["candidates"][0]["parameters"]==TARGETS[action]
    assert c["candidates"][0]["evidence"]["eligibility"]=="requires_current_native_validation"
    source.same_version=False
    assert a.candidates(action,source)["status"]=="rules_version_mismatch"
    assert not a.candidates(action,source)["candidates"]


@pytest.mark.parametrize("action",TARGETS)
def test_exact_fields_and_complete_value_producers(action):
    rows=a.bindings(action,TARGETS[action],0,saved().snapshot.index,catalog=catalog())
    fields={r.field:r for r in rows}
    expected={a.RELIC:{"country","relic","human"},a.ARTIFACT:{"country","artifact_action"},
              a.ASTRAL:{"country","astral_action","galactic_object"},a.ACCORD:{"relation","active_accord"}}
    assert set(fields)==expected[action]
    if action==a.RELIC:
        assert fields["human"].value==HUMAN_FACTORY_DEFAULT&0xFFFFFFFF
        assert fields["relic"].text_value=="r_owned"
    elif action==a.ACCORD:
        assert fields["active_accord"].value==1
        assert fields["relation"].reference_type==a.RELATION_TYPE
    else:
        field=fields["artifact_action" if action==a.ARTIFACT else "astral_action"]
        assert field.storage_kind=="definition_pointer" and field.value==0
        assert field.reference_type==""
        assert field.text_value==TARGETS[action]["action_key"]


@pytest.mark.parametrize("action,marker",[(a.RELIC,"relic_effect"),(a.ARTIFACT,"artifact_effect"),(a.ASTRAL,"astral_effect")])
def test_real_declared_modifier_change_is_saved_effect(action,marker):
    assert effect(action,world(modifier_key=marker,extra='unrelated_field=999'))["verified"] is True
    assert effect(action,world(modifier_key=marker),source=saved(modifier_key=marker,days=1000))["verified"] is True
    assert effect(action,world(modifier_key="unrelated",extra='resources={energy=9}'))["verified"] is None


def test_no_receipt_from_relic_command_history_or_unchanged_effect():
    assert effect(a.RELIC,world(relic_history=True))["verified"] is None
    source=saved(modifier_key="relic_effect")
    assert effect(a.RELIC,world(modifier_key="relic_effect"),source=source)["verified"] is None


def test_unconditional_current_definition_effects_only():
    assert not a.candidates(a.ARTIFACT,saved(),definition_key="artifact_conditional")["candidates"]
    assert a.declaration(saved(),a.ARTIFACT,{"action_key":"artifact_conditional"}) is None
    target={"action_key":"artifact_flag"}
    assert effect(a.ARTIFACT,world(flag="artifact_granted=100"),target=target)["verified"] is True
    assert effect(a.ARTIFACT,world(flag="other_flag=100"),target=target)["verified"] is None


def test_accord_uses_native_key_mapping_not_definition_order_and_saves_selected_date():
    basis=proof(a.ACCORD)
    assert basis["declared"]["native_index"]==1
    assert effect(a.ACCORD,world(dates=("0.01.01","2220.10.01")),basis=basis)["verified"] is True
    assert effect(a.ACCORD,world(dates=("0.01.01","2230.10.01")),basis=basis)["verified"] is None
    assert effect(a.ACCORD,world(dates=("2230.10.01","0.01.01")),basis=basis)["verified"] is None
    assert effect(a.ACCORD,world(dates=("0.01.01","2230.10.01")),source=saved(
        dates=("0.01.01","2231.10.01")))["verified"] is None


def test_accord_missing_binding_or_missing_saved_record_never_confirms():
    basis=a.basis(a.ACCORD,TARGETS[a.ACCORD],0,saved())
    assert effect(a.ACCORD,world(dates=("0.01.01","2230.10.01")),basis=basis)["verified"] is None
    assert effect(a.ACCORD,world(dates=()))["verified"] is None
    assert effect(a.ACCORD,world(patron="other",dates=("0.01.01","2230.10.01")))["verified"] is None


def test_foreign_relation_and_changed_patron_rejected():
    for source in (saved(owner=1),saved(patron="other")):
        assert not a.candidates(a.ACCORD,source,target=TARGETS[a.ACCORD])["candidates"]
        with pytest.raises(ValueError):a.bindings(a.ACCORD,TARGETS[a.ACCORD],0,source.snapshot.index,catalog=catalog())


def test_accord_catalog_requires_current_exact_build_and_exact_definition_key():
    c=catalog();c.build_id="wrong"
    for current in (None,c,catalog(owner=1),catalog(rows=[])):
        with pytest.raises(ValueError):a.bindings(a.ACCORD,TARGETS[a.ACCORD],0,saved().snapshot.index,catalog=current)
    rows=catalog().artifact_current_values["accords"]
    with pytest.raises(ValueError):a.bindings(a.ACCORD,TARGETS[a.ACCORD],0,saved().snapshot.index,
                                            catalog=catalog(rows=rows*2))
    changed=[{**rows[0],"accord_key":"OTHER"}]
    with pytest.raises(ValueError):a.bindings(a.ACCORD,TARGETS[a.ACCORD],0,saved().snapshot.index,
                                            catalog=catalog(rows=changed))


def test_unowned_relic_and_system_excluded():
    assert not a.candidates(a.RELIC,saved(relic=False))["candidates"]
    with pytest.raises(ValueError):a.bindings(a.RELIC,TARGETS[a.RELIC],0,saved(relic=False).snapshot.index)
    with pytest.raises(ValueError):a.bindings(a.ASTRAL,{**TARGETS[a.ASTRAL],"system_id":8},0,saved().snapshot.index)


@pytest.mark.parametrize("action",TARGETS)
def test_saved_query_filters_and_budget(action):
    assert not a.candidates(action,saved(),definition_key="absent")["candidates"]
    with pytest.raises(ValueError):a.candidates(action,saved(),where={"actor_id":1})
    for invalid in (0,True,65):
        with pytest.raises(ValueError):a.candidates(action,saved(),limit=invalid)
    with pytest.raises(ValueError):a.candidates(action,saved(),lots=2)
    with pytest.raises(ValueError):a.candidates(action,saved(),resource_key="unity")


@pytest.mark.parametrize("action",TARGETS)
def test_receipt_identity_date_and_json_durability(action):
    marker={a.RELIC:"relic_effect",a.ARTIFACT:"artifact_effect",a.ASTRAL:"astral_effect"}.get(action)
    after=world(modifier_key=marker,dates=("0.01.01","2220.10.01"))
    basis=json.loads(json.dumps(proof(action)))
    assert effect(action,after,basis=basis)["verified"] is True
    assert effect(action,after,basis={**basis,"owner":1})["verified"] is None
    assert effect(action,after,basis={**basis,"target":{}})["verified"] is None
    assert effect(action,after,basis=basis,date="2220.09.01")["verified"] is None


def test_composed_catalog_and_exact_relation_actor():
    from iag.stellaris.execution.native_runtime import NativeRecoveredCommandCatalog
    from iag.stellaris.execution.native_capabilities import generated_capability
    from iag.stellaris.execution.tests.test_native_capabilities import context
    directory = NativeRecoveredCommandCatalog.model_validate_json(json.dumps({
        "schema_version": "iag.recovered_command_catalog.v1",
        "build_id": "sha256:" + BINARY_SHA256, "process_id": 1, "instance_id": 2,
        "commands": ["activate_accord_command"],
        "artifact_current_values": catalog().artifact_current_values,
    }))
    assert a.RELATION_TYPE == "CPatronRelation"
    rows = a.bindings(a.ACCORD, TARGETS[a.ACCORD], 0, saved().snapshot.index, directory)
    ctx = context().model_copy(update={"build_id": directory.build_id})
    result = generated_capability(ctx, "activate_accord_command", "activate_accord_command",
                                  rows, "object_country.relation", actor_country_id=0)
    assert result.actor_country_id == 0 and result.bindings[1].value == 1
    with pytest.raises(ValueError, match="Derived actor"):
        generated_capability(context(), "activate_accord_command", "activate_accord_command",
                             rows, "object_country.relation", actor_country_id=0)


def test_composed_accord_save_basis_uses_actual_native_index():
    from iag.stellaris.execution.native_play import NativePlayService
    source = saved()
    service = S(client=S(inspect_campaign_identity=lambda: {"date": "2220.10.01"}),
                department_snapshot_source=lambda owner: source if owner == 0 else None)
    candidate = S(tool=S(action_type=a.ACCORD), actor_country_id=0,
                  target=TARGETS[a.ACCORD], validation={},
                  bindings=a.bindings(a.ACCORD, TARGETS[a.ACCORD], 0, source.snapshot.index, catalog()))
    posted = NativePlayService.windows_save_basis(service, candidate)
    basis = posted["department_effect_basis"]
    assert basis["declared"]["native_index"] == 1
    assert effect(a.ACCORD, world(dates=("0.01.01", "2220.10.01")), basis=basis)["verified"] is True
