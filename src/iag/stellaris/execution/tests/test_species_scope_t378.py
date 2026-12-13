"""Exact species/colony modification scope and declared project save tests."""
from pathlib import Path
from types import SimpleNamespace
import pytest
from iag.stellaris.execution import species_scope_t378 as actions
from iag.stellaris.state.state_index import WorldStateIndex

COLONY, TEMPLATE, NEW = 0xC0000000, 0x01000041, 0x01000042
BASE = {"source_colony_id":COLONY,"species_id":51}
CONFIG = 'name_list=HUMAN1 name={key="Human"} plural={key="Humans"} adjective={key="Human"} class=HUM portrait=human traits={trait=trait_organic} gender=not_set'


def world(*, project=None, convert=TEMPLATE, scope_planet=COLONY, scope_species=51, catalog=str(TEMPLATE),
          owner=0, foreign=False, extra=""):
    event = "" if project is None else ("special_project={id="+str(project)+" status=in_progress convert_to="+str(convert)
                                       +" species={{species="+str(scope_species)+" planet="+str(scope_planet)+"}}}")
    text=f'''date="2215.01.01"
country={{
 0={{owned_species_refs={{51}} species_templates_ref={{{catalog}}} events={{{"" if foreign else event}}} {extra}}}
 7={{events={{{event if foreign else ""}}}}}
}}
colony={{
 {COLONY}={{carrier={{type=planet reference=3}} species_refs={{51}}}}
}}
planets={{
 3={{owner={owner} colony={COLONY}}}
}}
species_db={{
 51={{{CONFIG}}}
 {TEMPLATE}={{{CONFIG}}}
 {NEW}={{{CONFIG}}}
}}
'''
    return text.replace("{","\n{\n").replace("}","\n}\n")


def saved(text):
    return SimpleNamespace(same_version=True,snapshot=SimpleNamespace(index=WorldStateIndex(text)),
                           visible={"country_id":0,"snapshot_id":"s1","game_date":"2215.01.01"})


@pytest.mark.parametrize("action,field,ref", [
    (actions.APPLY, "template_species_id", TEMPLATE),
    (actions.INLINE, "source_species_id", 51),
])
def test_scope_fallback_actor_where_and_exact_target(action, field, ref):
    target = BASE | {field: ref}
    state = saved(world())
    page = actions.candidates(action, state, where={"species_id": 51, field: ref})
    assert [r["parameters"] for r in page["candidates"]] == [target]
    assert not page["truncated"] and not page["scan_truncated"]
    assert page["authority"] == "saved_candidate_requires_current_native_validation"
    assert actions.candidates(action, state, target=target)["candidates"][0]["parameters"] == target
    assert actions.candidates(action, saved(world(owner=7)))["candidates"] == []
    assert actions.candidates(action, state, where={"species_id": 61})["candidates"] == []
    assert actions.candidates(action, state, target=target | {"source_colony_id": COLONY+1})["candidates"] == []


@pytest.mark.parametrize("count,truncated", [(64, False), (65, True)])
def test_scope_fallback_preserves_budget_where_and_full_scope(count, truncated):
    refs = list(range(100, 100+count))
    text = world(catalog=" ".join(map(str, refs)))
    text = text.replace(f"{TEMPLATE}=", "\n".join(f"{ref}={{{CONFIG}}}" for ref in refs) + f"\n{TEMPLATE}=")
    state = saved(text)
    page = actions.candidates(actions.APPLY, state, limit=64)
    assert len(page["candidates"]) == page["scan_rows"] == 64
    assert all(r["parameters"]["source_colony_id"] == COLONY and r["parameters"]["species_id"] == 51
               for r in page["candidates"])
    assert page["truncated"] is truncated and page["scan_truncated"] is truncated
    empty = actions.candidates(actions.APPLY, state, where={"species_id": 61}, limit=64)
    assert empty["candidates"] == [] and empty["scan_rows"] == 64
    assert empty["truncated"] is truncated and empty["scan_truncated"] is truncated
    target = BASE | {"template_species_id": refs[-1]}
    exact = actions.candidates(actions.APPLY, state, target=target)
    assert exact["candidates"][0]["parameters"] == target and exact["scan_rows"] == 1
    assert not exact["truncated"]


def receipt(action,target,before,after,corrupt=None):
    proof=actions.basis(action,target,0,saved(before));proof.update(corrupt or {})
    return actions.read_effect(action,target,0,{"name":"after.sav","sha256":"fixture","date":"2215.01.01","gamestate":after},
        {"game_date":"2215.01.01","department_effect_basis":proof})


