"""Audit isolated active-FTL records without contacting a game or changing receipts."""
import argparse
import hashlib
import json
import tarfile
from collections import Counter
from itertools import pairwise
from pathlib import Path

from iag.stellaris.execution.native_navigation import NativeNavigation
from iag.stellaris.state.fleet_profiles import (
    bare_scalar,
    float_scalar,
    integer_scalar,
    integer_values,
    movement_profile,
    optional_section,
    quoted_value,
)


def bypass_traversal(navigation, installed, observations, bypasses, required):
    """Require a new saved transit, not just a positive route or stale last jump."""
    if not navigation.native_path_found or navigation.native_path_access is not True:
        return []
    route_refs = {node.bypass_ref for node in navigation.nodes
                  if node.bypass and node.bypass.type == required
                  and node.bypass.active and node.bypass.pathfind_usable}
    if not route_refs:
        return []
    witnesses = []
    for record, state in observations:
        jump = state['last_jump']
        if not jump or jump == installed['last_jump']:
            continue
        source, target = integer_scalar(jump, 'bypass_from'), integer_scalar(jump, 'bypass_to')
        if any(ref is None or ref == 0xFFFFFFFF for ref in (source, target)):
            continue
        if not {source, target}.intersection(route_refs):
            continue
        if any(quoted_value(bypasses.get(str(ref), ''), 'type') != required for ref in (source, target)):
            continue
        destination = navigation.destination_system_id
        if (bare_scalar(jump, 'jump_method') == 'jump_bypass'
                and integer_scalar(jump, 'to') == destination
                and state['movement']['current_system_id'] == destination
                and not state['current_order']):
            witnesses.append(record)
    return witnesses


