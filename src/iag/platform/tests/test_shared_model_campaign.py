"""Isolated campaign configuration and dated pacing, without network or game writes."""
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from iag.harness import AgentHarness, AgentRole, GameDate
from iag.harness.planner import PlanningOutcome
from iag.harness.experiment_deployments import hosted_single_model_platform_config
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_scheduler_persistence import plan_with_tasks, task
from iag.platform.service import PlatformService


def test_shared_hosted_profile_reaches_all_roles_without_persisting_secret(tmp_path):
    p = PlatformService(tmp_path)
    try:
        p.save_settings({'session_id': 'isolated'})
        p.register_empire({'country_id': 0, 'name': 'Test'})
        profile = hosted_single_model_platform_config()
        for name in profile['roles']:
            p.secrets.set(f'isolated/0/{name}', 'fixture-secret')
        for i in range(3):
            p.secrets.set(f'isolated/0/expert/{i}', 'fixture-secret')
        p.save_empire_config(0, profile)
        cfg = p._harness_config(0)
        assert cfg.economic_observation_mode == 'evidence_summary'
        assert not cfg.compact_semantic_evidence
        assert cfg.review_months(AgentRole.ECONOMY) == 12
        assert cfg.review_months(AgentRole.SUPREME) == 48
        assert cfg.expert_mode == 'shared_model'
        assert not cfg.setup_errors()
        for role in [cfg.supreme, cfg.economy, cfg.military, cfg.diplomacy, *cfg.experts]:
            assert role.endpoint.model == profile['roles']['supreme_leader']['model']['model']
            assert role.reasoning_effort == 'low'
            assert role.endpoint.sdk_max_retries == 0
            assert role.endpoint.api_key.get_secret_value() == 'fixture-secret'
            assert not role.system_prompt
        assert 'fixture-secret' not in str(p.empire_config(0))
        assert 'One hosted model' in cfg.expert_provenance()['qualification']
    finally:
        p.close()


def test_annual_wakeup_does_not_skip_dated_task_or_reconciliation(tmp_path):
    h = AgentHarness(tmp_path/'h.sqlite', full_config(max_department_reviews_per_tick=3,
                                                    ))
    h.register_empire('s', 'c')
    planner = Mock()
    planner.plan_leader.return_value = PlanningOutcome(leader_directive={'strategy_summary': 'Model strategy'})
    planner.plan_department.return_value = PlanningOutcome(no_action_reason='Model wait')
    with patch.object(h, '_planner', return_value=planner):
        h.tick('s', 'c', observation(game_date='2200.11.08'))
        assert h.next_wakeup_days('s', 'c', '2200.11.08', 360) == 360
        assert h.inspect_empire('s', 'c')['cadence']['economy_next'] == '2201.11.08'
        h.tick('s', 'c', observation(game_date='2201.01.08', revision=2))
        assert planner.plan_department.call_count == 3
    h.plan_book.persist('s', 'c', plan_with_tasks(task('later').model_copy(update={'due':'2201.02.08'})),
                        current_date='2201.01.08')
    assert h.next_wakeup_days('s', 'c', '2201.01.08', 360) == 30
    with patch.object(h.store, 'pending_verification', return_value=[{}]):
        assert h.next_wakeup_days('s', 'c', '2201.01.08', 360) == 1
    assert GameDate.parse('2200.11.08').add_days(360) == GameDate.parse('2201.11.08')
    with pytest.raises(ValueError):
        h.next_wakeup_days('s', 'c', '2201.01.08', 361)


@pytest.fixture
def supervised_tools(monkeypatch):
    tools = Path(__file__).resolve().parents[4] / 'services' / 'stellaris_native_runtime' / 'tools'
    monkeypatch.syspath_prepend(str(tools))
    import supervised_gameplay
    return supervised_gameplay


def test_controller_requires_finite_future_boundary_and_preserves_legacy(tmp_path, supervised_tools):
    SupervisedGame = supervised_tools.SupervisedGame
    game = SupervisedGame({'output': str(tmp_path/'e'), 'run_dir': str(tmp_path/'run'),
                          'campaign_id': 'fixture', 'decision_step_days': 360,
                          'end_game_date': '2201.11.08'})
    assert game.step_days == 360 and str(game.end_date) == '2201.11.08'
    with pytest.raises(ValueError):
        SupervisedGame({'output': str(tmp_path/'bad'), 'run_dir': 'unused',
                        'campaign_id':'fixture', 'decision_step_days':361})


def test_single_game_reserve_is_explicit_and_defaults_are_unchanged(supervised_tools):
    require_reserve = supervised_tools.require_reserve
    sample={'available_memory_bytes':10*1024**3, 'disk_free_bytes':20*1024**3}
    with pytest.raises(RuntimeError, match='Memory reserve'):
        require_reserve(sample,startup=True)
    require_reserve(sample,startup=True,startup_gib=9,runtime_gib=2)
    sample['available_memory_bytes']=3*1024**3
    with pytest.raises(RuntimeError):
        require_reserve(sample)
    require_reserve(sample,startup_gib=9,runtime_gib=2)
    sample['available_memory_bytes']=1024**3
    with pytest.raises(RuntimeError):
        require_reserve(sample,startup_gib=9,runtime_gib=2)
    with pytest.raises(ValueError):
        require_reserve(sample,startup_gib=8,runtime_gib=1)
