"""Frozen whole-system station receipts; all saves here are synthetic unit inputs."""
import copy
import json
import zipfile
from contextlib import contextmanager

import pytest

from iag.rules import RuleService
from iag.rules.parser import Node
from iag.rules.saved_department_actions import SavedDepartmentRules
from iag.stellaris.execution.department_save_effects import read_department_effect
from iag.stellaris.execution.product_hooks import department_basis
from iag.stellaris.execution.save_reconciliation import read_save
from iag.stellaris.state.world_snapshot import SnapshotIdentity, WorldSnapshot


ACTIONS = ('build_mining_station', 'build_research_station')
TARGET = {'fleet_id': 2, 'system_id': 10}


def block(key, value):
    return f'{key}=\n{{\n' + '\n'.join('\t' + line for line in value.splitlines()) + '\n}\n'


def station_text(kind, *, orders=(), stations=(), missing_hull=False, holder=100, existing=False, science=False):
    """stations: (planet, fleet, ship, class, owner, controller)."""
    own = [2, 30] + [f for _, f, _, _, owner, _ in stations if owner == 0]
    other = [f for _, f, _, _, owner, _ in stations if owner == 1]
    country = block(0, 'fleets_manager={owned_fleets={' + ' '.join(f'fleet={f}' for f in own)
        + '}}\nterra_incognita={systems={}}\ntech_status={level=0}\n'
          'modules={standard_economy_module={resources={energy=100}}}')
    country += block(1, 'fleets_manager={owned_fleets={' + ' '.join(f'fleet={f}' for f in other) + '}}')
    order_text = ''.join(block('current_order' if n == 0 else 'order',
        f'build_orbital_station_order={{deposit_holder={{type=0 id={p}}} class={k} order_id={n}}}')
        for n, (p, k) in enumerate(orders))
    ship_class = 'shipclass_science_ship' if science else 'shipclass_constructor'
    fleet = block(2, f'ship_class={ship_class}\n'
        'ships={2}\nowner=0\ncontroller=0\n'
        'movement_manager={coordinate={origin=10} state=move_idle}\n' + order_text)
    fleet += block(30, 'ship_class=shipclass_starbase\nships={31}')
    leaders = block(7, 'class="scientist"\ncountry=0') if science else ''
    ships = block(2, 'fleet=2\nleader=7' if science else 'fleet=2') + block(31, 'fleet=30\ncoordinate={origin=10}')
    if existing:
        # An old hull owned by the actor elsewhere cannot become a newly built station.
        fleet += block(50, 'ships={501}\nship_class=shipclass_mining_station')
        country = country.replace('fleet=30', 'fleet=30 fleet=50')
        ships += block(501, 'fleet=50')
    for planet, fid, sid, station, owner, controller in stations:
        fleet += block(fid, f'ship_class={station}\nships={{{sid}}}\nowner={owner}\ncontroller={controller}\n'
            + block('movement_manager', 'coordinate={origin=10}\n' + block('orbit', block('orbitable', f'planet={planet}'))))
        if not missing_hull:
            ships += block(sid, f'fleet={fid}')
    planets = ''.join(block(p, f'surveyed_by=0\ndeposits={{{d}}}\n') for p, d in ((100, 1), (101, 2), (102, 3)))
    deposits = ''.join(block(d, f'type="rule_{d}"\ndeposit_holder={{type=0 id={holder if d == 1 else p}}}')
        for p, d in ((100, 1), (101, 2), (102, 3)))
    return ('date="2215.01.01"\ngalaxy={name="synthetic-T348"}\nplayer={\n{\ncountry=0\n}\n}\n'
        + block('country', country) + block('fleet', fleet) + block('ships', ships)
        + block('fleet_template', '') + block('ship_design', '') + block('leaders', leaders)
        + block('colony', '') + block('pop_jobs', '') + block('buildings', '')
        + block('districts', '') + block('zones', '') + block('zone_slots', '') + block('species', '')
        + block('galactic_object', block(10, 'planet=100\nplanet=101\nplanet=102\nstarbases={7}\ndiscovery={0}'))
        + block('planets', planets) + block('deposit', deposits)
        + block('starbase_mgr', block('starbases', block(7, 'station=31\nlevel="starbase_level_outpost"'))))


