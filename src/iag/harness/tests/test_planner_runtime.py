from __future__ import annotations

import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from iag.harness.contracts import HarnessEvent, SubmissionReceipt
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation, PoliticalPlanTools


class PlanningCompletion:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, str]] = []

    def __call__(
        self,
        endpoint: Any,
        messages: list[dict[str, Any]],
        **kwargs: Any,
    ) -> dict[str, Any]:
        text = "\n".join(str(message.get("content", "")) for message in messages)
        self.calls.append(
            (
                endpoint.model_id,
                text,
                str(kwargs["request_options"]["reasoning_effort"]),
            )
        )
        if "independent HIMA proposer" in text:
            return {
                "content": json.dumps(
                    {
                        "expert_id": endpoint.model_id,
                        "assessment": "visible state reviewed",
                        "objectives": ["improve"],
                        "actions": [],
                        "reasoning_summary": "independent assessment",
                    }
                )
            }
        if "You are the responsible department." in text:
            return {
                "content": json.dumps(
                    {
                        "title": "Department plan",
                        **({"evidence_basis": []} if endpoint.model_id == "model-diplomacy" else {}),
                        "objective": "Complete one visible action",
                        "strategy_summary": "Act on the current observation.",
                        "tasks": [
                            {
                                "node_id": "task-1",
                                "title": "Build a lab",
                                "objective": "Build on the visible planet",
                                "action": {
                                    "action_type": "diplomacy_action" if endpoint.model_id == "model-diplomacy" else "build_building",
                                    "target_id": "planet-1",
                                    "arguments": ({"action": "mail_send", "payload": {"recipients": ["neighbor"], "content": "Discuss"}}
                                                  if endpoint.model_id == "model-diplomacy" else {"building": "building_lab_1"}),
                                    "priority": 60,
                                },
                                "due": "immediate",
                                "depends_on": [],
                            }
                        ],
                    }
                )
            }
        if "Form a concise department brief" in text:
            return {
                "content": json.dumps(
                    {
                        "domain": "economy",
                        "brief": "Build a lab.",
                        "priorities": ["research"],
                        "constraints": [],
                    }
                )
            }
        return {
            "content": json.dumps(
                {
                    "strategy_summary": "Develop inward carefully.",
                    "objectives": ["develop"],
                    "department_requests": {
                        "economy": "Build research capacity",
                        "diplomacy": "Keep neighbors friendly",
                        "military": "Protect borders",
                    },
                    "event_chain_direction": "",
                }
            )
        }


