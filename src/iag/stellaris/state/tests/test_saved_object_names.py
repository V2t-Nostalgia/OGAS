import pytest

from iag.stellaris.state.saved_names import resolve_saved_object_name, saved_object_name


ENGLISH = {
    "NAME_Sol": "Sol", "HUMAN1_FLEET": "$ORD$ Fleet", "HUMAN1_SHIP_Hubble": "Hubble",
    "PREFIX_NAME_FORMAT": "$PREFIX$ $NAME$", "PRESCRIPTED_ship_prefix_humans1": "UNS",
    "PLANET_NAME_FORMAT": "$PARENT$ $NUMERAL$", "SUBPLANET_NAME_FORMAT": "$PARENT$$NUMERAL$",
    "WAYSTATION_NAME": "[root.GetName] $starbase_waystation_1$", "starbase_waystation_1": "Waystation",
    "ORD": "n100+10+(0-9):$C$th, n10+1:$C$st, n10+2:$C$nd, n10+3:$C$rd, def:$C$th",
}
CHINESE = {
    **ENGLISH, "NAME_Sol": "太阳", "HUMAN1_FLEET": "$ORD$舰队",
    "ORD": "n100+10+(0-9):第$C$, n10+1:第$C$, n10+2:第$C$, n10+3:第$C$, def:第$C$",
    "PREFIX_NAME_FORMAT": "$PREFIX$$NAME$", "HUMAN1_SHIP_Hubble": "哈勃",
    "PLANET_NAME_FORMAT": "$PARENT$$NUMERAL$", "WAYSTATION_NAME": "[root.GetName]$starbase_waystation_1$",
    "starbase_waystation_1": "航站",
}


@pytest.mark.parametrize(("raw", "english", "chinese"), [
    ('name={ key="NAME_Sol" }', "Sol", "太阳"),
    ('name={ key="$NAME_Sol$" }', "Sol", "太阳"),
    ('name={ key="%SEQ%" variables={ {key="fmt" value={key="HUMAN1_FLEET"}} '
     '{key="num" value={key="1"}} } }', "1st Fleet", "第1舰队"),
    ('name={ key="%SEQ%" variables={ {key="fmt" value={key="HUMAN1_FLEET"}} '
     '{key="num" value={key="11"}} } }', "11th Fleet", "第11舰队"),
    ('name={ key="PREFIX_NAME_FORMAT" variables={ {key="NAME" value={key="HUMAN1_SHIP_Hubble"}} '
     '{key="PREFIX" value={key="PRESCRIPTED_ship_prefix_humans1"}} } }', "UNS Hubble", "UNS哈勃"),
    ('name={ key="SUBPLANET_NAME_FORMAT" variables={ {key="PARENT" value={key="PLANET_NAME_FORMAT" '
     'variables={ {key="PARENT" value={key="NAME_Sol"}} {key="NUMERAL" value={key="I" literal=yes}} }}} '
     '{key="NUMERAL" value={key="a" literal=yes}} } }', "Sol Ia", "太阳Ia"),
    ('name={ key="WAYSTATION_NAME" variables={ {key="root.GetName" value={key="NAME_Sol"}} } }',
     "Sol Waystation", "太阳航站"),
    ('name={ key="Wayfarer_2" literal=yes }', "Wayfarer_2", "Wayfarer_2"),
    ('name="Parallel Line"', "Parallel Line", "Parallel Line"),
])
def test_saved_name_formats(raw, english, chinese):
    name = saved_object_name(raw)
    assert resolve_saved_object_name(name, ENGLISH.get) == (english, [])
    assert resolve_saved_object_name(name, CHINESE.get) == (chinese, [])


def test_unknown_localization_and_generated_raw_leaf():
    assert resolve_saved_object_name({"key": "NAME_unknown"}, ENGLISH.get) == (None, [])
    assert resolve_saved_object_name({"key": "Ablapus"}, ENGLISH.get) == ("Ablapus", ["Ablapus"])
    assert resolve_saved_object_name({"key": "$cycle$"}, {"cycle": "$cycle$"}.get) == (None, [])
    assert saved_object_name('ship={name="Hidden"}') is None
