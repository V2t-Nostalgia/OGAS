"""Offline preflight of both replay arms; no HTTP and no Native transport."""
import json
import runpy
from pathlib import Path
from unittest.mock import patch

from iag.applications.native_discovery import query_native_actions


def test_both_replay_arms_can_resolve_recorded_offer(tmp_path):
    runner = runpy.run_path(str(Path(__file__).with_name('native_action_query_replay.py')))
    root = Path(__file__).resolve().parents[2]
    records = json.loads((root/'.runtime-evidence/semantic-selector-20261111-model01/fixture.json').read_text())
    service = runner['FrozenService'](records['manual-0026-query.json']['value']['response']['result'], 'move_fleet', 'military')
    service.provider.output = tmp_path
    control = runner['attach_fleet_selector_fixture'](service)
    target = {'fleet_id': 2, 'destination_system_id': 222}
    with patch('iag.applications.native_discovery.fleet_selector', side_effect=control):
        gap = query_native_actions(service, action_type='move_fleet', target=target)
        assert gap['status'] == 'capability_gap'
        recovered = query_native_actions(service, action_type='move_fleet', filters={'fleet_id': {'eq': 2}})
        assert recovered['instances'][0]['parameters'] == target
    service.seen.clear()
    direct = query_native_actions(service, action_type='move_fleet', target=target)
    assert direct['instances'][0]['parameters'] == target
    assert direct['coverage']['validation_attempts'] == 3
