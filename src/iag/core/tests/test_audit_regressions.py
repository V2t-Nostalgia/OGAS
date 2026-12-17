"""Regression examples for audit F1/F2/F4; all transports remain offline."""

import tempfile
import unittest
from pathlib import Path

from iag.core.context_window import build_context_messages, ContextBudgetExceeded
from iag.core.conversation_store import ConversationStore
from iag.infrastructure.llm.model_pool import ModelEndpoint


class AuditRegressionTests(unittest.TestCase):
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