def test_scope_native_selector_uses_full_colony_ref_not_carrier_planet():
    target=BASE|{"template_species_id":TEMPLATE}
    rows=actions.bindings(actions.APPLY,target,0,saved(world()).snapshot.index)
    assert [(r.field,r.storage_kind,r.value,r.text_value) for r in rows]==[
        ("country","ref",0,""),("template","ref",TEMPLATE,""),("species","native_text_value",0,f"51.{COLONY}")]
    assert receipt(actions.APPLY,target,world(),world(project=7))["verified"] is True


@pytest.mark.parametrize("after",[world(project=7,scope_planet=3),world(project=7,scope_species=61),
                                 world(project=7,convert=51),world(project=7,foreign=True)])
def test_wrong_planet_species_template_or_actor_does_not_confirm(after):
    assert receipt(actions.APPLY,BASE|{"template_species_id":TEMPLATE},world(),after)["verified"] is None


def test_project_must_be_new_and_other_fields_are_outside_effect():
    target=BASE|{"template_species_id":TEMPLATE}
    assert receipt(actions.APPLY,target,world(project=7),world(project=7))["verified"] is None
    assert receipt(actions.APPLY,target,world(),world(project=7,extra="resources={energy=999} research={points=77}"))["verified"] is True


def test_inline_requires_new_template_config_and_new_project_conversion():
    target=BASE|{"source_species_id":51}
    rows=actions.bindings(actions.INLINE,target,0,saved(world()).snapshot.index)
    assert [r.text_value for r in rows]==["","51",f"51.{COLONY}"]
    after=world(project=7,convert=NEW,catalog=f"{TEMPLATE} {NEW}")
    assert receipt(actions.INLINE,target,world(),after)["verified"] is True
    assert receipt(actions.INLINE,target,world(),world(project=7))["verified"] is None


def test_uplift_declares_started_project_not_completed_species_transformation():
    rows=actions.bindings(actions.UPLIFT,BASE,0,saved(world()).snapshot.index)
    assert [(r.field,r.reference_type,r.value) for r in rows]==[("country","CCountry",0),("species","CSpecies",51)]
    assert receipt(actions.UPLIFT,BASE,world(),world(project=7,convert=51,scope_planet=3))["verified"] is True
    result=actions.candidates(actions.UPLIFT,saved(world()))["candidates"]
    assert result[0]["evidence"]["uplift_eligibility"]=="current_engine_IsValid"


@pytest.mark.parametrize("action,target",[
    (actions.APPLY,BASE|{"template_species_id":61}),
    (actions.INLINE,BASE|{"source_species_id":61}),
    (actions.UPLIFT,BASE|{"species_id":61}),
])
def test_exact_current_owned_scope_and_config(action,target):
    with pytest.raises(ValueError):
        actions.bindings(action,target,0,saved(world()).snapshot.index)
    with pytest.raises(ValueError):
        actions.bindings(action,BASE if action==actions.UPLIFT else (BASE|{"template_species_id":TEMPLATE}) if action==actions.APPLY else (BASE|{"source_species_id":51}),
                         0,saved(world(owner=7)).snapshot.index)


@pytest.mark.parametrize("corrupt",[{"owner":7},{"target":BASE},{"before_game_date":"2200.01.01"},{"before":None}])
def test_effect_basis_binding(corrupt):
    assert receipt(actions.APPLY,BASE|{"template_species_id":TEMPLATE},world(),world(project=7),corrupt)["verified"] is None


def test_retained_real462_species_project_scope():
    from iag.stellaris.execution.save_reconciliation import read_save
    relative=Path(".ogas-team/theaters/actions/S-11/windows-evidence/t373a03/out/t373_before_1.sav")
    root=next((p for p in Path(__file__).resolve().parents if (p/relative).is_file()),None)
    if root is None:
        pytest.skip("Requires retained project real4.6.2 save")
    save=read_save(root/relative)
    assert 'version="Corona Borealis v4.6.2"' in save["gamestate"][:160]
    rows=actions.projects(WorldStateIndex(save["gamestate"]),16777219)
    project=next(row for row in rows if row["project_id"]==6)
    assert project=={"project_id":6,"convert_to":51,"scopes":[{"species_id":51,"planet_id":3}]}
