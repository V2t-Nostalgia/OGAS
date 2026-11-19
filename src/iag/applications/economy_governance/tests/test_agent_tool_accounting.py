from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from iag.applications.economy_governance.agent_tools import (
    AgentToolbox,
)
from iag.stellaris.execution.session_proxy_controller import SessionProxyError


class AgentToolAccountingTests(unittest.TestCase):
    def test_economy_ledger_contains_only_economy_executions(self) -> None:
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.successful_executions = [{"run_id": "construction-1"}]
        toolbox.research_executions = [{"run_id": "research-1"}]
        toolbox.provisional_executions = [{"run_id": "construction-2"}]
        toolbox.review_recorded = False

        self.assertTrue(toolbox.turn_action_recorded)
        self.assertEqual(
            toolbox.confirmed_turn_actions(),
            [{"run_id": "construction-1"}, {"run_id": "research-1"}],
        )
        self.assertEqual(
            toolbox.provisional_turn_actions(),
            [{"run_id": "construction-2"}],
        )

    def test_economy_toolbox_owns_research_tools(self) -> None:
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.technology = Mock(tool_names={"inspect_research_state"})
        toolbox.technology.dispatch.return_value = ({"fields": {}}, "research data")
        self.assertEqual(toolbox.dispatch("inspect_research_state", {}), ({"fields": {}}, "research data"))
        toolbox.technology.dispatch.assert_called_once_with("inspect_research_state", {})

    def test_research_receipt_is_accounted_without_using_construction_quota(self):
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.technology = Mock(tool_names={"execute_prepared_research"})
        toolbox.technology.dispatch.return_value = ({"success":True,"run_id":"research-1"}, "confirmed")
        toolbox.research_executions = []
        toolbox.successful_executions = []
        toolbox.provisional_executions = []
        toolbox.review_recorded = False
        toolbox.dispatch("execute_prepared_research", {})
        self.assertTrue(toolbox.turn_action_recorded)
        self.assertEqual(toolbox.confirmed_turn_actions()[0]['run_id'], 'research-1')
        self.assertEqual(toolbox.successful_executions, [])

    def test_research_plan_facts_use_the_same_snapshot_and_keep_receipts(self):
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.world_snapshot = object()
        toolbox.inspect_empire_state = Mock(return_value={'state':{'game_date':'2200.01.01'}})
        toolbox.technology = Mock()
        toolbox.technology.inspect.return_value = {'fields':{'physics':{'current':None}}}
        toolbox.store = Mock()
        toolbox.store.get_state.return_value = {'success':False,'error':'condition changed'}
        facts = toolbox.inspect_plan_state()
        self.assertIs(toolbox.technology.world_snapshot, toolbox.world_snapshot)
        self.assertIsNone(facts['research']['fields']['physics']['current'])
        self.assertEqual(facts['last_research_execution']['error'], 'condition changed')

    def test_execution_channel_status_is_sanitized(self) -> None:
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.config = {"execution_mode": "session_proxy"}
        raw_status = {
            "running": True,
            "ready": True,
            "state": "FLOW_LOCKED",
            "flow": {"route": "tailscale", "remote_ip": "192.0.2.44"},
            "source_actor": 2,
            "candidate_source_actors": [2],
            "armed": False,
            "insertion_count": 4,
            "synthetic_serial_count": 4,
            "pid": 1234,
        }
        with patch(
            "iag.applications.economy_governance.agent_tools."
            "SessionProxyController"
        ) as controller:
            controller.return_value.status.return_value = raw_status
            result = toolbox._execution_channel_status()

        self.assertTrue(result["flow_locked"])
        self.assertEqual(result["route"], "tailscale")
        self.assertNotIn("pid", result)
        self.assertNotIn("remote_ip", result)

    def test_execution_channel_status_failure_does_not_break_state_read(self) -> None:
        toolbox = AgentToolbox.__new__(AgentToolbox)
        toolbox.config = {"execution_mode": "session_proxy"}
        with patch(
            "iag.applications.economy_governance.agent_tools."
            "SessionProxyController"
        ) as controller:
            controller.return_value.status.side_effect = SessionProxyError(
                "broken runtime state"
            )
            result = toolbox._execution_channel_status()

        self.assertEqual(result["state"], "status_unavailable")
        self.assertFalse(result["ready"])
        self.assertFalse(result["flow_locked"])
        self.assertNotIn("broken runtime state", str(result))


if __name__ == "__main__":
    unittest.main()
