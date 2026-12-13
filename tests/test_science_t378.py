from types import SimpleNamespace as S

import pytest
from pydantic import ValidationError

from iag.rules.parser import Node
from iag.stellaris.execution import science_actions_t378 as s
from iag.stellaris.execution.science_profile_t378 import TECH_AREAS
from iag.stellaris.execution.science_targets_t378 import TARGET_MODELS
from iag.stellaris.state.state_index import WorldStateIndex

TARGETS = {
    s.AUTO: {"area": "physics", "enabled": True},
    s.CANCEL: {"special_project_id": 2, "expected_project_key": "TEST_PROJECT"},
    s.LEAVE: {"archaeological_site_id": 3},
    s.BUY: {"enabled": True},
    s.CULL: {"enabled": True, "ship_category_key": "test_category"},
}


def world(*, flags="no", buy="no", cull="", project=True, queue=True,
          fleet=9, fleet_owner=0, site=True, archive=True, tech=True):
    project_row = '''special_project={
id=2
special_project="TEST_PROJECT"
scope={
type=planet
id=12
}
}''' if project else ""
    queue_row = "physics_queue={{\nspecial_project=2\n}}" if queue else "physics_queue={}"
    tech_row = f'''tech_status={{
auto_researching_physics={flags}
auto_researching_society=no
auto_researching_engineering=no
{queue_row}
}}''' if tech else ""
    module_row = f'''modules={{standard_grand_archive_module={{
specimen_management_settings={{auto_buy={buy}}}
auto_culling_settings={{{cull}}}
}}}}''' if archive else ""
    site_row = f"archaeological_sites={{sites={{3={{excavator_fleet={fleet} last_excavator_country=77}}}}}}" if site else ""
    return f'''country={{
0=
{{
fleets_manager={{owned_fleets={{fleet=9}}}}
{project_row}
{tech_row}
{module_row}
}}
1={{}}
}}
fleet={{
9=
{{
owner={fleet_owner}
controller={fleet_owner}
}}
}}
{site_row}
'''


def saved(**kwargs):
    return S(same_version=True, snapshot=S(index=WorldStateIndex(world(**kwargs))),
             visible={"country_id": 0, "snapshot_id": "before", "game_date": "2400.01.01"},
             rules=S(index=S(effective_roots=lambda family: [("local", Node("test_category"))]
                             if family=="ship_categories" else [])))


def effect(action, after, *, before=None, target=None, proof=None, date="2400.01.01"):
    target = target or TARGETS[action]
    posted = {"game_date": "2400.01.01", "department_effect_basis":
              s.basis(action,target,0,before or saved()) if proof is None else proof}
    return s.read_effect(action,target,0,{"gamestate":after,"name":"after.sav",
                         "sha256":"after","date":date},posted)


@pytest.mark.parametrize("action", TARGETS)
def test_strict_models_and_parent_registry_wrappers(action):
    from iag.stellaris.execution.action_registry import SemanticTarget
    cls=type("ScienceRegistryTarget",(TARGET_MODELS[action],SemanticTarget),{})
    assert cls.model_validate(TARGETS[action]).model_dump()==TARGETS[action]
    with pytest.raises(ValidationError):
        cls.model_validate({**TARGETS[action],"country":1})
    field = "enabled" if action in s.SETTING_ACTIONS else (
        "special_project_id" if action==s.CANCEL else "archaeological_site_id")
    with pytest.raises(ValidationError):
        cls.model_validate({**TARGETS[action],field:"yes"})
    if action not in s.SETTING_ACTIONS:
        for invalid in (True,-1,0xFFFFFFFF):
            with pytest.raises(ValidationError):
                cls.model_validate({**TARGETS[action],field:invalid})


@pytest.mark.parametrize("action", TARGETS)
def test_current_candidates_and_build_mismatch(action):
    source=saved()
    result=s.candidates(action,source,target=TARGETS[action])
    assert result["candidates"][0]["parameters"]==TARGETS[action]
    assert result["candidates"][0]["evidence"]["eligibility"]=="requires_current_native_validation"
    source.same_version=False
    assert not s.candidates(action,source,target=TARGETS[action])["candidates"]