def audit(path: Path) -> dict:
    with tarfile.open(path) as tar:
        names = set(tar.getnames())

        def read(name):
            member = tar.getmember(name)
            assert member.isfile() and member.size <= 64 * 1024 * 1024
            return json.load(tar.extractfile(member))

        manifest = read('run/session.json')
        route_modes = Counter()
        routes = []
        named_routes = {}
        frame = None
        for name in sorted(names):
            if not name.startswith('evidence/route-') or not name.endswith('.json'):
                continue
            row = read(name)
            navigation = NativeNavigation.model_validate(row['result'])
            current = (navigation.world_identity, navigation.instance_id, navigation.game_date_before)
            assert frame is None or current == frame
            frame = current
            summary = navigation.decision_summary()
            assert not summary['execution_authorized']
            if not navigation.native_path_found:
                assert summary['route_access'] is None and summary['estimated_travel_days'] is None
            kinds = {n.bypass.type for n in navigation.nodes if n.bypass}
            route_modes.update(kinds)
            routes.append({'fixture': row['fixture'], 'found': navigation.native_path_found,
                           'access': summary['route_access'], 'modes': sorted(kinds)})
        for name in sorted(names):
            if name.startswith('evidence/') and name.endswith('-navigation.json'):
                navigation = NativeNavigation.model_validate(read(name))
                summary = navigation.decision_summary()
                named_routes[name] = {key: summary[key] for key in (
                    'fleet_id', 'origin_system_id', 'destination_system_id', 'route_found',
                    'route_access', 'estimated_travel_days', 'route')}
        receipts = {}
        for name in sorted(names):
            if not name.endswith('/receipt.json'):
                continue
            receipt = read(name)
            directory = name.removesuffix('/receipt.json')
            assert receipt == read(directory + '/cached-receipt.json')
            candidate = read(directory + '/candidate.json')
            intent = read(directory + '/intent.json')
            assert candidate['target'] == intent['target']
            assert candidate['actor_country_id'] == intent['authority']['actor_country_id']
            history = read(directory + '/history.json')
            matching = [r for r in history if r['request_id'] == receipt['action_intent_id']]
            assert len(matching) == 1
            native = matching[0]['result']['evidence'].get('execution_receipt', {})
            posted = native.get('submitted') is True
            if posted:
                payload = native['response']['payload']
                assert payload['post_invoked'] and payload['ownership_transferred'] and payload['native_is_valid']
                assert native['session_accepted'] and native['execute_sync'] and native['capture_window_complete']
                assert payload['candidate_identity'] == candidate['native_identity']
            receipts[directory] = {'status': receipt['status'], 'phase': matching[0]['phase'],
                'target': candidate['target'], 'actor': candidate['actor_country_id'],
                'submitted': posted, 'cached_repeat_identical': True,
                'automatic_effect_promotion': native.get('postcondition_verified')}
        journals = []
        for name in names:
            if name.startswith('evidence/step-') and name.endswith('/started.json'):
                started = read(name)
                completed = read(name.removesuffix('started.json') + 'completed.json')
                assert started['process'] == manifest['game']
                assert started['step_retries_allowed'] is False and completed['step_replayed'] is False
                assert started['before']['clock']['paused'] and completed['after']['clock']['paused']
                assert completed['after']['days'] - started['before']['days'] == started['days'] > 0
                journals.append((started['before']['days'], completed['after']['days']))
        journals.sort()
        assert all(left[1] == right[0] for left, right in pairwise(journals))
        states = {}
        for name in sorted(names):
            if not name.startswith('evidence/') or not name.endswith('.json'):
                continue
            if not any(part in name for part in ('before.json', '-installed.json', '-progress-')):
                continue
            row = read(name)
            if 'fleets' not in row:
                continue
            fleets = {}
            for ref, body in row['fleets'].items():
                if not body:
                    continue
                ships = {str(i): row.get('ships', {}).get(str(i)) for i in integer_values(body, 'ships')}
                fleets[ref] = {'movement': movement_profile(body), 'current_order': optional_section(body, 'current_order'),
                    'last_jump': optional_section(optional_section(body, 'movement_manager'), 'last_ftl_jump'),
                    'ship_cooldown_lines': {i: [line.strip() for line in text.splitlines() if 'cooldown' in line or 'jumpdrive' in line]
                                            for i, text in ships.items() if text}}
            states[name] = {'save': row['save'], 'fleets': fleets}
        assert read('evidence/exited.json')['exited']
        cooldowns = []
        for name in sorted(names):
            if not name.startswith('evidence/jump-cooldown-') or not name.endswith('.json'):
                continue
            navigation = NativeNavigation.model_validate(read(name))
            jump = navigation.active_moves.jump_drive
            cooldowns.append({'record': name, 'fleet_id': navigation.reference,
                'game_date': navigation.game_date_before,
                'cooldown_active': jump.cooldown_active,
                'remaining_days': jump.cooldown_remaining_days,
                'available_now': jump.available_now, 'native_reason': jump.fleet_reason})
        effects = {}
        for directory, receipt in receipts.items():
            mode = receipt['target'].get('movement_mode')
            if mode not in {'jump', 'catapult'} or not receipt['submitted']:
                continue
            fleet = str(receipt['target']['fleet_id'])
            installed = states[directory + '-installed.json']['fleets'][fleet]
            order_key = 'jumpdrive_order' if mode == 'jump' else 'quantum_catapult_order'
            order = optional_section(installed['current_order'], order_key)
            assert order
            requested = receipt['target']['destination_system_id']
            resolved = integer_scalar(order, 'system' if mode == 'jump' else 'actual_target')
            assert resolved is not None
            if mode == 'jump':
                assert resolved == requested
            observations = [
                {'record': name, **row['fleets'][fleet]}
                for name, row in states.items() if '-progress-' in name and fleet in row['fleets']
            ]
            competing = any(
                other != directory and row['submitted'] and str(row['target']['fleet_id']) == fleet
                for other, row in receipts.items()
            )
            arrived = [row['record'] for row in observations
                       if row['movement']['current_system_id'] == resolved and not row['current_order']]
            effects[directory] = {
                'order_type': order_key, 'requested_system': requested,
                'native_selected_actual_system': resolved,
                'arrival_and_order_clear_records': arrived,
                'isolated_post_effect_observed': bool(arrived) and not competing,
                'competing_posts_for_same_fleet': competing,
                'scatter_distribution_qualified': False,
                'historical_receipt_changed': False,
            }
            if mode == 'catapult' and 'evidence/catapult-ready.json' in names:
                observed = NativeNavigation.model_validate(read('evidence/catapult-ready.json'))
                assert observed.reference == int(fleet) and observed.destination_system_id == requested
                circle = observed.decision_summary()['active_movement']['quantum_catapult']['native_target_search_radius']
                saved_radius = float_scalar(order, 'radius')
                assert circle is not None and circle['value'] == saved_radius
                effects[directory]['native_target_search_radius'] = circle
                effects[directory]['radius_matches_saved_order'] = True
        bypass_effects = {}
        fixture_name = 'evidence/fixture-bypasses.json'
        if fixture_name in names:
            bypasses = read(fixture_name)['bypasses']
            for required in ('gateway', 'wormhole', 'lgate'):
                directory = 'evidence/' + required
                receipt = receipts.get(directory)
                if not receipt or not receipt['submitted']:
                    continue
                navigation = NativeNavigation.model_validate(read(directory + '-navigation.json'))
                assert navigation.reference == receipt['target']['fleet_id']
                assert navigation.destination_system_id == receipt['target']['destination_system_id']
                assert navigation.actor_country_id == receipt['actor']
                fleet = str(navigation.reference)
                installed = states[directory + '-installed.json']['fleets'][fleet]
                observations = [(name, row['fleets'][fleet]) for name, row in states.items()
                                if name.startswith(directory + '-progress-') and fleet in row['fleets']]
                witnesses = bypass_traversal(navigation, installed, observations, bypasses, required)
                bypass_effects[required] = {
                    'saved_transit_and_arrival_records': witnesses,
                    'isolated_traversal_observed': bool(witnesses),
                    'fixture_scripted_unlock': (read('evidence/summary.json').get('fixture_scripted_unlock', False)
                        if 'evidence/summary.json' in names else None),
                    'historical_receipt_changed': False,
                }
    return {'archive': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
            'route_queries': len(routes), 'routes_by_observed_bypass': dict(route_modes), 'routes': routes,
            'named_route_observations': named_routes,
            'receipts': receipts, 'independent_effect_observations': effects,
            'independent_bypass_observations': bypass_effects,
            'native_cooldown_observations': cooldowns,
            'exact_step_journals_verified': len(journals),
            'advanced_days': sum(b-a for a, b in journals), 'states': states,
            'effect_acceptance': 'Inspect actual order, target and cooldown evidence; dispatch alone is not arrival.',
            'audit_native_calls': 0, 'audit_posts': 0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.archive)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps({k: v for k, v in result.items() if k not in {'states', 'routes'}}, indent=2))