def write_save(path, text, date='2215.01.01', version='4.6.2'):
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('meta', f'name="SYNTHETIC UNIT INPUT"\nversion="v{version}"\ndate="{date}"\n')
        archive.writestr('gamestate', text)
    return read_save(path)


class JsonParser:
    identity = 'T348-json-unit-parser'

    def parse(self, text, path=''):
        return tuple(Node.from_json(row) for row in json.loads(text))


def saved_world(tmp_path, text):
    before = tmp_path / 'synthetic-before.sav'
    saved = write_save(before, text)
    stat = before.stat()
    world = WorldSnapshot(SnapshotIdentity(before, stat.st_size, stat.st_mtime_ns, saved['sha256'], None, None))
    visible = {'country_id': 0, 'snapshot_id': saved['sha256'], 'game_date': saved['date'],
        'game_version': '4.6.2', 'domains': {'military': world.fleet_profile(owner=0)}}
    return saved, world, visible


@contextmanager
def station_case(tmp_path, action='build_research_station', *, existing=False, holder=100):
    kind = 'shipclass_mining_station' if action == ACTIONS[0] else 'shipclass_research_station'
    game = tmp_path / 'rules'
    file = game / 'common/deposits/unit.txt'
    file.parent.mkdir(parents=True)
    def deposit(n, station):
        category = 'orbital_mining_deposits' if station == 'shipclass_mining_station' else 'orbital_research_deposits'
        return Node(f'rule_{n}', children=(Node('station', value=station), Node('resources', children=(
            Node('category', value=category), Node('produces', children=(Node('fixture_yield', value='2'),))))))
    nodes = [deposit(n, kind if n < 3 else 'shipclass_research_station' if kind == 'shipclass_mining_station'
                     else 'shipclass_mining_station') for n in (1, 2, 3)]
    file.write_text(json.dumps([n.to_dict() for n in nodes]), encoding='utf-8')
    saved, world, visible = saved_world(tmp_path, station_text(kind, existing=existing, holder=holder))
    with RuleService(game_root=game, game_version='4.6.2', parser=JsonParser(), read_launcher_order=False) as rules:
        bound = rules.saved_department_actions.bind(world, visible, game, '4.6.2')
        basis = department_basis(action, TARGET, 0, bound)
        yield {'action': action, 'kind': kind, 'before': saved, 'world': world, 'bound': bound,
            'rules': rules, 'basis': basis, 'posted': {'game_date': saved['date'], 'department_effect_basis': basis},
            'rules_input': {'game_root': str(game), 'parser': 'unit-parser', 'cache_directory': str(tmp_path / 'cache')}}


def observe(case, *, orders=(), stations=(), date='2215.01.01', posted=None, **kw):
    save = {'name': 'synthetic-observation', 'sha256': '1' * 64, 'date': date,
            'gamestate': station_text(case['kind'], orders=orders, stations=stations, **kw)}
    return read_department_effect(case['action'], TARGET, 0, save, posted or case['posted'])


def recorded(case):
    return observe(case, orders=[(p, case['kind']) for p in (100, 101)])


def completed(case, planets=(100, 101)):
    return [(p, 400 + n, 500 + n, case['kind'], 0, 0) for n, p in enumerate(planets)]


@pytest.mark.parametrize('action', ACTIONS)
def test_actual_bound_rules_freeze_full_set_and_identity(tmp_path, action):
    with station_case(tmp_path, action) as c:
        scope = c['basis']['station_scope']
        assert scope['snapshot_sha256'] == c['world'].identity.sha256 == c['basis']['save_sha256']
        assert scope['rule_load_fingerprint'] == c['rules'].load_plan.fingerprint
        assert scope['actor_country_id'] == 0 and scope['game_date'] == c['before']['date']
        assert {p['planet_id'] for p in scope['eligible_planets']} == {100, 101}
        assert [p['deposits'][0]['rule_key'] for p in scope['eligible_planets']] == ['rule_1', 'rule_2']
        assert all(p['deposits'][0]['station_class'] == c['kind'] for p in scope['eligible_planets'])
        assert c['bound'].query(action, target=TARGET)['candidates'][0]['evidence']['target_deposit_count'] == 2


