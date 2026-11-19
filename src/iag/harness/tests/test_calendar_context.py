from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from iag.harness.calendar import GameDate
from iag.harness.context import (
    ContextAssembler,
    ObservationContextEngine,
    normalize_observation,
)
from iag.harness.contracts import AgentRole
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import observation


class GameDateTests(unittest.TestCase):
    def test_360_day_arithmetic_and_month_end(self) -> None:
        start = GameDate.parse("2200.01.30")
        self.assertEqual(str(start.add_days(1)), "2200.02.01")
        self.assertEqual(str(start.add_months(12)), "2201.01.30")
        self.assertEqual(str(GameDate.parse("2200.02.02").end_of_month()), "2200.02.30")
        self.assertEqual(start.days_until("2200.02.01"), 1)


class ContextTests(unittest.TestCase):
    def test_delta_preserves_zero_null_and_deletion(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = HarnessStore(Path(temporary) / "harness.sqlite3")
            engine = ObservationContextEngine(store)
            first = observation(
                domains={"economy": {"stockpile": 12, "queue": {"a": 1}, "zero": 1}}
            )
            engine.observe(first)
            second = observation(
                game_date="2200.01.02",
                revision=2,
                snapshot_id="snapshot-2-is-provenance-only",
                domains={
                    "economy": {
                        "stockpile": 0,
                        "queue": {},
                        "zero": 0,
                        "new_null": None,
                    }
                },
            )
            result = engine.observe(second)
            self.assertFalse(result.stale_context_invalidated)
            changes = {item.path: item for item in result.changes}
            self.assertEqual(changes["/domains/economy/stockpile"].after, 0)
            self.assertEqual(changes["/domains/economy/zero"].after, 0)
            self.assertEqual(changes["/domains/economy/queue/a"].kind, "removed")
            self.assertTrue(changes["/domains/economy/new_null"].after_present)
            self.assertIsNone(changes["/domains/economy/new_null"].after)

    def test_reload_generation_invalidates_but_snapshot_hash_does_not(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = HarnessStore(Path(temporary) / "harness.sqlite3")
            engine = ObservationContextEngine(store)
            engine.observe(observation(snapshot_id="save-1"))
            same_session = engine.observe(
                observation(
                    game_date="2200.01.02",
                    revision=2,
                    snapshot_id="save-2",
                )
            )
            self.assertFalse(same_session.stale_context_invalidated)
            raw = normalize_observation(
                {
                    **observation(game_date="2200.01.03", revision=3).model_dump(),
                    "reload_generation": "reload-2",
                }
            )
            reloaded = engine.observe(raw)
            self.assertTrue(reloaded.stale_context_invalidated)
            self.assertIn("reload_generation_changed", reloaded.invalidation_reason)

    def test_seven_layers_use_editable_role_prompt(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            store = HarnessStore(Path(temporary) / "harness.sqlite3")
            engine = ObservationContextEngine(store)
            obs = observation()
            baseline = engine.observe(obs)
            built = ContextAssembler().build(
                role=AgentRole.DIPLOMACY,
                system_prompt="CUSTOM DIPLOMACY PROMPT",
                observation=obs,
                baseline=baseline,
                directive="Make an ally",
                compressed_history="Earlier context",
                tools=[],
            )
            self.assertEqual([layer.order for layer in built.layers], list(range(1, 8)))
            self.assertTrue(built.layers[0].content.startswith("CUSTOM DIPLOMACY PROMPT\n\n"))
            self.assertIn("Human Operator directive is the task", built.layers[0].content)
            self.assertIn("baseline", built.layers[-1].content)
            self.assertIn("changes_since_baseline", built.layers[-1].content)
            current = json.loads(built.layers[-1].content)
            self.assertNotIn("observation", current)
            self.assertIn("baseline", current)
            self.assertIn("political_commitments", built.layers[1].content)
            self.assertEqual(len(built.messages), 7)

    def test_platform_visible_mapping_keeps_string_visibility_and_integer_country(self) -> None:
        raw = {
            "session_id": "campaign",
            "country_id": 7,
            "game_date": "2200.01.01",
            "revision": 9,
            "timeline": "timeline-a",
            "snapshot_id": "sha256-value",
            "domains": {"economy": {"stockpile": 0}},
            "visibility": "owned_country_and_observed_contacts",
            "errors": {"military": "not available"},
        }
        value = normalize_observation(raw, session_id="campaign", country_id="7")
        self.assertEqual(
            value.visibility,
            "owned_country_and_observed_contacts",
        )
        self.assertEqual(value.state["country_id"], 7)
        self.assertEqual(value.world_id, "timeline-a")
        self.assertEqual(value.session_epoch, "timeline-a")


if __name__ == "__main__":
    unittest.main()
