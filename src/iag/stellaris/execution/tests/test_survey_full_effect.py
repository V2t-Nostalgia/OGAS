"""BEFORE-frozen survey target coverage and attributable completion (R144)."""
from types import SimpleNamespace

import pytest

from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution.department_save_effects import read_department_effect
from iag.stellaris.execution.product_hooks import department_basis
from iag.stellaris.state.state_index import WorldStateIndex

TARGET = {'fleet_id': 1, 'system_id': 10}


def index(*, orders=(), done=(), foreign_done=(), system=10, owner=0, missing=()):
    commands = '\n'.join('order={ survey_planet_order={ deposit_holder={ type=0 id=%d } order_id=%d } }'
                         % (planet, number) for number, planet in enumerate(orders))
    planets = '\n'.join(f'{p}={{ surveyed_by={0 if p in done else 1 if p in foreign_done else 2} }}'
                        for p in (100, 101, 102) if p not in missing)
    return WorldStateIndex('''country={
0={ fleets_manager={ owned_fleets={ fleet=1 } } }
1={ fleets_manager={ owned_fleets={ fleet=9 } } }
}
fleet={
1=
{
owner=%d
controller=%d
ship_class=shipclass_science_ship
ships={ 200 }
%s
}
}
galactic_object={
%d=
{
starbases={ 4294967295 }
planet=100
planet=101
planet=102
}
}
leaders={ 7={ class="scientist" country=0 } }
planets={ %s }
''' % (owner, owner, commands, system, planets))


def bound(idx, *, version='4.6.2', visible=True):
    fleet = {'fleet_id': 1, 'ship_class': 'shipclass_science_ship', 'ship_ids': [200], 'leader_ids': [7],
             'movement': {'state': 'move_idle', 'current_system_id': 10}}
    domains = {'military': {'fleets': [fleet], 'systems': [
        {'system_id': 10, 'planet_ids': [100, 101, 102], 'hyperlane_neighbors': [],
         'owned_by_owner': None, 'discovered_by_owner': visible, 'ownership_status': 'unknown'}]}}
    return SavedDepartmentRules(None).bind(SimpleNamespace(index=idx), {
        'country_id': 0, 'snapshot_id': 'synthetic-before', 'game_version': version,
        'game_date': '2200.01.01', 'domains': domains}, None, '4.6.2')


def posted(idx=None):
    idx = idx or index(done=(102,))
    return {'game_date': '2200.01.01', 'department_effect_basis':
            department_basis('survey_system', TARGET, 0, bound(idx))}


def read(idx, packet, *, date='2200.02.01', target=TARGET, owner=0):
    saved = {'name': 'synthetic.sav', 'sha256': 'synthetic-after', 'date': date, 'gamestate': idx.text}
    return read_department_effect('survey_system', target, owner, saved, packet)


def ordered_packet(*, orders=(100,), initial=None):
    packet = posted(initial)
    order = read(index(orders=orders, done=(102,)), packet, date='2200.01.01')
    assert order['verified'] is True and order['effect_stage'] == 'order_recorded'
    packet['previous_save_effect'] = order
    return packet


def test_live_order_needs_all_bodies_and_a_later_save():
    packet = ordered_packet()
    order = packet["previous_save_effect"]
    order["source"] = "live_read"
    order["date"] = order.pop("save_date")
    assert read(index(done=(100,102)), packet)["verified"] is None
    complete = index(done=(100,101,102))
    assert read(complete, packet, date=order["date"])["verified"] is None
    assert read(complete, packet)["effect_stage"] == "survey_completed"
    order["source"] = "save"
    assert read(complete, packet)["verified"] is None


def test_before_provider_freezes_all_unsurveyed_bodies_and_source():
    packet = posted()
    scope = packet['department_effect_basis']['before']['survey_required_targets']
    assert scope['planet_ids'] == [100, 101]
    assert scope['country_id'] == 0 and scope['target'] == TARGET
    assert scope['snapshot_id'] == 'synthetic-before'
    assert scope['eligibility_provider'] == 'SavedExpansionCandidates.targets'


