"""Regression examples for audit F1/F2/F4; all transports remain offline."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from iag.core.application_plan import ApplicationPlanBook, _execution_is_provisional
from iag.core.context_window import build_context_messages, ContextBudgetExceeded
from iag.core.conversation_store import ConversationStore
from iag.infrastructure.llm.model_pool import ModelEndpoint


class AuditRegressionTests(unittest.TestCase):
    def test_unresolved_condition_and_newly_unblocked_dependency_never_dispatch(self):
        for dependency in (False, True):
            with (
                self.subTest(dependency=dependency),
                tempfile.TemporaryDirectory() as tmp,
            ):
                facts = {"power": 500}
                store = ConversationStore(Path(tmp) / "state.sqlite3")
                book = ApplicationPlanBook(store, "fleet_operations", lambda: facts)
                move = {
                    "node_id": "move",
                    "title": "Move",
                    "objective": "Requires 1000 power",
                    "expectations": [
                        {"fact": "/power", "operator": "gte", "value": 1000}
                    ],
                    "action": {
                        "action_id": "a",
                        "prepare_tool": "prepare_move",
                        "execute_tool": "execute_move",
                    },
                }
                nodes = [move]
                if dependency:
                    move["depends_on"] = ["ready"]
                    nodes.insert(
                        0,
                        {
                            "node_id": "ready",
                            "title": "Ready",
                            "objective": "Reach 500",
                            "completion_conditions": [
                                {"fact": "/power", "operator": "gte", "value": 500}
                            ],
                        },
                    )
                book.create(
                    {
                        "plan_id": "p",
                        "title": "Plan",
                        "objective": "Test",
                        "reason": "test",
                        "nodes": nodes,
                    }
                )
                calls = []
                toolbox = SimpleNamespace(dispatch=lambda *a: calls.append(a))
                for _ in range(3):
                    evaluation = book.evaluate()
                    book.execute_due_action(evaluation, toolbox, allow_execute=True)
                self.assertEqual(calls, [])
                self.assertEqual(book.evaluate()["decision"], "localized_anomaly")

    def test_fact_changes_after_evaluation_are_checked_before_prepare(self):
        with tempfile.TemporaryDirectory() as tmp:
            facts = {"power": 1000}
            store = ConversationStore(Path(tmp) / "state.sqlite3")
            book = ApplicationPlanBook(store, "fleet_operations", lambda: facts)
            book.create(
                {
                    "plan_id": "p",
                    "title": "Plan",
                    "objective": "Test",
                    "reason": "test",
                    "nodes": [
                        {
                            "node_id": "move",
                            "title": "Move",
                            "objective": "Requires power",
                            "expectations": [
                                {"fact": "/power", "operator": "gte", "value": 1000}
                            ],
                            "action": {
                                "action_id": "a",
                                "prepare_tool": "prepare_move",
                                "execute_tool": "execute_move",
                            },
                        }
                    ],
                }
            )
            evaluation = book.evaluate()
            facts["power"] = 500
            calls = []
            result = book.execute_due_action(
                evaluation,
                SimpleNamespace(dispatch=lambda *a: calls.append(a)),
                allow_execute=True,
            )
            self.assertFalse(result["executed"])
            self.assertFalse(calls)

    def test_pending_design_and_template_are_not_completed_workflows(self):
        for flag in (
            "awaiting_fresh_save_design_id",
            "awaiting_fresh_save_template_id",
        ):
            self.assertTrue(_execution_is_provisional({"success": True, flag: True}))

    def test_oversized_latest_cancellation_is_explicit_overflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = ConversationStore(Path(tmp) / "state.sqlite3")
            store.append("user", "Build a mining district on planet 7.")
            store.append("assistant", "I will prepare it.")
            store.append("user", "Cancel that build. " + ("撤销建设。" * 1800))
            endpoint = ModelEndpoint(
                endpoint_id="offline",
                model="test",
                model_transport="openai_sdk",
                provider="chat_completions_compatible",
                base_url="https://offline.example.test/v1",
                auth_mode="none",
                supports_reasoning=False,
                supports_tools=True,
                model_context_window_tokens=4096,
                max_output_tokens=512,
                priority=0,
                enabled=True,
            )
            with self.assertRaises(ContextBudgetExceeded):
                build_context_messages(
                    store,
                    {},
                    endpoint=endpoint,
                    request_options={},
                    system_prompt="You manage this empire.",
                    tool_schemas=[],
                    completion_fn=lambda *a, **k: {"content": "summary"},
                )


if __name__ == "__main__":
    unittest.main()