class PlannerRuntimeTests(unittest.TestCase):
    def test_native_rejection_cause_reaches_role_scoped_correction_context(self):
        completion = PlanningCompletion()
        reason = 'Lacking minerals 370; Scientific Method satisfied'
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(Path(temporary) / 'harness.sqlite3', full_config(),
                completion_fn=completion,
                submit_callback=lambda request: SubmissionReceipt(accepted=False,
                    error=reason, evidence={'outcome_tier': 'rejected_before_post',
                                           'native_rejection': {'reason': reason}}))
            def review(event_id, state):
                return harness.handle_event('s', 'c', HarnessEvent(event_id=event_id,
                    event_chain_id=event_id, kind='player_message',
                    payload={'role': 'economy', 'message': 'Review current evidence.'}), state)
            first = review('first', observation())
            self.assertEqual(first.errors, [])
            rows = harness.store.corrections('s', 'c', pending_only=True)
            self.assertTrue(rows)
            self.assertIn(reason, json.dumps(rows))
            start = len(completion.calls)
            second = review('second', observation(game_date='2200.01.02', revision=2))
            self.assertEqual(second.errors, [])
            evidence_calls = [text for _, text, _ in completion.calls[start:]
                if 'independent HIMA proposer' in text or 'You are the responsible department.' in text]
            self.assertEqual(len(evidence_calls), 1)
            self.assertTrue(all(reason in text for text in evidence_calls))

    def test_real_config_runs_separate_experts_and_low_reasoning(self) -> None:
        completion = PlanningCompletion()
        with tempfile.TemporaryDirectory() as temporary:
            seen: list[Any] = []
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(),
                completion_fn=completion,
                tool_provider=PoliticalPlanTools(),
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            harness.configure_empire(
                "s",
                "c",
                metadata_patch={
                    "political_context": {
                        "relations": [{"to_country_id": "neighbor", "state": "friendly"}],
                        "commitments": [{"commitment_id": "fixture", "text": "non_aggression_pact", "state": "active"}],
                    }
                },
            )
            result = harness.tick("s", "c", observation())
            self.assertFalse(result.errors, result.errors)
            self.assertEqual(result.planned_roles, ["supreme", "diplomacy"])
            self.assertEqual(result.model_calls, 2)
            expert_models = {
                call[0] for call in completion.calls if call[0].startswith("model-expert-")
            }
            self.assertEqual(
                expert_models,
                set(),
            )
            self.assertTrue(all(call[2] == "low" for call in completion.calls))
            self.assertTrue(
                all("non_aggression_pact" in call[1] for call in completion.calls)
            )
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0].application_id, "etc")

    def test_manual_player_message_runs_exact_requested_department(self) -> None:
        completion = PlanningCompletion()
        with tempfile.TemporaryDirectory() as temporary:
            seen: list[Any] = []
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(),
                completion_fn=completion,
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            message = "Only build the laboratory on planet 17."
            result = harness.handle_event(
                "s",
                "c",
                HarnessEvent(
                    event_id="chat-1",
                    event_chain_id="chat-1",
                    kind="player_message",
                    payload={"role": "economy", "message": message},
                ),
                observation(),
            )
            self.assertEqual(result.planned_roles, ["economy"])
            self.assertEqual(result.model_calls, 1)
            self.assertTrue(any(message in call[1] for call in completion.calls))
            self.assertFalse(any(call[0] == "model-supreme" for call in completion.calls))
            self.assertEqual(seen[0].application_id, "economy_governance")

    def test_missing_models_do_not_block_startup_or_inspection(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(Path(temporary) / "harness.sqlite3")
            harness.register_empire("s", "c")
            result = harness.tick("s", "c", observation(), run_models=False)
            self.assertEqual(result.errors, [])
            inspected = harness.inspect_empire("s", "c")
            self.assertIn("model_not_configured:supreme", inspected["config_setup_errors"])
            self.assertNotIn("hima_experts_not_configured", " ".join(inspected["config_setup_errors"]))

    def test_shared_runtime_keeps_two_empires_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(Path(temporary) / "harness.sqlite3")
            one = observation(
                session_id="s",
                country_id="c1",
                domains={"research": {"available": [{"key": "tech-one"}]}},
            )
            two = observation(
                session_id="s",
                country_id="c2",
                domains={"research": {"available": [{"key": "tech-two"}]}},
            )
            harness.tick("s", "c1", one, run_models=False)
            harness.tick("s", "c2", two, run_models=False)
            one_state = harness.inspect_empire("s", "c1")
            two_state = harness.inspect_empire("s", "c2")
            self.assertEqual(one_state["baseline"]["country_id"], "c1")
            self.assertEqual(two_state["baseline"]["country_id"], "c2")
            self.assertNotEqual(
                one_state["baseline"]["state"]["domains"]["research"],
                two_state["baseline"]["state"]["domains"]["research"],
            )

    def test_shared_runtime_has_no_empire_count_limit(self) -> None:
        countries = [f"country-{index}" for index in range(5)]
        submitted: list[str] = []
        submitted_lock = threading.Lock()

        def submit(request: Any) -> SubmissionReceipt:
            with submitted_lock:
                submitted.append(str(request.country_id))
            return SubmissionReceipt(accepted=True)

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                submit_callback=submit,
            )
            for index, country_id in enumerate(countries):
                harness.configure_empire(
                    "session",
                    country_id,
                    metadata_patch={
                        "governance_kind": "player" if index == 0 else "normal_ai",
                    },
                )

            def run(country_id: str) -> None:
                harness.tick(
                    "session",
                    country_id,
                    observation(
                        session_id="session",
                        country_id=country_id,
                        domains={
                            "research": {
                                "available": [{"key": f"tech-{country_id}"}]
                            }
                        },
                    ),
                    run_models=False,
                )

            with ThreadPoolExecutor(max_workers=len(countries)) as pool:
                list(pool.map(run, countries))

            self.assertEqual(submitted, [])
            for country_id in countries:
                inspected = harness.inspect_empire("session", country_id)
                self.assertEqual(inspected["baseline"]["country_id"], country_id)
                self.assertEqual(len(inspected["plans"]), 0)
                self.assertEqual(len(inspected["intents"]), 0)
                self.assertEqual(
                    inspected["empire"]["metadata"]["governance_kind"],
                    "player" if country_id == countries[0] else "normal_ai",
                )


if __name__ == "__main__":
    unittest.main()
