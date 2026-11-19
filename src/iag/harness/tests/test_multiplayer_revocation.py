from unittest.mock import Mock, patch

import pytest

from iag.harness import AgentHarness
from iag.harness.planner import PlanningOutcome
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_scheduler_persistence import plan_with_tasks, task


def test_revocation_cancels_every_empire_and_preserves_claim_uncertainty(tmp_path):
    harness = AgentHarness(tmp_path / "harness.sqlite3", full_config())
    for country in ("a", "b"):
        harness.register_empire("s", country)
        harness.plan_book.persist("s", country, plan_with_tasks(task("one")), current_date="2200.01.01")
    with harness.store.connect(immediate=True) as connection:
        connection.execute("UPDATE schedule SET state = 'claimed' WHERE country_id = 'a'")
    harness.revoke_autonomy("s", "multiplayer_host_attempt")
    with harness.store.connect() as connection:
        states = dict(connection.execute("SELECT country_id, state FROM schedule").fetchall())
    assert states == {"a": "uncertain", "b": "cancelled"}
    with pytest.raises(RuntimeError, match="multiplayer_autonomy_revoked"):
        harness._check_autonomy()


def test_late_model_response_cannot_create_plan_after_revocation(tmp_path):
    harness = AgentHarness(tmp_path / "harness.sqlite3", full_config())
    harness.register_empire("s", "a")
    planner = Mock()
    planner.plan_leader.return_value = PlanningOutcome(leader_directive={"strategy_summary": "Wait"})

    def finish_after_lock(**kwargs):
        harness.revoke_autonomy("s", "multiplayer_join_attempt")
        return PlanningOutcome(plan=plan_with_tasks(task("late"), role=kwargs["role"]))

    planner.plan_department.side_effect = finish_after_lock
    with patch.object(harness, "_planner", return_value=planner):
        # tick may surface the revocation as an error; neither path may persist.
        try:
            harness.tick("s", "a", observation().model_copy(update={"country_id": "a"}))
        except RuntimeError as error:
            assert "multiplayer_autonomy_revoked" in str(error)
    assert harness.inspect_empire("s", "a")["schedule"] == []
    assert planner.plan_department.call_count == 1
