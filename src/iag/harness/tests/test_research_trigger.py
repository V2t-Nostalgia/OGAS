from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from iag.harness import SubmissionReceipt
from iag.harness.research import deterministic_research_plan, select_research
from iag.harness.runtime import AgentHarness
from iag.harness.tests._fixtures import full_config, observation
from iag.stellaris.state.research_profiles import extract_research_profile

RESEARCH_FIXTURE = r'''
date="2204.09.15"
player=
{
 { name="A" country=0 }
}
country=
{
 0=
 {
  tech_status=
  {
   technology="tech_known_1"
   level=1
   physics_queue=
   {
    {
     progress=100
     technology="tech_physics_current"
     date="2203.01.01"
    }
   }
   alternatives=
   {
    physics={ "tech_physics_other" }
    society={ "tech_society_best" }
    engineering={ "tech_engineering_best" }
   }
   auto_researching_physics=no
   auto_researching_society=no
   auto_researching_engineering=no
  }
 }
}
'''


class ResearchTests(unittest.TestCase):
    def test_actual_extracted_profile_selects_open_area_deterministically(self) -> None:
        profile = extract_research_profile(RESEARCH_FIXTURE)
        self.assertIn("fields", profile)
        self.assertEqual(
            profile["fields"]["physics"]["current"]["technology_id"],
            "tech_physics_current",
        )
        chosen = select_research(profile, ["engineering", "society"])
        self.assertEqual(chosen, ("tech_engineering_best", "engineering"))
        plan = deterministic_research_plan(
            {"domains": {"research": profile}},
            priorities=["engineering", "society"],
        )
        self.assertIsNotNone(plan)
        assert plan is not None
        self.assertEqual(plan.tasks[0].action.target_id, "tech_engineering_best")
        self.assertEqual(plan.role.value, "research")

    def test_research_submits_without_a_model(self) -> None:
        profile = extract_research_profile(RESEARCH_FIXTURE)
        with tempfile.TemporaryDirectory() as temporary:
            seen: list[Any] = []
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                submit_callback=lambda request: (
                    seen.append(request) or SubmissionReceipt(accepted=True)
                ),
            )
            obs = observation(domains={"research": profile})
            result = harness.tick("s", "c", obs, run_models=False)
            self.assertEqual(result.model_calls, 0)
            self.assertIn("research", result.planned_roles)
            self.assertEqual(seen[0].application_id, "research_strategy")


class DiplomacyTriggerTests(unittest.TestCase):
    def test_transient_failure_is_retryable_and_preserves_pending_actions(self) -> None:
        attempts = 0

        def completion(
            _endpoint: Any,
            _messages: list[dict[str, Any]],
            **_kwargs: Any,
        ) -> dict[str, Any]:
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise RuntimeError("temporary provider outage")
            return {
                "content": json.dumps(
                    {"decision": "accept", "reason": "ok", "actions": []}
                )
            }

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(),
                completion_fn=completion,
            )
            trigger = {
                "event_id": "retry-event",
                "event_chain_id": "retry-chain",
                "system_prompt": "prompt",
                "context": {"offer": "pact"},
                "output_contract": {"decision": "string"},
                "observation": observation(),
                "pending_actions": [{"action_type": "accept_treaty"}],
            }
            failed = harness.run_diplomacy_trigger("s", "c", trigger)
            self.assertFalse(failed["ok"])
            self.assertTrue(failed["retryable"])
            self.assertEqual(
                failed["pending_actions"],
                [{"action_type": "accept_treaty"}],
            )
            retried = harness.run_diplomacy_trigger("s", "c", trigger)
            self.assertTrue(retried["ok"])
            self.assertEqual(attempts, 2)
            cached = harness.run_diplomacy_trigger("s", "c", trigger)
            self.assertTrue(cached["already_processed"])
            self.assertEqual(attempts, 2)

    def test_exact_trigger_prompt_context_contract_and_idempotent_cache(self) -> None:
        prompts: list[str] = []

        def completion(
            endpoint: Any,
            messages: list[dict[str, Any]],
            **_kwargs: Any,
        ) -> dict[str, Any]:
            self.assertEqual(endpoint.model_id, "model-diplomacy")
            text = "\n".join(str(item.get("content", "")) for item in messages)
            prompts.append(text)
            return {
                "content": json.dumps(
                    {
                        "decision": "accept",
                        "reason": "The visible relationship is favorable.",
                        "actions": [{"action_type": "accept_treaty"}],
                    }
                )
            }

        with tempfile.TemporaryDirectory() as temporary:
            harness = AgentHarness(
                Path(temporary) / "harness.sqlite3",
                full_config(),
                completion_fn=completion,
            )
            harness.configure_empire(
                "s",
                "c",
                metadata_patch={
                    "political_context": {"commitments": ["trade_compact"]}
                },
            )
            trigger = {
                "event_id": "diplo-event-1",
                "event_chain_id": "diplo-chain-1",
                "system_prompt": "EXACT PLAYER-AUTHORED DIPLOMACY PROMPT",
                "context": {"offer": "research agreement"},
                "output_contract": {
                    "decision": "accept|reject",
                    "reason": "string",
                    "actions": [],
                },
                "message": "Consider the research agreement.",
                "observation": observation(
                    domains={"diplomacy": {"neighbor": {"relation": "friendly"}}}
                ),
            }
            first = harness.run_diplomacy_trigger("s", "c", trigger)
            second = harness.run_diplomacy_trigger("s", "c", trigger)
            self.assertTrue(first["ok"])
            self.assertEqual(first["response"]["decision"], "accept")
            self.assertTrue(second["already_processed"])
            self.assertEqual(len(prompts), 1)
            self.assertIn("EXACT PLAYER-AUTHORED DIPLOMACY PROMPT", prompts[0])
            self.assertIn("research agreement", prompts[0])
            self.assertIn("Consider the research agreement.", prompts[0])
            self.assertIn("trade_compact", prompts[0])


if __name__ == "__main__":
    unittest.main()
