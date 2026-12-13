"""Consumed orders and missing project instances are not negative evidence."""
import hashlib

from iag.stellaris.execution import player_fleet_actions as fleet
from iag.stellaris.execution import player_project_assignment as project
from iag.stellaris.state.state_index import WorldStateIndex


def state(*, design_a=10, design_b=10, include_project=True, assignment=False):
    instance = ('special_project={\nid=7\nspecial_project="EFFECT_TEST"\n'
                'scope={\ntype=planet\nid=12\n}\n}') if include_project else ''
    order = ('current_order={\ncollect_data_fleet_order={\nspecial_project=7\n'
             'order_id=2\ncan_reach=yes\n}\n}') if assignment else ''
    text = f'''country={{
0=
{{
fleets_manager={{
owned_fleets={{fleet=3}}
}}
{instance}
}}
}}
fleet={{
3=
{{
ships={{11 12}}
ship_class=shipclass_military
{order}
}}
}}
ships={{
11=
{{
ship_design_implementation={{design={design_a} upgrade=20}}
}}
12=
{{
ship_design_implementation={{design={design_b} upgrade=20}}
}}
}}
starbase_mgr={{
starbases={{}}
}}
galactic_object={{}}
'''
    depth, lines = 0, []
    for line in text.splitlines():
        leading_close = int(line.startswith('}'))
        lines.append('\t' * max(0, depth - leading_close) + line)
        depth += line.count('{') - line.count('}')
    return '\n'.join(lines) + '\n'


def save(text, date='2200.01.02'):
    return {'gamestate': text, 'name': 'synthetic-truth-regression', 'date': date,
            'sha256': hashlib.sha256(text.encode()).hexdigest()}


def posted(before):
    return {'game_date': '2200.01.01', 'department_effect_basis': {'before': before}}


def test_partial_upgrade_stays_unknown_until_all_selected_ships_are_proven():
    target = {'fleet_id': 3, 'shipyard_starbase_id': 0}
    before = fleet.measure('upgrade_fleet', target, 0, WorldStateIndex(state()))
    result = fleet.read_effect('upgrade_fleet', target, 0, save(state(design_a=20)), posted(before))
    assert result['verified'] is None and result['effect_stage'] == 'upgrade_partial'
    assert result['reason'] == 'department_effect_remains_unconfirmed'
    completed = fleet.read_effect('upgrade_fleet', target, 0,
                                  save(state(design_a=20, design_b=20)), posted(before))
    assert completed['verified'] is True and completed['effect_stage'] == 'upgrade_completed'


def test_disappearing_project_stays_unknown_and_exact_new_order_still_confirms():
    target = {'fleet_id': 3, 'special_project_id': 7}
    before = project.measure('assign_special_project', target, 0, WorldStateIndex(state()))
    for date in ['2200.01.01', '2200.01.02', '2200.02.01']:
        result = project.read_effect('assign_special_project', target, 0,
                                     save(state(include_project=False), date), posted(before))
        assert result['verified'] is None
        assert result['observed']['project_absent'] is True
        assert result['reason'] == 'department_effect_remains_unconfirmed'
    recorded = project.read_effect('assign_special_project', target, 0,
                                   save(state(assignment=True)), posted(before))
    assert recorded['verified'] is True and recorded['effect_stage'] == 'order_recorded'
