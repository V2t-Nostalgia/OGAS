from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from iag.harness.context import (
    ContextAssembler,
    ObservationContextEngine,
    normalize_observation,
)
from iag.harness.contracts import AgentRole
from iag.harness.planner import PlanningOutcome
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation
from iag.harness.tests.test_tools import Provider
from iag.harness.tools import LazyToolRegistry, ModelToolSession


class ContextProvenanceTests(unittest.TestCase):
    def test_model_guidance_is_preserved_as_data_not_system_authority(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = AgentHarness(Path(directory) / "state.sqlite3")
            obs = observation()
            baseline = ObservationContextEngine(harness.store).observe(obs)
            guidance = {"author_role": "supreme", "evidence_kind": "model_recommendation",
                        "strategy_summary": "model-only-marker: wait for an unverified prerequisite"}
            built = ContextAssembler().build(
                role=AgentRole.ECONOMY, system_prompt="editable role responsibility", observation=obs,
                baseline=baseline, directive="operator-only-marker: inspect current legal options",
                compressed_history="history-only-marker: earlier model opinion", tools=[],
                model_guidance=guidance, metadata={"source": "metadata-only-marker"},
            )
            self.assertEqual([layer.order for layer in built.layers], list(range(1, 8)))
            self.assertEqual([m["role"] for m in built.messages],
                             ["system", "user", "system", "system", "user", "user", "user"])
            basic = json.loads(built.layers[1].content)
            self.assertEqual(basic["model_leader_guidance"], guidance)
            system_text = "\n".join(m["content"] for m in built.messages if m["role"] == "system")
            for marker in ("model-only-marker", "history-only-marker", "metadata-only-marker"):
                self.assertNotIn(marker, system_text)
            self.assertIn("operator-only-marker", built.messages[4]["content"])
            self.assertIn("history-only-marker", built.messages[5]["content"])
            self.assertIn("You may choose to defer a legal offer for strategic reasons", system_text)
            self.assertIn("exact parameters in the recorded state", system_text)
            self.assertIn("execution revalidates current state and permissions", system_text)
            self.assertIn("means unknown", system_text)
            self.assertIn("raw progress is not a percentage", system_text)

    def test_current_state_is_materialized_without_competing_full_baseline(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = AgentHarness(Path(directory) / "state.sqlite3")
            engine = ObservationContextEngine(harness.store)
            first = observation(game_date="2200.06.08", domains={
                "economy": {"energy": 472.38691, "removed": 1},
                "research": {"progress": 77.11536},
            })
            engine.observe(first)
            latest = observation(game_date="2200.08.08", revision=3, domains={
                "economy": {"energy": 581.69209, "zero": 0, "unknown": None},
                "research": {"progress": 102.8298},
            })
            baseline = engine.observe(latest)
            result = ContextAssembler().build(
                role=AgentRole.ECONOMY, system_prompt="test", observation=latest,
                baseline=baseline, directive="operator direction", compressed_history="",
                tools=[], model_guidance={"author_role": "supreme", "objectives": ["model goal"]},
            )
            current = json.loads(result.layers[-1].content)
            from iag.harness.economic_observation import research_projection
            self.assertEqual(current["current_state"], research_projection(latest.state))
            self.assertNotIn("semantics", latest.state["domains"]["research"])
            self.assertNotIn("state", current["baseline"])
            self.assertEqual(current["baseline"]["game_date"], "2200.06.08")
            self.assertTrue(current["baseline_state_retained_in_storage"])
            self.assertEqual(harness.store.baseline("s", "c")["state"], first.state)
            # Byte-identical overlap is shown once in recent_changes with a count marker;
            # without overlap the entry stays in changes_since_baseline.
            delta_paths = [c["path"] for c in current["changes_since_baseline"]]
            delta_paths += [c["path"] for c in current["recent_changes"]]
            self.assertIn("/domains/economy/removed", delta_paths)
            self.assertEqual(result.layers[4].content, "operator direction")
            self.assertEqual(json.loads(result.layers[1].content)["model_leader_guidance"]["objectives"], ["model goal"])

    def test_role_history_is_scoped_persistent_and_legacy_retained(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.sqlite3"
            harness = AgentHarness(path)
            harness.store.set_state("s", "c", harness.COMPRESSED_KEY, "Legacy unscoped claim")
            for role in (AgentRole.ECONOMY, AgentRole.MILITARY):
                harness._set_compressed_history("s", "c", role.value + " opinion",
                                                role=role, observation=observation())
            harness = AgentHarness(path)
            own = json.loads(harness._compressed_history("s", "c", AgentRole.ECONOMY))
            self.assertEqual(set(own["summaries_by_role"]), {"economy"})
            record = own["summaries_by_role"]["economy"]
            self.assertEqual(record["evidence_kind"], "model_opinion")
            self.assertEqual(record["snapshot_id"], "snapshot-1")
            self.assertEqual(record["game_date"], "2200.01.01")
            leader = json.loads(harness._compressed_history("s", "c", AgentRole.SUPREME))
            self.assertEqual(set(leader["summaries_by_role"]), {"economy", "military"})
            self.assertNotIn("Legacy unscoped claim", json.dumps(own))
            self.assertEqual(harness.store.get_state("s", "c", harness.COMPRESSED_KEY), "Legacy unscoped claim")
            self.assertEqual(json.loads(harness._compressed_history("s", "other"))["summaries_by_role"], {})
            harness._set_compressed_history("s", "c", "")
            self.assertEqual(json.loads(harness._compressed_history("s", "c"))["summaries_by_role"], {})
            self.assertEqual(harness.store.get_state("s", "c", harness.COMPRESSED_KEY), "Legacy unscoped claim")

    def test_leader_recommendations_never_replace_operator_directive(self):
        with tempfile.TemporaryDirectory() as directory:
            harness = AgentHarness(Path(directory) / "state.sqlite3", full_config(
                max_department_reviews_per_tick=3))
            harness.register_empire("s", "c", directive="Human objective")
            planner = Mock()
            planner.plan_leader.return_value = PlanningOutcome(leader_directive={
                "strategy_summary": "Model strategy", "objectives": ["Model objective"],
                "department_requests": {"economy": "Model recommendation"},
            })
            planner.plan_department.return_value = PlanningOutcome(no_action_reason="Model choice")
            with patch.object(harness, "_planner", return_value=planner):
                result = harness.tick("s", "c", observation())
            self.assertEqual(result.errors, [])
            self.assertEqual(len(planner.plan_department.call_args_list), 3)
            for call in planner.plan_department.call_args_list:
                self.assertEqual(call.kwargs["directive"], "Human objective")
                guidance = call.kwargs["model_guidance"]
                self.assertEqual(guidance["author_role"], "supreme")
                self.assertEqual(guidance["objectives"], ["Model objective"])
                self.assertEqual(guidance["game_date"], "2200.01.01")
            self.assertEqual(harness.inspect_empire("s", "c")["intents"], [])

    def test_computation_only_is_not_query_evidence(self):
        provider = Provider()
        session = ModelToolSession(LazyToolRegistry(provider), session_id="s",
                                   country_id="c", role=AgentRole.ECONOMY)
        literal = session.handle("run_readonly_query", {
            "code": "result = {'fleet_status': {'mobile': False}, 'assessment': 'verified'}", "tools": [],
        })
        self.assertTrue(literal["success"])
        self.assertEqual(literal["tools_used"], [])
        self.assertEqual(literal["provenance"]["kind"], "computation_only")
        self.assertEqual(provider.calls, [])
        session.handle("load_tools", {"names": ["planets"]})
        queried = session.handle("run_readonly_query", {"code": "result = planets()", "tools": ["planets"]})
        self.assertEqual(queried["provenance"]["kind"], "read_only_callbacks")
        self.assertEqual(queried["tools_used"], ["planets"])
        self.assertEqual(len(provider.calls), 1)

    def test_empty_error_map_does_not_create_empty_error(self):
        raw = observation().state | {"errors": {}}
        self.assertEqual(normalize_observation(raw).errors, [])
