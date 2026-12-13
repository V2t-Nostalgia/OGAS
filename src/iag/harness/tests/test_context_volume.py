"""Volume regression tests for long-interval department context assembly."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from iag.core.context_window import estimate_messages_tokens, estimate_text_tokens
from iag.harness.context import ContextAssembler, ObservationContextEngine
from iag.harness.contracts import AgentRole
from iag.harness.storage import HarnessStore
from iag.harness.tests._fixtures import observation


def _churned_domains(step: int, planets: int = 2) -> dict:
    """Per-step numeric churn plus a key space that grows with elapsed steps.

    Models what a longer interval does in a real game: more planet/employment
    values drift and more distinct entities (leaders, jobs, constructions)
    appear or change, so the diff volume scales with the interval.
    """
    return {
        "economy": {
            "growth": {f"item_{index}": {"value": index + step} for index in range(step)},
            "planets": [
                {
                    "metrics": {
                        "amenities": 10 + step,
                        "active_jobs": [
                            {"employed_raw": 100 + step * 7, "workforce_raw": 120 + step * 5},
                            {"employed_raw": 80 + step * 3, "workforce_raw": 90 + step},
                        ],
                        "crime": 5 + step,
                    },
                    "construction": {"pending_items": [{"progress": float(step * 3)}]},
                }
                for _ in range(planets)
            ],
            "leader_roster": {
                "leaders": [
                    {"experience": 500 + step * 11, "assignment": {"object_id": 1000 + step}},
                    {"experience": 300 + step * 13, "assignment": {"object_id": 2000 + step}},
                ]
            },
            "country": {"monthly_balance": {"energy": 40.0 + step, "minerals": 20.0 + step}},
        }
    }


def _engine(tmpdir: str) -> ObservationContextEngine:
    return ObservationContextEngine(HarnessStore(Path(tmpdir) / "harness.sqlite3"))


def _assemble(engine: ObservationContextEngine, obs, role: AgentRole = AgentRole.ECONOMY):
    baseline = engine.observe(obs)
    return baseline, ContextAssembler().build(
        role=role,
        system_prompt="test prompt",
        observation=obs,
        baseline=baseline,
        directive="operator direction",
        compressed_history="",
        tools=[],
    )


def _layer7(built) -> dict:
    return json.loads(built.layers[-1].content)


def _entry_shape(entry: dict) -> dict:
    return {field: entry[field] for field in
            ("path", "kind", "before_present", "before", "after_present", "after")}


class DeltaDeduplicationTests(unittest.TestCase):
    def test_byte_identical_overlap_is_shown_once_with_count(self) -> None:
        """First review after a long interval: recent == cumulative entries.

        Mirrors the edition-r04 240-day failure shape where 96% of both delta
        lists were byte-identical copies.
        """
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0)))
            long_after = observation(game_date="2200.09.01", revision=9, snapshot_id="snap-9",
                                     domains=_churned_domains(8))
            baseline, built = _assemble(engine, long_after)
            layer7 = _layer7(built)
            self.assertGreater(len(baseline.changes), 5)
            self.assertEqual(len(baseline.changes), len(baseline.recent_changes))
            marker = layer7.get("recent_overlap_omitted_from_changes_since_baseline")
            self.assertEqual(marker, len(baseline.recent_changes))
            self.assertEqual(layer7["changes_since_baseline"], [])
            self.assertEqual(len(layer7["recent_changes"]), len(baseline.recent_changes))
            self.assertIn("shown only in recent_changes", layer7["delta_semantics"])

    def test_divergent_windows_keep_both_lists(self) -> None:
        """After intermediate observations the windows diverge: nothing may be dropped."""
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0)))
            engine.observe(observation(game_date="2200.01.15", revision=2, snapshot_id="snap-2",
                                       domains=_churned_domains(2)))
            latest = observation(game_date="2200.02.01", revision=3, snapshot_id="snap-3",
                                 domains=_churned_domains(3))
            baseline, built = _assemble(engine, latest)
            layer7 = _layer7(built)
            # Keys first appearing inside the recent window are byte-identical in both
            # lists and belong to the dedup overlap; everything divergent is kept.
            overlap = layer7.get("recent_overlap_omitted_from_changes_since_baseline", 0)
            self.assertEqual(len(layer7["changes_since_baseline"]) + overlap, len(baseline.changes))
            self.assertLess(overlap, len(baseline.changes))
            self.assertEqual(len(layer7["recent_changes"]), len(baseline.recent_changes))

    def test_short_interval_output_is_byte_identical_without_overlap(self) -> None:
        """Divergent short-interval windows serialize exactly as before the dedup change."""
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains={"economy": {"stockpile": 12, "other": 1}}))
            engine.observe(observation(game_date="2200.01.02", revision=2, snapshot_id="snap-2",
                                       domains={"economy": {"stockpile": 13, "other": 1}}))
            latest = observation(game_date="2200.01.03", revision=3, snapshot_id="snap-3",
                                 domains={"economy": {"stockpile": 14, "other": 1}})
            baseline, built = _assemble(engine, latest)
            layer7 = _layer7(built)
            self.assertNotIn("recent_overlap_omitted_from_changes_since_baseline", layer7)
            cumulative = [{"path": "/domains/economy/stockpile", "kind": "changed",
                           "before_present": True, "before": 12, "after_present": True, "after": 14}]
            recent = [{"path": "/domains/economy/stockpile", "kind": "changed",
                       "before_present": True, "before": 13, "after_present": True, "after": 14}]
            for key, expected in (("changes_since_baseline", cumulative), ("recent_changes", recent)):
                entries = [
                    _entry_shape(entry) for entry in layer7[key]
                    if entry["path"] == "/domains/economy/stockpile"
                ]
                self.assertEqual(entries, expected, key)


class VolumeRebaseTests(unittest.TestCase):
    def test_small_deltas_do_not_rebase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains={"economy": {"stockpile": 12}}))
            result = engine.observe(observation(game_date="2200.01.02", revision=2,
                                                snapshot_id="snap-2",
                                                domains={"economy": {"stockpile": 20}}))
            paths = {item.path for item in result.changes}
            self.assertIn("/domains/economy/stockpile", paths)
            self.assertNotIn("volume_baseline_rebase", result.invalidation_reason or "")
            self.assertFalse(result.full_snapshot_required)

    def test_large_cumulative_delta_triggers_volume_rebase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0, planets=40)))
            big = observation(game_date="2200.09.01", revision=9, snapshot_id="snap-9",
                              domains=_churned_domains(30, planets=40))
            result = engine.observe(big)
            self.assertTrue(result.full_snapshot_required)
            self.assertIn("volume_baseline_rebase", result.invalidation_reason or "")
            self.assertEqual(result.changes, [])
            self.assertEqual(result.recent_changes, [])

    def test_threshold_is_configurable_per_observe_call(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0, planets=40)))
            big = observation(game_date="2200.09.01", revision=9, snapshot_id="snap-9",
                              domains=_churned_domains(30, planets=40))
            relaxed = engine.observe(big, rebase_max_delta_chars=10_000_000)
            self.assertNotIn("volume_baseline_rebase", relaxed.invalidation_reason or "")
            self.assertNotEqual(relaxed.changes, [])

    def test_count_based_rebase_still_applies(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = ObservationContextEngine(
                HarnessStore(Path(temporary) / "harness.sqlite3"), rebase_every=2
            )
            engine.observe(observation(domains={"economy": {"stockpile": 1}}))
            result = engine.observe(observation(game_date="2200.01.02", revision=2,
                                                snapshot_id="snap-2",
                                                domains={"economy": {"stockpile": 2}}))
            self.assertTrue(result.full_snapshot_required)
            self.assertIn("scheduled_baseline_rebase", result.invalidation_reason or "")

    def test_delta_volume_is_bounded_under_increasing_intervals(self) -> None:
        """Churn scaling with the interval must not grow embedded deltas without bound."""
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0, planets=10)))
            embedded = []
            saw_volume_rebase = False
            for step in (10, 30, 60, 120, 240, 480):
                obs = observation(
                    game_date="2200.01.01",
                    revision=step + 1,
                    snapshot_id=f"snap-{step}",
                    domains=_churned_domains(step, planets=10),
                )
                baseline = engine.observe(obs)
                if baseline.invalidation_reason and "volume_baseline_rebase" in baseline.invalidation_reason:
                    saw_volume_rebase = True
                built = ContextAssembler().build(
                    role=AgentRole.ECONOMY, system_prompt="t", observation=obs,
                    baseline=baseline, directive="d", compressed_history="", tools=[],
                )
                layer7 = _layer7(built)
                volume = (
                    len(json.dumps(layer7["changes_since_baseline"], ensure_ascii=False))
                    + len(json.dumps(layer7["recent_changes"], ensure_ascii=False))
                )
                embedded.append((step, volume))
            volumes = [volume for _, volume in embedded]
            self.assertTrue(saw_volume_rebase, f"no volume rebase in series {embedded}")
            # Deltas reset at each volume rebase, so the tail does not track the interval.
            self.assertLessEqual(max(volumes[2:]), volumes[2] * 4, f"unbounded growth: {embedded}")
            self.assertLessEqual(volumes[-1], 120_000, f"final volume too large: {embedded}")


class RebaseNoteTests(unittest.TestCase):
    def _build(self, engine, obs):
        baseline = engine.observe(obs)
        built = ContextAssembler().build(
            role=AgentRole.ECONOMY, system_prompt="t", observation=obs,
            baseline=baseline, directive="d", compressed_history="", tools=[],
        )
        return baseline, _layer7(built)

    def test_volume_rebase_carries_structured_note_with_correct_count(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            base = observation(domains=_churned_domains(0, planets=40))
            engine.observe(base)
            big = observation(game_date="2200.09.01", revision=9, snapshot_id="snap-9",
                              domains=_churned_domains(30, planets=40))
            baseline, layer7 = self._build(engine, big)
            note = layer7.get("baseline_rebase")
            self.assertIsNotNone(note)
            self.assertIn("volume_baseline_rebase", note["reasons"])
            self.assertEqual(note["previous_baseline_game_date"], "2200.01.01")
            from iag.harness.context import state_changes
            probe = state_changes(base.state, big.state)
            self.assertGreater(len(probe), 0)
            self.assertEqual(note["omitted_cumulative_entries"], len(probe))
            self.assertIn("omitted for volume", layer7["delta_semantics"])
            self.assertIn("do not mean nothing changed", layer7["delta_semantics"])

    def test_note_disappears_on_next_observation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0, planets=3)))
            big = observation(game_date="2200.09.01", revision=9, snapshot_id="snap-9",
                              domains=_churned_domains(500, planets=3))
            _, layer7 = self._build(engine, big)
            self.assertIn("baseline_rebase", layer7)
            followup = observation(game_date="2200.10.01", revision=10, snapshot_id="snap-10",
                                   domains=_churned_domains(500, planets=3))
            _, layer7_next = self._build(engine, followup)
            self.assertNotIn("baseline_rebase", layer7_next)
            self.assertNotIn("omitted for volume", layer7_next["delta_semantics"])

    def test_count_based_rebase_carries_note(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = ObservationContextEngine(
                HarnessStore(Path(temporary) / "harness.sqlite3"), rebase_every=2
            )
            engine.observe(observation(domains={"economy": {"stockpile": 1}}))
            obs = observation(game_date="2200.01.02", revision=2, snapshot_id="snap-2",
                              domains={"economy": {"stockpile": 2}})
            baseline, layer7 = self._build(engine, obs)
            note = layer7.get("baseline_rebase")
            self.assertIsNotNone(note)
            self.assertEqual(note["reasons"], ["scheduled_baseline_rebase"])
            self.assertEqual(note["previous_baseline_game_date"], "2200.01.01")
            self.assertGreaterEqual(note["omitted_cumulative_entries"], 1)

    def test_no_note_without_rebase(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains={"economy": {"stockpile": 12}}))
            obs = observation(game_date="2200.01.02", revision=2, snapshot_id="snap-2",
                              domains={"economy": {"stockpile": 20}})
            baseline, layer7 = self._build(engine, obs)
            self.assertNotIn("baseline_rebase", layer7)
            self.assertIsNone(baseline.rebase_note)

    def test_no_note_on_first_observe_or_real_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            first = observation(domains={"economy": {"stockpile": 12}})
            baseline, layer7 = self._build(engine, first)
            self.assertNotIn("baseline_rebase", layer7)
            rewound = observation(game_date="2200.01.02", revision=2, snapshot_id="snap-2",
                                  timeline="timeline-other",
                                  domains={"economy": {"stockpile": 12}})
            baseline2, layer7_2 = self._build(engine, rewound)
            self.assertTrue(baseline2.stale_context_invalidated)
            self.assertNotIn("baseline_rebase", layer7_2)


class BudgetHeadroomRegressionTests(unittest.TestCase):
    def test_deduped_long_interval_input_fits_discovery_rounds(self) -> None:
        """Distilled regression for the edition-r04 240-day failure shape.

        With byte-identical overlap shown once, the first-request cost must fit
        at least two discovery rounds under the default 150k token budget and a
        16k output reserve (before dedup the real input forced final-only on
        round one: 2x cost already exceeded the budget with zero reserve).
        """
        with tempfile.TemporaryDirectory() as temporary:
            engine = _engine(temporary)
            engine.observe(observation(domains=_churned_domains(0, planets=13)))
            far = observation(game_date="2200.09.01", revision=22, snapshot_id="snap-22",
                              domains=_churned_domains(24, planets=13))
            baseline, built = _assemble(engine, far)
            layer7 = _layer7(built)
            self.assertIn("recent_overlap_omitted_from_changes_since_baseline", layer7)
            cost = estimate_messages_tokens(built.messages)
            rounds_available = 0
            probe = cost
            while 2 * (probe + 16_384) <= 150_000 and rounds_available < 4:
                rounds_available += 1
                probe += estimate_text_tokens("x" * 8_000)
            self.assertGreaterEqual(
                rounds_available, 2,
                f"only {rounds_available} discovery rounds fit; cost={cost}",
            )


if __name__ == "__main__":
    unittest.main()
