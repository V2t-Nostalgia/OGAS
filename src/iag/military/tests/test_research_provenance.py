from __future__ import annotations

import hashlib
import json
import unittest
from pathlib import Path

from iag.military.research import r1_allocation, r2_stability, r5_joint


class ResearchProvenanceTests(unittest.TestCase):
    def test_vendored_algorithms_import_and_run(self) -> None:
        fleets = (
            r1_allocation.Fleet("a", 10.0, "x"),
            r1_allocation.Fleet("b", 10.0, "y"),
        )
        tasks = (r1_allocation.Task("t", "y", 10.0, 1.0),)
        graph = {"x": ("y",), "y": ("x",)}
        plan = r1_allocation.greedy(fleets, tasks, graph)
        self.assertEqual(plan["b"], "t")
        self.assertGreater(
            r2_stability.integrate(0.0, 0.1, 2.0, r2_stability.EvidenceConfig("x")), 0.0
        )
        self.assertEqual(
            r5_joint.plan_tie_key({"b": "t", "a": None}), (("a", ""), ("b", "t"))
        )

    def test_manifest_hashes_match_local_evidence_when_present(self) -> None:
        root = Path(__file__).resolve().parents[4]
        manifest_path = (
            Path(__file__).resolve().parents[1] / "research" / "provenance.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for name, item in manifest["files"].items():
            included = Path(__file__).resolve().parents[1] / "research" / name
            self.assertEqual(
                hashlib.sha256(included.read_bytes().replace(b"\r\n", b"\n")).hexdigest(),
                item["vendored_sha256"],
            )
            source = root / item["source_path"]
            if source.exists():
                self.assertEqual(
                    hashlib.sha256(source.read_bytes()).hexdigest(),
                    item["source_sha256"],
                )


if __name__ == "__main__":
    unittest.main()
