"""Prepared narrow tests. T378.32 forbids executing tests in the worker."""
from types import SimpleNamespace
import pytest
from pydantic import ValidationError
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.execution.identity_actions_t378_targets import target_data, COMMANDS, INSPECT_ONLY
from iag.stellaris.execution.identity_actions_t378 import bindings, measure, declared_match, basis, read_effect, parameters, quote_data


def world(key="old",literal="no",extra=""):
    # These generation IDs are synthetic unit data, never emitted as live inputs.
    return WorldStateIndex(f'''
country={{0={{fleets_manager={{owned_fleets={{100663299}}}}}}}}
fleet={{100663299={{name={{key="{key}" literal={literal}}} controller=0 owner=0}}}}
ships={{117440516={{fleet=100663299 name={{key="{key}" literal={literal}}}}}}}
galactic_object={{134217733={{name={{key="{key}" literal={literal}}}}}}}
planets={{planet={{150994950={{colony=167772167 name={{key="{key}" literal={literal}}}}}}}}}
colony={{167772167={{planet=150994950}}}}
{extra}
''')


@pytest.mark.parametrize("action,key,identity",[
    ("rename_fleet","fleet_id",100663299),("rename_ship","ship_id",117440516),
    ("rename_planet","planet_id",150994950),("rename_system","system_id",134217733)])
def test_primary_binding_and_literal_effect(action,key,identity):
    target={key:identity,"new_name":" Literal $UNRESOLVED$ 星 "}
    before=measure(action,target,0,world())
    assert before["name"]["key"]=="old"
    rows=bindings(action,target,0,world())
    assert rows[0].value==0 and rows[-1].text_value==target["new_name"]
    if action=="rename_planet":
        assert rows[1].storage_kind=="native_text_value"
        assert rows[1].text_value==str(identity)
        assert rows[1].text_value!="167772167"  # CColony is not the Planet
    else:
        assert rows[1].value==identity
    assert declared_match(action,target,{"name":{"key":target["new_name"],"literal":True,"variables":[["unused","x"]]}})
    assert declared_match(action,target,{"name":{"key":target["new_name"],"literal":False,"variables":[]}}) is None


@pytest.mark.parametrize("value",[True,"100663299",-1,0xFFFFFFFF])
def test_strict_full_ref(value):
    with pytest.raises(ValidationError):
        target_data("rename_fleet",{"fleet_id":value,"new_name":"X"})


def test_text_is_not_normalized_or_interpreted_and_utf8_bound():
    assert target_data("rename_country",{"new_name":"  $NAME$ 星  "})["new_name"]=="  $NAME$ 星  "
    for text in ("x\0y","星"*171):
        with pytest.raises((ValidationError,ValueError)):
            target_data("rename_country",{"new_name":text})
    with pytest.raises(ValidationError):
        target_data("rename_country",{"new_name":"X","native_address":123})


def test_full_generation_and_only_declared_name():
    target={"fleet_id":100663299,"new_name":"N"}
    with pytest.raises(ValueError):
        bindings("rename_fleet",dict(target,fleet_id=117440515),0,world())
    saved=SimpleNamespace(visible={"game_date":"2215.01.01"},snapshot=SimpleNamespace(index=world()))
    proof=basis("rename_fleet",target,0,saved)
    text=world("N","yes",extra="unrelated={ minerals=999 }").text
    save={"gamestate":text,"date":"2215.01.01","name":"synthetic.sav","sha256":"fixture"}
    posted={"game_date":"2215.01.01","department_effect_basis":proof}
    result=read_effect("rename_fleet",target,0,save,posted)
    assert result["verified"] is True
    posted["department_effect_basis"]={**proof,"target":dict(target,new_name="wrong")}
    assert read_effect("rename_fleet",target,0,save,posted)["verified"] is not True


def test_pending_operations_have_specific_missing_roles():
    assert len(COMMANDS)==13
    assert set(INSPECT_ONLY)=={"rename_species","rename_faction","rename_council_titles","rename_ruler_titles"}
    for action in INSPECT_ONLY:
        assert INSPECT_ONLY[action]


def test_text_uses_existing_hex_native_text_transport():
    value=" \n$NAME$ 星\t"
    parameter=next(p for p in parameters("rename_fleet") if p.name=="new_name")
    assert parameter.parameter_type=="native_text"
    assert parameter.encode(value)=="hex:"+value.encode("utf8").hex()
    assert parameter.encode("")=="hex:"
    assert target_data("rename_fleet",{"fleet_id":0,"new_name":value})["new_name"]==value


@pytest.mark.parametrize("action,target,raw",[
    ("rename_leader",{"leader_id":1761607680,"new_name":"N"},
     'leaders={1761607680={name={full_names={key="N" literal=yes}} owner=0}}'),
    ("rename_army",{"army_id":20,"new_name":"N"},
     'army={20={name={key="N" literal=yes} owner=0}}'),
    ("rename_sector",{"sector_id":0,"new_name":"N"},
     'sectors={0={name={key="N" literal=yes} owner=0}}'),
    ("rename_waystation_network",{"waystation_network_id":0,"new_name":"N"},
     'waystation_networks={0={name={key="N" literal=yes} waystations={44}}}'),
])
def test_remaining_ready_effect_reads_only_declared_literal(action,target,raw):
    index=WorldStateIndex(raw+'\ncountry={0={name={key="country"}}}')
    assert declared_match(action,target,measure(action,target,0,index)) is True
    assert bindings(action,target,0,index)[1].value==next(v for k,v in target.items() if k.endswith("_id"))


def test_no_guessed_free_quote():
    projected=quote_data(SimpleNamespace(native_cost=None,native_cost_source="unknown"))
    assert projected["price"] is None and projected["price_status"]=="unknown"
    assert projected["time"] is None
