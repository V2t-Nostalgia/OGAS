"""Read-only 462 quote transport: keep unknown, true zero and work units distinct."""
from types import SimpleNamespace as S
from unittest.mock import Mock
import json

import pytest

from iag.stellaris.execution import windows_department as department
from iag.stellaris.execution.native_runtime import NativeCommandValidation, NativeProbeBinding
from iag.stellaris.execution.product_actions import WINDOWS_462
from iag.stellaris.execution.tests.test_native_capabilities import validation
from iag.stellaris.execution.tests.test_windows_department import provider


@pytest.mark.parametrize('cost,source,timing', [
    (None, 'unknown', None),
    ({}, 'current_engine', {'progress_needed_fixed': 0, 'progress_speed_fixed': 100000, 'scale': 100000, 'days': 0}),
    ({'energy': 100000000}, 'current_engine', {'progress_needed_fixed': 27000000, 'progress_speed_fixed': 100000, 'scale': 100000, 'days': 270}),
])
def test_clear_quote_survives_strict_native_dto_into_department_offer(tmp_path, monkeypatch, cost, source, timing):
    result = _quote(tmp_path, monkeypatch, 'clear_blocker', {'colony_id': 33, 'deposit_id': 193},
                    native_cost=cost, native_cost_source=source, native_timing=timing)
    assert result['price_native_fixed'] == cost
    assert result['price_status'] == ('unknown' if cost is None else source)
    assert result['time'] == timing
    assert result['time_status'] == ('unknown' if timing is None else 'current_engine')
    assert result['monthly_resource_impact_status'] == 'unknown'


def test_project_research_work_is_not_labeled_edict_upkeep_or_synthesized_eta(tmp_path, monkeypatch):
    work = {'schema': 'ogas.special_project_quote.v1', 'resource_scale': 100000,
            'research_work_native_fixed': {'physics_research': 12500000}, 'research_work_is_upfront': False,
            'configured_duration_days': None, 'progress_needed_native_fixed': 12500000,
            'progress_needed_scale': 100000, 'progress_unit': 'research_points',
            'progress_rate_native': 30, 'progress_rate_scale': 1, 'progress_rate_period': 'month',
            'estimated_time_status': 'unknown', 'estimated_days': None, 'estimated_months': None}
    result = _quote(tmp_path, monkeypatch, 'assign_special_project', {'fleet_id': 3, 'special_project_id': 9},
                    native_cost={'unity': 650000}, native_cost_source='current_engine', native_cost_state=work)
    assert result['project_progress'] == work
    assert result['research_work_native_fixed'] == {'physics_research': 12500000}
    assert result['research_work'] == {'physics_research': 125}
    assert result['research_work_is_upfront'] is False
    assert 'edict_economy_state' not in result
    assert result['time'] is None and result['time_status'] == 'unknown'


@pytest.mark.parametrize('eligible', [None, False, True])
def test_designation_offer_requires_current_bound_ui_predicate(tmp_path, monkeypatch, eligible):
    result = _quote(tmp_path, monkeypatch, 'set_colony_designation',
                   {'colony_id': 33, 'designation': 'col_generator'}, expected_offer=eligible is True,
                   native_colony_designation_eligible=eligible)
    if eligible is not True:
        assert result['rejected'][0]['reason'] == 'colony_designation_ui_unavailable'
        assert result['rejected'][0]['native_rule_false'] is False


def _quote(tmp_path, monkeypatch, action, target, expected_offer=True, **native_fields):
    backend = provider(tmp_path, build_id=WINDOWS_462)
    frame = {'world_identity': 20, 'instance_id': 30, 'country_id': 0, 'game_date': 42,
             'paused': True, 'post_invocations': 0}
    saved = S(same_version=True, visible={'game_date': '2260.01.01', 'snapshot_id': 'a'*64}, snapshot=S(index=None))
    original_hook = department.hook
    def selected_hook(entry):
        if entry == department.PRODUCT_ACTIONS[action].candidate_source:
            return lambda *a, **k: {'candidates': [{'parameters': target,
                'evidence': {'fixture': 'injected_current_quote'}}], 'truncated': False}
        return original_hook(entry)
    monkeypatch.setattr(department, 'hook', selected_hook)
    monkeypatch.setattr(department, 'bindings_for', lambda *a: (
        NativeProbeBinding(field='country', storage_kind='ref', reference_type='CCountry', value=0),))

    def validate(**kw):
        candidate = S(command_name=kw['command_name'], class_name='CInjectedReadOnlyFixture',
                      context=backend.store.context, candidate_id=kw['candidate_identity'], bindings=kw['bindings'])
        payload = validation(candidate).model_dump(mode='json')
        payload.update(native_fields)
        return NativeCommandValidation.model_validate_json(json.dumps(payload))

    client = S(inspect_campaign_identity=lambda: {'date': '2260.01.01', 'player_country_id': 0},
               describe_recovered_commands=lambda **kw: S(commands=tuple(department.COMMANDS.values())),
               validate_constraint_candidate=Mock(side_effect=validate), submit_command=Mock())
    backend.client = client
    service = S(provider=backend, client=client, store=backend.store, authority=S(actor_country_id=0),
                department_snapshot_source=lambda _: saved, _frame=lambda: frame,
                _record_offer=lambda _a, _candidate, _frame, _tool, quote: quote)
    result = {'instances': [], 'rejected': [], 'ranking': {'order_by': []},
              'coverage': {'validation_attempts': 0, 'validated': 0}}
    department.query(service, frame, {'action_type': action}, target, {}, {}, 1, result)
    assert len(result['instances']) == int(expected_offer)
    assert client.validate_constraint_candidate.call_count == 1
    client.submit_command.assert_not_called()
    assert frame['post_invocations'] == 0
    return result['instances'][0] if expected_offer else result
