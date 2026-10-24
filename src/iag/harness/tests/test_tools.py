from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from iag.harness.contracts import AgentRole, ModelRoleConfig, ToolDefinition
from iag.harness.planner import RoleModelInvoker
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import endpoint, observation
from iag.harness.tools import (
    LazyToolRegistry,
    ModelToolSession,
    MontyReadOnlySandbox,
    ToolRegistryError,
)


class Provider:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def catalog(self, **_: Any) -> list[ToolDefinition]:
        return [
            ToolDefinition(
                name="planets",
                description="Read visible planets",
                domain="economy",
                read_only=True,
            ),
            ToolDefinition(
                name="build_on_planet",
                description="Write a building",
                domain="economy",
                read_only=False,
            ),
            ToolDefinition(
                name="fleets",
                description="Read fleets",
                domain="military",
                read_only=True,
            ),
        ]

    def invoke(self, **kwargs: Any) -> dict[str, Any]:
        self.calls.append((str(kwargs["name"]), dict(kwargs["arguments"])))
        return {
            "items": [
                {"id": "planet-1", "stockpile": 0},
                {"id": "planet-2", "stockpile": 7},
            ]
        }


class ToolLoopTests(unittest.TestCase):
    def test_tick_refreshes_only_its_empire_catalog(self) -> None:
        class MutableProvider:
            def __init__(self) -> None:
                self.names = {"c1": "old-one", "c2": "old-two"}

            def catalog(
                self, *, session_id: str, country_id: str, **_: Any
            ) -> list[ToolDefinition]:
                del session_id
                return [
                    ToolDefinition(
                        name=self.names[country_id],
                        description="Native capability",
                        domain="general",
                        read_only=True,
                    )
                ]

            def invoke(self, **_: Any) -> dict[str, Any]:
                return {}

        provider = MutableProvider()
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                tool_provider=provider,
            )
            self.assertEqual(harness.registry.catalog("s", "c1")[0].name, "old-one")
            self.assertEqual(harness.registry.catalog("s", "c2")[0].name, "old-two")
            provider.names.update({"c1": "new-one", "c2": "new-two"})

            harness.tick(
                "s",
                "c1",
                observation(country_id="c1"),
                run_models=False,
            )
            self.assertEqual(harness.registry.catalog("s", "c1")[0].name, "new-one")
            self.assertEqual(harness.registry.catalog("s", "c2")[0].name, "old-two")

            harness.tick(
                "s",
                "c2",
                observation(country_id="c2"),
                run_models=False,
            )
            self.assertEqual(harness.registry.catalog("s", "c2")[0].name, "new-two")

    def test_search_load_query_roundtrip_uses_monty(self) -> None:
        provider = Provider()
        registry = LazyToolRegistry(provider)
        session = ModelToolSession(
            registry,
            session_id="s",
            country_id="c",
            role=AgentRole.ECONOMY,
            query_timeout_seconds=2.0,
        )
        turns = 0

        def completion(
            _endpoint: Any,
            messages: list[dict[str, Any]],
            **_kwargs: Any,
        ) -> dict[str, Any]:
            nonlocal turns
            turns += 1
            if turns == 1:
                return {
                    "role": "assistant",
                    "content": "",
                    "responses_output": [
                        {
                            "type": "reasoning",
                            "id": "opaque-test",
                            "summary": [],
                            "encrypted_content": "fixture",
                        }
                    ],
                    "anthropic_content": [
                        {"type": "redacted_thinking", "data": "fixture"}
                    ],
                    "tool_calls": [
                        {
                            "id": "search-1",
                            "type": "function",
                            "function": {
                                "name": "search_tools",
                                "arguments": json.dumps({"query": "planets"}),
                            },
                        }
                    ],
                }
            if turns == 2:
                self.assertIn("planets", messages[-1]["content"])
                self.assertEqual(
                    messages[-2]["responses_output"][0]["encrypted_content"], "fixture"
                )
                self.assertEqual(
                    messages[-2]["anthropic_content"][0]["data"], "fixture"
                )
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "load-1",
                            "type": "function",
                            "function": {
                                "name": "load_tools",
                                "arguments": json.dumps({"names": ["planets"]}),
                            },
                        }
                    ],
                }
            if turns == 3:
                return {
                    "role": "assistant",
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "query-1",
                            "type": "function",
                            "function": {
                                "name": "run_readonly_query",
                                "arguments": json.dumps(
                                    {
                                        "code": (
                                            "result = [p['id'] for p in "
                                            "planets()['items'] if p['stockpile'] == 0]"
                                        ),
                                        "tools": ["planets"],
                                    }
                                ),
                            },
                        }
                    ],
                }
            return {
                "role": "assistant",
                "content": json.dumps({"decision": "build", "planet": "planet-1"}),
            }

        invoker = RoleModelInvoker(completion)
        answer = invoker.invoke(
            ModelRoleConfig(endpoint=endpoint("economy")),
            [{"role": "user", "content": "Find an empty-capacity planet"}],
            role_name="economy",
            tool_session=session,
        )
        self.assertEqual(answer["planet"], "planet-1")
        self.assertEqual(provider.calls, [("planets", {})])
        self.assertIn("planets", session.query_tools_used)
        self.assertEqual(turns, 4)

    def test_role_scope_and_write_denial(self) -> None:
        registry = LazyToolRegistry(Provider())
        with self.assertRaises(ToolRegistryError):
            registry.resolve(
                session_id="s",
                country_id="c",
                role=AgentRole.ECONOMY,
                names=["fleets"],
            )
        with self.assertRaises(ToolRegistryError):
            registry.resolve(
                session_id="s",
                country_id="c",
                role=AgentRole.ECONOMY,
                names=["build_on_planet"],
            )

    def test_monty_keeps_values_and_enforces_output(self) -> None:
        sandbox = MontyReadOnlySandbox(LazyToolRegistry(None), timeout_seconds=2.0)
        result = sandbox.execute(
            session_id="s",
            country_id="c",
            role=AgentRole.ECONOMY,
            code="result = [v for v in values if v >= 0]",
            inputs={"values": [0, 1, -1]},
        )
        self.assertEqual(result.result, [0, 1])


if __name__ == "__main__":
    unittest.main()
