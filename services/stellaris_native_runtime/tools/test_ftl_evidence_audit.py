"""Offline audit must not promote a path or an old saved jump to traversal."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

_path = Path(__file__).resolve().parents[1] / 'research/audit_ftl_active.py'
_spec = importlib.util.spec_from_file_location('ftl_audit', _path)
_module = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_module)


def fixture():
    navigation = SimpleNamespace(
        native_path_found=True, native_path_access=True, destination_system_id=168,
        nodes=[SimpleNamespace(bypass_ref=4, bypass=SimpleNamespace(
            type='gateway', active=True, pathfind_usable=True))],
    )
    installed = {'last_jump': 'to=162 jump_method=jump_hyperlane'}
    state = {'last_jump': 'to=168 jump_method=jump_bypass bypass_from=4 bypass_to=5',
             'movement': {'current_system_id': 168}, 'current_order': ''}
    bypasses = {'4': 'type="gateway"', '5': 'type="gateway"'}
    return navigation, installed, state, bypasses


def test_saved_gateway_transit_and_arrival():
    navigation, installed, state, bypasses = fixture()
    assert _module.bypass_traversal(navigation, installed, [('p1', state)], bypasses, 'gateway') == ['p1']


@pytest.mark.parametrize('invalid', ['path', 'access', 'inactive', 'stale', 'different_type',
                                      'different_route', 'in_flight', 'wrong_system', 'sentinel'])
def test_insufficient_evidence_is_not_traversal(invalid):
    navigation, installed, state, bypasses = fixture()
    if invalid == 'path':
        navigation.native_path_found = False
    elif invalid == 'access':
        navigation.native_path_access = None
    elif invalid == 'inactive':
        navigation.nodes[0].bypass.active = False
    elif invalid == 'stale':
        installed['last_jump'] = state['last_jump']
    elif invalid == 'different_type':
        bypasses['5'] = 'type="wormhole"'
    elif invalid == 'different_route':
        navigation.nodes[0].bypass_ref = 10
    elif invalid == 'in_flight':
        state['current_order'] = 'move_to_system_order={system=168}'
    elif invalid == 'wrong_system':
        state['movement']['current_system_id'] = 169
    elif invalid == 'sentinel':
        state['last_jump'] = 'to=168 jump_method=jump_bypass bypass_from=4 bypass_to=4294967295'
    assert not _module.bypass_traversal(navigation, installed, [('p1', state)], bypasses, 'gateway')
