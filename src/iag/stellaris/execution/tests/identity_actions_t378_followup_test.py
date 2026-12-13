"""Prepared T378.34 tests; worker must not execute them."""
import pytest
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution import identity_actions_t378_followup as actions


def world(country_extra="",positions_extra=""):
    # All numeric references in this function are synthetic contract fixtures.
    return WorldStateIndex('''
country={0={name={key="Country"} '''+country_extra+'''}}
species_db={16777217={name={key="S"} plural={key="Ss"} adjective={key="Adj"}}}
pop_factions={33554434={country=0 name={key="Faction"}}}
council_positions={council_positions={50331651={country=0 type=councilor_ruler '''+positions_extra+'''}}}
''')


def test_species_full_value_factory_target_binds_all_three_names_without_fabricated_country():
    target={"species_id":16777217,"new_name":"Species","new_plural":"Species plural","new_adjective":"Adjective"}
    rows=actions.bindings("rename_species",target,0,world())
    assert [(r.field,r.storage_kind) for r in rows]==[
        ("species","ref"),("name","native_text_value"),("plural","native_text_value"),
        ("adjective","native_text_value")]
    assert rows[0].value==16777217
    assert actions.ACTORS["rename_species"]=="identity_t378.current_player"


def test_faction_actor_uses_actual_target_country_relation():
    rows=actions.bindings("rename_faction",{"faction_id":33554434,"new_name":"F"},0,world())
    assert rows[0].reference_type=="CPopFaction" and rows[0].value==33554434
    assert actions.ACTORS["rename_faction"]=="object_country.faction"


def test_council_effect_is_country_record_keyed_by_current_seat_definition():
    target={"council_position_id":50331651,"male_title":"M","female_title":"F"}
    index=world('custom_council_titles={ { council_position="councilor_ruler" male="M" female="F" } '
                '{ council_position="unrelated" male="Other" female="Other" } }',
                'male="Wrong seat storage" female="Wrong seat storage"')
    after=actions.measure("rename_council_titles",target,0,index)
    assert after=={"definition":"councilor_ruler","male":"M","female":"F"}
    assert actions.match("rename_council_titles",target,after) is True
    rows=actions.bindings("rename_council_titles",target,0,index)
    assert [(r.field,r.storage_kind) for r in rows]==[
        ("council_position","ref"),("male","string"),("female","string")]


@pytest.mark.parametrize("heir,keys",[
    (False,("ruler_title","ruler_title_female")),(True,("heir_title","heir_title_female"))])
def test_ruler_heir_exact_direct_country_fields(heir,keys):
    target={"male_title":"M","female_title":"F","heir":heir}
    index=world(keys[0]+'={key="M" literal=yes} '+keys[1]+'={key="F" literal=yes} '
                'government={ruler_title={key="Unrelated"}} unrelated_resource=123')
    assert actions.match("rename_ruler_titles",target,actions.measure("rename_ruler_titles",target,0,index)) is True
    wrong=world('government={'+keys[0]+'={key="M" literal=yes} '+keys[1]+'={key="F" literal=yes}}')
    assert actions.match("rename_ruler_titles",target,actions.measure("rename_ruler_titles",target,0,wrong)) is None


def test_all_thirteen_descriptors_remain_single_rows_and_default_authority_is_external():
    rows=list(actions.descriptor_rows())
    assert len(rows)==len({r["action_type"] for r in rows})==13
    by={r["action_type"]:r for r in rows}
    for action in actions.ACTIONS:
        assert by[action]["binding_builder"].endswith("identity_actions_t378_followup:bindings")
        assert by[action]["actor_field"]==actions.ACTORS[action]