@pytest.mark.parametrize('action', ACTIONS)
def test_full_order_then_complete_new_owned_hulls(tmp_path, action):
    with station_case(tmp_path, action) as c:
        order = recorded(c)
        assert order['verified'] is True and order['effect_stage'] == 'order_recorded'
        posted = {**c['posted'], 'previous_save_effect': order}
        built = observe(c, stations=completed(c), date='2215.02.01', posted=posted)
        assert built['verified'] is True and built['effect_stage'] == 'stations_built'
        assert {r['ship_ids'][0] for r in built['observed']['after']['completed']} == {500, 501}


@pytest.mark.parametrize('orders', [(100,), (100, 102), (102,), ()])
def test_partial_or_replacement_orders_never_define_intent(tmp_path, orders):
    with station_case(tmp_path) as c:
        order = observe(c, orders=[(p, c['kind']) for p in orders])
        assert order['verified'] is None and 'effect_stage' not in order
        built = observe(c, stations=completed(c), date='2215.02.01',
                        posted={**c['posted'], 'previous_save_effect': order})
        assert built['verified'] is None


@pytest.mark.parametrize('failure', ['one', 'replacement', 'wrong_class', 'owner', 'controller', 'orbit',
    'missing_hull', 'old_ship', 'same_day', 'no_order', 'wrong_chain', 'wrong_deposit', 'only_order',
    'same_system_count', 'missing_order_inventory'])
def test_full_order_does_not_confirm_incomplete_or_unattributable_builds(tmp_path, failure):
    with station_case(tmp_path, existing=failure == 'old_ship') as c:
        order = recorded(c)
        posted = {**c['posted'], 'previous_save_effect': copy.deepcopy(order)}
        rows, kw, date = completed(c), {}, '2215.02.01'
        if failure == 'one': rows = rows[:1]
        if failure == 'replacement': rows = completed(c, (100, 102))
        if failure == 'same_system_count': rows = completed(c, (102,))
        if failure in ('wrong_class', 'owner', 'controller', 'orbit', 'old_ship'):
            row = list(rows[1])
            field, value = {'wrong_class': (3, 'shipclass_mining_station'), 'owner': (4, 1),
                'controller': (5, 1), 'orbit': (0, 999), 'old_ship': (2, 501)}[failure]
            row[field] = value
            rows[1] = tuple(row)
        if failure == 'missing_hull': kw['missing_hull'] = True
        if failure == 'same_day': date = '2215.01.01'
        if failure == 'no_order': posted.pop('previous_save_effect')
        if failure == 'wrong_chain': posted['previous_save_effect']['observed']['station_scope']['snapshot_sha256'] = '0' * 64
        if failure == 'missing_order_inventory': posted['previous_save_effect']['observed']['after'].pop('existing_owned_ship_ids')
        if failure == 'wrong_deposit': kw['holder'] = 999
        if failure == 'only_order': rows, kw['orders'] = [], [(p, c['kind']) for p in (100, 101)]
        result = observe(c, stations=rows, date=date, posted=posted, **kw)
        assert result['verified'] is None and 'effect_stage' not in result


@pytest.mark.parametrize('missing', ['proof', 'before', 'sha', 'rules_fingerprint', 'inventory', 'deposit_holder'])
def test_missing_evidence_stays_unknown(tmp_path, missing):
    with station_case(tmp_path) as c:
        posted = copy.deepcopy(c['posted'])
        basis = posted['department_effect_basis']
        if missing == 'proof': basis.pop('station_scope')
        if missing == 'before': basis.pop('before')
        if missing == 'sha': basis['save_sha256'] = '0' * 64
        if missing == 'rules_fingerprint': basis['station_scope'].pop('rule_load_fingerprint')
        if missing == 'inventory': basis['before'].pop('existing_owned_ship_ids')
        if missing == 'deposit_holder': basis['station_scope']['eligible_planets'][0]['deposits'][0].pop('deposit_holder')
        result = observe(c, orders=[(p, c['kind']) for p in (100, 101)], posted=posted)
        assert result['verified'] is None


