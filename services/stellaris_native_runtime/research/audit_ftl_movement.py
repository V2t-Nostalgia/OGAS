"""Independently audit an isolated movement archive without contacting a game."""
import argparse
import hashlib
import json
import tarfile
from pathlib import Path

from iag.stellaris.execution.native_navigation import NativeNavigation
from iag.stellaris.state.fleet_profiles import (
    integer_scalar,
    movement_profile,
    optional_section,
)


def audit(path: Path) -> dict:
    with tarfile.open(path) as archive:
        def read(name):
            member = archive.getmember(name)
            if not member.isfile() or member.size > 4*1024*1024:
                raise ValueError('Unexpected movement evidence member')
            return json.load(archive.extractfile(member))

        summary = read('summary.json')
        before = read('fleet-before.json')
        target = before['target']
        route = NativeNavigation.model_validate(read('route-0.json'))
        assert route.reference == before['fleet'] and route.destination_system_id == target
        assert route.native_path_found and route.native_path_access
        receipt = read('receipt.json')
        assert receipt == read('cached-receipt.json')
        assert receipt['status'] in {'confirmed_by_packet', 'execution_observed'}
        history = read('request-history.json')
        assert len(history) == 1 and history[0]['request_id'] == receipt['action_intent_id']
        native = history[0]['result']['evidence']['execution_receipt']
        assert native['submitted'] and native['session_accepted'] and native['execute_sync']
        assert native['capture_window_complete']
        request = native['response']['payload']
        assert request['post_invoked'] and request['ownership_transferred'] and request['native_is_valid']
        assert request['world_identity'] == route.world_identity
        assert request['game_date_before'] == route.game_date_before
        installed = read('fleet-after-command.json')['body']
        assert movement_profile(installed)['target_system_id'] == target
        movements = [read(name) for name in sorted(archive.getnames())
                     if name.startswith('movement-') and name.endswith('.json')]
        assert movements
        manifest = read('run/session.json')
        journals = []
        for name in archive.getnames():
            if not name.startswith('step-') or not name.endswith('/started.json'):
                continue
            started = read(name)
            completed = read(name.removesuffix('started.json')+'completed.json')
            assert started['process'] == manifest['game']
            assert started['step_retries_allowed'] is False
            assert completed['step_replayed'] is False
            assert started['before']['clock']['paused'] and completed['after']['clock']['paused']
            assert type(started['days']) is int and started['days'] > 0
            assert completed['after']['days'] - started['before']['days'] == started['days']
            journals.append((started, completed))
        journals.sort(key=lambda pair: pair[0]['before']['days'])
        assert len(journals) == len(movements)
        previous = movements[0]['step']['before']['days']
        start = previous
        for movement, (started, completed) in zip(movements, journals, strict=True):
            step = movement['step']
            assert step['before'] == started['before'] and step['after'] == completed['after']
            assert step['before']['days'] == previous
            assert step['after']['days'] > previous and step['after']['clock']['paused']
            assert movement_profile(movement['body'])['current_system_id'] == movement['origin']
            previous = step['after']['days']
        final = movements[-1]
        assert final['origin'] == target and summary['arrival_observed']
        assert summary['advanced_days'] == previous-start
        last_jump = optional_section(optional_section(final['body'], 'movement_manager'), 'last_ftl_jump')
        assert integer_scalar(last_jump, 'to') == target
        assert integer_scalar(last_jump, 'fleet') == before['fleet']
        order_cleared = not optional_section(final['body'], 'current_order')
        assert read('exited.json')['exited']
    return {'archive':str(path), 'sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'native_posts':1, 'cached_repeat':True, 'advanced_days':previous-start,
            'exact_step_journals_verified':len(journals),
            'target_system_arrival_observed':True, 'order_cleared':order_cleared,
            'broker_outcome_tier':receipt['outcome_tier'],
            'automatic_effect_promotion':native['postcondition_verified'],
            'last_jump_raw':last_jump, 'production_campaign_changed':False,
            'audit_native_calls':0, 'audit_posts':0}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    result = audit(args.archive)
    with args.output.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, indent=2)
    print(json.dumps(result, indent=2))
