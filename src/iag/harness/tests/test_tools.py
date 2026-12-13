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
    SandboxQueryError,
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

    def test_tool_schema_budget_preserves_discovery_and_loaded_read_scope(self) -> None:
        class ScopedProvider(Provider):
            def catalog(self, **kwargs):
                return [*super().catalog(**kwargs), ToolDefinition(
                    name="resources", description="Read resources", domain="economy", read_only=True,
                    tags=["observation_detail"],
                )]

        provider = ScopedProvider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY, max_tool_schemas=1)
        core = ["search_tools", "load_tools", "run_readonly_query"]

        def names():
            return [schema["function"]["name"] for schema in session.schemas()]

        self.assertEqual(names(), [*core, "resources"])
        session.handle("load_tools", {"names": ["planets"]})
        self.assertEqual(names(), [*core, "planets"])
        session.handle("run_readonly_query", {"tools": ["resources"],
                       "code": 'result = call_tool("resources", {})'})
        self.assertEqual(provider.calls[-1][0], "resources")
        self.assertNotIn("build_on_planet", names())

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

    def test_write_contract_discovery_never_grants_callable_writes(self) -> None:
        provider = Provider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY)
        result = session.handle("search_tools", {"query": "building"})
        self.assertEqual(result["count"], 1)
        action = result["tools"][0]
        self.assertEqual(action["action_type"], "build_on_planet")
        self.assertEqual(action["use"], "structured_plan_only")
        self.assertFalse(action["read_only"])
        self.assertIn("arguments_schema", action)
        self.assertEqual(session.handle("search_tools", {"query": "fleets"})["count"], 0)
        loaded = session.handle("load_tools", {"names": ["planets", "build_on_planet"]})
        self.assertEqual(loaded["loaded"], ["planets"])
        self.assertEqual(loaded["plan_actions"][0]["action_type"], "build_on_planet")
        with self.assertRaises(ToolRegistryError):
            session.handle("build_on_planet", {})
        self.assertNotIn("build_on_planet", [s["function"]["name"] for s in session.schemas()])
        self.assertEqual(provider.calls, [])

    def test_monty_keyword_and_argument_object_calls_share_readonly_boundary(self) -> None:
        provider = Provider()
        sandbox = MontyReadOnlySandbox(LazyToolRegistry(provider), timeout_seconds=2.0)
        for expression in ("planets(action_type='fixture', offset=0)",
                           "planets({'action_type':'fixture'}, offset=0)",
                           "planets(arguments={'action_type':'fixture', 'offset':0})"):
            result = sandbox.execute(session_id="s", country_id="c", role=AgentRole.ECONOMY,
                                     code="result = " + expression, tool_names=["planets"])
            self.assertEqual(result.tools_used, ["planets"])
            self.assertEqual(provider.calls[-1], ("planets", {"action_type": "fixture", "offset": 0}))
        with self.assertRaisesRegex(SandboxQueryError, "Duplicate query argument"):
            sandbox.execute(session_id="s", country_id="c", role=AgentRole.ECONOMY,
                            code="result = planets({'offset': 1}, offset=2)", tool_names=["planets"])
        with self.assertRaises(ToolRegistryError):
            sandbox.execute(session_id="s", country_id="c", role=AgentRole.ECONOMY,
                            code="result = build_on_planet()", tool_names=["build_on_planet"])
        self.assertEqual(len(provider.calls), 3)

    def test_plan_only_query_error_does_not_request_an_impossible_load(self) -> None:
        provider = Provider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY)
        for load_first in (False, True):
            if load_first:
                loaded = session.handle("load_tools", {"names": ["planets", "build_on_planet"]})
                self.assertEqual(loaded["loaded"], ["planets"])
            for name, arguments in (
                ("build_on_planet", {}),
                ("run_readonly_query", {"tools": ["planets", "build_on_planet"],
                                       "code": "result = build_on_planet()"}),
            ):
                with self.assertRaisesRegex(ToolRegistryError, "structured-plan-only") as caught:
                    session.handle(name, arguments)
                self.assertIn("metadata, not callable access", str(caught.exception))
                self.assertNotIn("Call load_tools", str(caught.exception))
            self.assertNotIn("build_on_planet", session.loaded)
            self.assertEqual(provider.calls, [])

    def test_unloaded_query_feedback_checks_scope_and_unknown_names_first(self) -> None:
        provider = Provider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY)
        for name, expected in (("fleets", "unavailable"), ("invented", "unavailable")):
            for call, arguments in ((name, {}), ("run_readonly_query", {"tools": [name]})):
                with self.assertRaisesRegex(ToolRegistryError, expected):
                    session.handle(call, arguments)
        with self.assertRaisesRegex(ToolRegistryError, "Call load_tools"):
            session.handle("run_readonly_query", {"tools": ["planets"]})
        self.assertEqual(provider.calls, [])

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

    def test_namespaced_query_templates_and_feedback_preserve_exact_scope(self) -> None:
        class NamespacedProvider(Provider):
            def catalog(self, **_: Any) -> list[ToolDefinition]:
                return [ToolDefinition(name=name, description="Inspect current instances",
                                       domain=domain, read_only=True,
                                       parameters={"type": "object", "required": ["action_type"]})
                        for name, domain in (("economy__inspect", "economy"),
                                             ("military__inspect", "military"))]

        provider = NamespacedProvider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY,
                                   query_timeout_seconds=2.0)
        with self.assertRaisesRegex(ToolRegistryError, "load_tools"):
            session.handle("run_readonly_query", {"code": "inspect()", "tools": ["economy__inspect"]})
        loaded = session.handle("load_tools", {"names": ["economy__inspect"]})
        template = loaded["query_interface"]["templates"][0]
        self.assertEqual(template["tools"], ["economy__inspect"])
        self.assertEqual(template["required_arguments"], ["action_type"])
        failed = session.handle("run_readonly_query", {
            "code": "inspect(action_type='fixture')", "tools": ["economy__inspect"]})
        self.assertFalse(failed["success"])
        self.assertEqual(failed["completed_read_evidence"], [])
        self.assertIn('Exact loaded callback names (do not strip prefixes): ["economy__inspect"]', failed["error"])
        self.assertIn("result = call_tool", failed["error"])
        self.assertNotIn("military__inspect", failed["error"])
        self.assertEqual(provider.calls, [])
        result = session.handle("run_readonly_query", {
            "code": template["code"], "tools": template["tools"],
            "inputs": {"arguments": {"action_type": "fixture"}},
        })
        self.assertTrue(result["success"])
        self.assertEqual(provider.calls, [("economy__inspect", {"action_type": "fixture"})])
        with self.assertRaises(ToolRegistryError):
            session.handle("load_tools", {"names": ["military__inspect"]})
        self.assertEqual(len(provider.calls), 1)

    def test_missing_result_feedback_does_not_repeat_completed_reads(self) -> None:
        provider = Provider()
        sandbox = MontyReadOnlySandbox(LazyToolRegistry(provider), timeout_seconds=2.0)
        with self.assertRaises(SandboxQueryError) as failed:
            sandbox.execute(session_id="s", country_id="c", role=AgentRole.ECONOMY,
                            code="planets()", tool_names=["planets"])
        self.assertIn("output variable must be named result", str(failed.exception))
        self.assertIn('completed read callbacks before this error: ["planets"]', str(failed.exception))
        self.assertEqual(provider.calls, [("planets", {})])

    def test_output_failure_preserves_real_current_page_without_retry(self) -> None:
        class LargeProvider(Provider):
            def invoke(self, **kwargs: Any) -> dict[str, Any]:
                super().invoke(**kwargs)
                return {"instances": [{"instance_id": "a" * 32, "action_type": "fixture",
                                       "parameters": {"planet": 7}}],
                        "domain_complete": False, "next_offset": 16, "continuation": "b" * 32,
                        "raw_diagnostic": "x" * 20000}

        provider = LargeProvider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY,
                                   query_timeout_seconds=2.0)
        session.handle("load_tools", {"names": ["planets"]})
        failed = session.handle("run_readonly_query", {"code": "result = planets()", "tools": ["planets"]})
        self.assertFalse(failed["success"])
        self.assertFalse(failed["query_completed"])
        self.assertFalse(failed["automatic_retry"])
        self.assertFalse(failed["evidence_truncated"])
        evidence = failed["completed_read_evidence"][0]
        self.assertEqual(evidence["evidence_kind"], "actual_read_only_tool_result")
        self.assertEqual(evidence["result"]["instances"][0]["instance_id"], "a" * 32)
        self.assertFalse(evidence["result"]["domain_complete"])
        self.assertEqual(evidence["result"]["next_offset"], 16)
        self.assertNotIn("raw_diagnostic", evidence["result"])
        self.assertEqual(provider.calls, [("planets", {})])
        self.assertLess(len(json.dumps(failed["completed_read_evidence"])), 16000)
        unrelated = session.handle("run_readonly_query", {"code": "missing()", "tools": ["planets"]})
        self.assertEqual(unrelated["completed_read_evidence"], [])
        self.assertEqual(len(provider.calls), 1)

    def test_failed_query_evidence_remains_bounded_and_explicitly_partial(self) -> None:
        class LargeParameters(Provider):
            def invoke(self, **kwargs: Any) -> dict[str, Any]:
                super().invoke(**kwargs)
                return {"instances": [{"instance_id": "a" * 32, "parameters": {"text": "x" * 20000}}]}

        provider = LargeParameters()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s", country_id="c",
                                   role=AgentRole.ECONOMY, query_timeout_seconds=2.0)
        session.handle("load_tools", {"names": ["planets"]})
        failed = session.handle("run_readonly_query", {"code": "result = planets()", "tools": ["planets"]})
        self.assertFalse(failed["success"])
        self.assertTrue(failed["evidence_truncated"])
        self.assertEqual(failed["completed_read_evidence"], [])
        self.assertEqual(provider.calls, [("planets", {})])


if __name__ == "__main__":
    unittest.main()