def test_two_required_only_one_ordered_and_finished_cannot_complete():
    packet = ordered_packet()
    result = read(index(done=(100, 102)), packet)
    assert result['verified'] is None and 'effect_stage' not in result


def test_all_required_completed_positive_preserves_exact_order_and_save_provenance():
    packet = ordered_packet(orders=(100, 101))
    result = read(index(done=(100, 101, 102)), packet)
    assert result['verified'] is True and result['effect_stage'] == 'survey_completed'
    assert result['observed']['ordered'] == [{'planet_id': 100, 'order_id': 0}, {'planet_id': 101, 'order_id': 1}]
    assert result['save_sha256'] == 'synthetic-after' and result['expected'] == TARGET


def test_full_target_set_is_independent_of_order_subset():
    result = read(index(done=(100, 101, 102)), ordered_packet())
    assert result['effect_stage'] == 'survey_completed'
    assert len(result['observed']['before']['survey_required_targets']['planet_ids']) == 2
    assert len(result['observed']['ordered']) == 1


def test_order_only_is_a_separate_lower_layer():
    result = read(index(orders=(100, 101), done=(102,)), posted(), date='2200.01.01')
    assert result['verified'] is True and result['effect_stage'] == 'order_recorded'


@pytest.mark.parametrize('case', ['wrong_empire', 'wrong_system', 'wrong_fleet', 'missing_before',
                                  'missing_scope', 'foreign_survey', 'wrong_order_id', 'wrong_order_planet',
                                  'wrong_prior_target', 'wrong_prior_empire', 'wrong_prior_system',
                                  'same_day', 'no_order_chain', 'prior_before_changed'])
def test_non_attributable_or_incomplete_evidence_is_unconfirmed(case):
    packet = ordered_packet(orders=(100, 101))
    idx, date, owner, target = index(done=(100, 101, 102)), '2200.02.01', 0, TARGET
    if case == 'wrong_empire':
        owner = 1
    elif case == 'wrong_system':
        target = {**TARGET, 'system_id': 99}
    elif case == 'wrong_fleet':
        target = {**TARGET, 'fleet_id': 9}
    elif case == 'missing_before':
        packet['department_effect_basis'].pop('before')
    elif case == 'missing_scope':
        packet['department_effect_basis']['before'].pop('survey_required_targets')
    elif case == 'foreign_survey':
        idx = index(done=(102,), foreign_done=(100, 101))
    elif case == 'wrong_order_id':
        rows = packet['previous_save_effect']['observed']['ordered']
        rows[0] = {**rows[0], 'order_id': 999}
    elif case == 'wrong_order_planet':
        packet['previous_save_effect']['observed']['ordered'][0]['planet_id'] = 999
    elif case == 'wrong_prior_target':
        packet['previous_save_effect']['expected'] = {**TARGET, 'system_id': 99}
    elif case == 'wrong_prior_empire':
        packet['previous_save_effect']['observed']['after']['country_id'] = 1
    elif case == 'wrong_prior_system':
        packet['previous_save_effect']['observed']['after']['target'] = {**TARGET, 'system_id': 99}
    elif case == 'same_day':
        date = '2200.01.01'
    elif case == 'no_order_chain':
        packet.pop('previous_save_effect')
    elif case == 'prior_before_changed':
        packet['previous_save_effect']['observed']['before'] = {'orders': [], 'completed': []}
    result = read(idx, packet, date=date, owner=owner, target=target)
    assert result['verified'] is None and 'effect_stage' not in result


@pytest.mark.parametrize('case', ['wrong_version', 'hidden_system', 'missing_body', 'foreign_fleet'])
def test_existing_provider_does_not_fabricate_a_scope(case):
    idx = index(done=(102,), missing=(101,) if case == 'missing_body' else (),
                owner=1 if case == 'foreign_fleet' else 0)
    context = bound(idx, version='4.6.1' if case == 'wrong_version' else '4.6.2',
                    visible=case != 'hidden_system')
    assert context.effect_proof('survey_system', TARGET) == {}


