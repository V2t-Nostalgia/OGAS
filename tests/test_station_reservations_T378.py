from iag.stellaris.state.expansion_order_facts import active_station_order_targets
from iag.stellaris.state.state_index import WorldStateIndex


def section(key, value):
    return str(key)+'=\n{\n'+'\n'.join('\t'+line for line in value.splitlines())+'\n}\n'


def test_current_and_nested_station_targets_belong_to_the_current_actor():
    country = section(0, 'fleets_manager={owned_fleets={fleet=660 fleet=661 fleet=662}}')
    fleet = section(660, 'owner=0\ncontroller=0\ncurrent_order={build_orbital_station_order={deposit_holder={type=0 id=2400} class=shipclass_research_station}}')
    fleet += section(661, 'owner=0\ncurrent_order={move_to_system_order={sub_order={build_orbital_station_order={deposit_holder={type=0 id=2405}}}}}')
    fleet += section(662, 'owner=1\ncurrent_order={build_orbital_station_order={deposit_holder={type=0 id=999}}}')
    index = WorldStateIndex(section('country', country)+section('fleet', fleet))
    assert active_station_order_targets(index, 0) == {2400, 2405}


def test_movement_targets_and_non_planet_holders_are_not_station_reservations():
    country = section(0, 'fleets_manager={owned_fleets={fleet=660}}')
    fleet = section(660, 'owner=0\ncurrent_order={move_to_planet_order={planet=2400 sub_order={build_orbital_station_order={deposit_holder={type=1 id=99}}}}}')
    assert not active_station_order_targets(WorldStateIndex(section('country', country)+section('fleet', fleet)), 0)