def test_existing_station_on_same_body_cannot_be_new(tmp_path):
    with station_case(tmp_path) as c:
        # Even if an archived basis were inconsistent with eligibility, it cannot promote an existing station.
        prior = recorded(c)
        old = completed(c)[0]
        c['basis']['before']['completed'] = [{'planet_id': old[0], 'object_id': old[1]}]
        prior['observed']['before'] = copy.deepcopy(c['basis']['before'])
        result = observe(c, stations=completed(c), date='2215.02.01',
            posted={**c['posted'], 'previous_save_effect': prior})
        assert result['verified'] is None


def test_before_holder_requires_two_way_identity(tmp_path):
    with pytest.raises(ValueError, match='station_scope_deposit_holder_unproven'):
        with station_case(tmp_path, holder=999):
            pytest.fail('Unproven holder must not bind')


def test_missing_current_rules_and_mismatched_snapshot_are_rejected(tmp_path):
    with station_case(tmp_path) as c:
        missing = SavedDepartmentRules(None).bind(c['world'], c['bound'].visible, None, '4.6.2')
        with pytest.raises(ValueError, match='current_rules_or_snapshot_missing'):
            missing.effect_proof(c['action'], TARGET)
        for fields in ({'snapshot_id': 'wrong'}, {'game_date': '2215.02.01'}, {'game_version': '4.6.1'}):
            bound = c['rules'].saved_department_actions.bind(c['world'], {**c['bound'].visible, **fields}, None, '4.6.2')
            with pytest.raises(ValueError, match='snapshot_or_rules_identity_mismatch'):
                bound.effect_proof(c['action'], TARGET)


@pytest.mark.parametrize('action,stage,command,station', [
    ('survey_system', 'survey_completed', 'survey_planet_order', None),
    ('build_outpost', 'outpost_built', 'build_orbital_station_order', 'shipclass_starbase')])
def test_legacy_survey_and_outpost_contract_unchanged(tmp_path, action, stage, command, station):
    kind = 'shipclass_mining_station'
    def text(ordered=False, finished=False):
        points = (100, 101, 102) if action == 'survey_system' else (100,)
        raw = station_text(kind, orders=[(p, station) for p in points] if ordered else [], science=action == 'survey_system')
        if action == 'survey_system':
            raw = raw.replace('class=None ', '').replace('build_orbital_station_order', command)
            return raw if finished else raw.replace('surveyed_by=0', 'surveyed_by=1')
        return raw.replace('surveyed_by=0', 'orbital_defence=30\nsurveyed_by=0') if finished else raw
    _, world, visible = saved_world(tmp_path, text())
    bound = SavedDepartmentRules(None).bind(world, visible, None, '4.6.2')
    basis = department_basis(action, TARGET, 0, bound)
    if action == 'survey_system':
        assert basis['before']['survey_required_targets']['planet_ids'] == [100, 101, 102]
    posted = {'game_date': '2215.01.01', 'department_effect_basis': basis}
    def save(raw, date):
        return {'name': 'synthetic-legacy', 'sha256': '2' * 64, 'date': date, 'gamestate': raw}
    order = read_department_effect(action, TARGET, 0, save(text(ordered=True), '2215.01.01'), posted)
    assert order['verified'] is True and order['effect_stage'] == 'order_recorded'
    done = read_department_effect(action, TARGET, 0, save(text(finished=True), '2215.02.01'),
        {**posted, 'previous_save_effect': order})
    assert done['verified'] is True and done['effect_stage'] == stage


def test_cost_unknown_does_not_change_existing_station_effect_stages(tmp_path):
    with station_case(tmp_path) as c:
        order = recorded(c)
        assert order["verified"] is True and order["effect_stage"] == "order_recorded"
        assert order["cost_settlement"]["status"] == "unknown"
        done = observe(c, stations=completed(c), date="2215.02.01",
                       posted={**c["posted"], "previous_save_effect": order})
        assert done["verified"] is True and done["effect_stage"] == "stations_built"
        assert done["cost_settlement"] == order["cost_settlement"]