def test_auto_area_mapping_and_exact_field_kinds():
    assert TECH_AREAS=={"physics":0,"society":1,"engineering":2}
    for area, selector in TECH_AREAS.items():
        rows={v.field:v for v in s.bindings(s.AUTO,{"area":area,"enabled":True},0,saved().snapshot.index)}
        assert rows["country"].reference_type=="CCountry"
        assert rows["tech_area"].storage_kind=="u8" and rows["tech_area"].value==selector
        assert rows["set_enabled"].storage_kind=="bool" and rows["set_enabled"].value==1
    rows={v.field:v for v in s.bindings(s.CULL,TARGETS[s.CULL],0,saved().snapshot.index)}
    assert rows["ship_category"].reference_type==""  # definition class belongs to Native metadata, not a TPdxRef
    assert rows["ship_category"].storage_kind=="definition_pointer"
    assert rows["ship_category"].value==0 and rows["ship_category"].text_value=="test_category"
    rows={v.field:v for v in s.bindings(s.CANCEL,TARGETS[s.CANCEL],0,saved().snapshot.index)}
    assert rows["special_project"].storage_kind=="u32" and rows["special_project"].reference_type==""
    rows=s.bindings(s.LEAVE,TARGETS[s.LEAVE],0,saved().snapshot.index)
    assert len(rows)==1 and rows[0].reference_type=="CArchaeologicalSite" and rows[0].value==3


def test_filters_current_flags_and_definition_enumeration():
    assert len(s.candidates(s.AUTO,saved())["candidates"])==3
    assert len(s.candidates(s.BUY,saved())["candidates"])==1
    assert s.candidates(s.CULL,saved())["candidates"][0]["parameters"]==TARGETS[s.CULL]
    assert not s.candidates(s.CULL,saved(),definition_key="other")["candidates"]
    assert not s.candidates(s.AUTO,saved(),where={"enabled":False})["candidates"]
    with pytest.raises(ValueError):
        s.candidates(s.AUTO,saved(),where={"actor":0})
    with pytest.raises(ValueError,match="engine evaluation"):
        s.candidates(s.BUY,saved(),resource_key="energy")
    for invalid in (0,65,True):
        with pytest.raises(ValueError):
            s.candidates(s.AUTO,saved(),limit=invalid)


@pytest.mark.parametrize("action,kwargs", [
    (s.AUTO,{"flags":"yes"}),(s.AUTO,{"tech":False}),
    (s.BUY,{"archive":False}),(s.CULL,{"archive":False}),
    (s.CANCEL,{"project":False}),(s.CANCEL,{"queue":False}),
    (s.LEAVE,{"fleet_owner":1}),(s.LEAVE,{"fleet":0xFFFFFFFF}),(s.LEAVE,{"site":False}),
])
def test_unavailable_targets_not_bound(action,kwargs):
    source=saved(**kwargs)
    assert not s.candidates(action,source,target=TARGETS[action])["candidates"]
    with pytest.raises(ValueError):
        s.bindings(action,TARGETS[action],0,source.snapshot.index)


@pytest.mark.parametrize("action,kwargs", [
    (s.AUTO,{"flags":"yes"}),(s.BUY,{"buy":"yes"}),
    (s.CULL,{"cull":'active_auto_culling_ship_categories={ "test_category" "another" }'}),
    (s.CANCEL,{"queue":False}),(s.LEAVE,{"fleet":0xFFFFFFFF}),
])
def test_declared_effects_only_and_unknown_receipts(action,kwargs):
    after=world(**kwargs)
    assert effect(action,after)["verified"] is True
    assert effect(action,after+"\nunrelated={energy=777 research=4}")["verified"] is True
    assert effect(action,world())["verified"] is None
    assert effect(action,after,proof={})["verified"] is None
    assert effect(action,after,date="2399.12.30")["verified"] is None


def test_cancel_removes_only_the_requested_actor_scoped_queue_entry():
    assert effect(s.CANCEL,world(project=False,queue=False))["verified"] is True
    assert effect(s.CANCEL,world(queue=False).replace("TEST_PROJECT","REPLACED"))["verified"] is None
    assert effect(s.CANCEL,world(tech=False))["verified"] is None
    source=saved()
    with pytest.raises(ValueError):
        s.bindings(s.CANCEL,{**TARGETS[s.CANCEL],"expected_project_key":"WRONG"},0,source.snapshot.index)
    assert not s.candidates(s.CANCEL,source,definition_key="WRONG")["candidates"]
    with pytest.raises(ValueError):
        s.bindings(s.CANCEL,TARGETS[s.CANCEL],1,source.snapshot.index)


def test_cleared_site_must_be_present_with_explicit_invalid_ref():
    assert effect(s.LEAVE,world(site=False))["verified"] is None
    assert effect(s.LEAVE,world().replace("excavator_fleet=9","missing_fleet=9"))["verified"] is None
    assert effect(s.LEAVE,world(fleet=10))["verified"] is None


def test_setting_disable_receipts_and_missing_flags_are_not_false():
    for action, source, after in (
        (s.AUTO,saved(flags="yes"),world()),
        (s.BUY,saved(buy="yes"),world()),
        (s.CULL,saved(cull='active_auto_culling_ship_categories={"test_category"}'),world()),
    ):
        target={**TARGETS[action],"enabled":False}
        assert effect(action,after,before=source,target=target)["verified"] is True
    assert effect(s.AUTO,world(tech=False))["verified"] is None
    assert effect(s.BUY,world(archive=False))["verified"] is None
