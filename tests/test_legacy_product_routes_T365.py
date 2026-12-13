from types import SimpleNamespace as S
from unittest.mock import Mock

import pytest

from iag.stellaris.execution import product_actions as table
from iag.stellaris.execution import legacy_product_routes as routes
from iag.stellaris.execution.native_play import NativePlayService
from iag.stellaris.execution.player_legacy_actions import ACTIONS
from iag.stellaris.execution.save_reconciliation import EFFECT_READERS
from test_player_legacy_actions_T365 import saved, state, DATE, TARGETS


def test_registration_preserves_native_domain_and_does_not_extend_edition():
    from iag.stellaris.execution.windows_department import COMMANDS
    # T-373 shares the Windows command transport while retaining native-domain routes.
    native_domain = {key for key, entry in table.PRODUCT_ACTIONS.items() if entry.route == 'native_domain'}
    assert native_domain == set(ACTIONS)
    assert len(native_domain) == 5
    assert native_domain.isdisjoint(table.department_actions())
    view = table.authorization_catalog(set(), (), None, True, build_id=table.WINDOWS_462)
    rows = {row['action_type']: row for row in view['actions']}
    for action in ACTIONS:
        entry = table.PRODUCT_ACTIONS[action]
        assert COMMANDS[action] == entry.command
        assert entry.route == 'native_domain' and entry.semantic_model is None
        assert entry.builds == (table.WINDOWS_462,) and entry.presets == ()
        assert not entry.default_enabled and not entry.managed_migrated
        assert rows[action]['status'] == 'unsupported' and not rows[action]['granted']
        assert rows[action]['capability']['qualification'] == 'qualification_pending'
        assert rows[action]['capability']['quote_totals_pending']
        assert not any(row['action_type'] == action for group in view['groups'] for row in group['actions'])
        assert action in EFFECT_READERS
        assert {p.name for p in routes.parameters(action)} == set(entry.parameter_schema['properties'])
        for name in (entry.candidate_source, entry.binding_builder, entry.quote, entry.runtime_entry, entry.effect_basis):
            assert callable(table.hook(name))


@pytest.mark.parametrize('action', ACTIONS)
def test_current_save_basis_is_captured_on_unchanged_native_path(action):
    snap = saved()
    service = S(client=S(inspect_campaign_identity=lambda: {'date': DATE}),
                department_snapshot_source=lambda actor: snap)
    candidate = S(tool=S(action_type=action), actor_country_id=0, target=TARGETS[action])
    result = NativePlayService.windows_save_basis(service, candidate)
    proof = result['department_effect_basis']
    assert proof['action_type'] == action and proof['save_sha256'] == snap.visible['snapshot_id']
    assert EFFECT_READERS[action](candidate.target, 0,
        {'date': DATE, 'gamestate': state(), 'name': 'unchanged.sav', 'sha256': 'b' * 64},
        {'game_date': DATE, 'department_effect_basis': proof})['verified'] is None


@pytest.mark.parametrize('date', (None, '2259.12.30'))
def test_missing_or_stale_save_does_not_manufacture_a_receipt_basis(date):
    service = S(client=S(inspect_campaign_identity=lambda: {'date': date}),
                department_snapshot_source=lambda actor: saved())
    candidate = S(tool=S(action_type='stop_research'), actor_country_id=0, target=TARGETS['stop_research'])
    assert 'department_effect_basis' not in NativePlayService.windows_save_basis(service, candidate)


def test_quote_and_execution_adapters_reuse_existing_entry_points(monkeypatch):
    import iag.applications.native_discovery as discovery
    query = Mock(return_value={'status': 'resolver_gap'})
    monkeypatch.setattr(discovery, 'query_native_actions', query)
    service = S(execute_recorded_instance=Mock(return_value={'status': 'rejected'}))
    assert routes.quote(service, action_type='stop_research', target=TARGETS['stop_research']) == {'status': 'resolver_gap'}
    query.assert_called_once_with(service, action_type='stop_research', target=TARGETS['stop_research'],
                                  filters=None, limit=1, allow_pause=False)
    assert routes.execute(service, 'an-offer', request_id='same-request') == {'status': 'rejected'}
    service.execute_recorded_instance.assert_called_once_with('an-offer', request_id='same-request')
