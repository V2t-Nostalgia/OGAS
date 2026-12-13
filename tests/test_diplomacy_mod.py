from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from iag.version import semver


WORKTREE = Path(__file__).resolve().parents[1]
MOD = WORKTREE / "stellaris_mod"
SCRIPTS = (
    MOD / "common/casus_belli/00_ogas_diplomatic_dispute.txt",
    MOD / "common/war_goals/00_ogas_diplomatic_dispute.txt",
    MOD / "common/scripted_effects/ogas_diplomatic_dispute_effects.txt",
    MOD / "events/ogas_diplomatic_dispute_events.txt",
    MOD / "interface/ogas_diplomatic_dispute.gfx",
)
BRIDGE = (
    WORKTREE
    / "services/stellaris_native_runtime/tools/script_candidates/parser"
    / "bin/Debug/net9.0/CwtoolsBridge.dll"
)


class Node:
    def __init__(self, row: dict) -> None:
        self.key = row.get("key")
        self.value = row.get("value")
        self.children = tuple(Node(child) for child in row.get("children") or ())

    def one(self, key: str) -> "Node | None":
        matches = [child for child in self.children if child.key == key]
        return matches[0] if len(matches) == 1 else None

    def all(self, key: str) -> list["Node"]:
        return [child for child in self.children if child.key == key]

    def scalar(self, key: str) -> str | None:
        child = self.one(key)
        return child.value if child is not None else None

    def descendants(self):
        for child in self.children:
            yield child
            yield from child.descendants()


def parse_with_cwtools(paths: tuple[Path, ...]) -> dict[Path, tuple[Node, ...]]:
    process = subprocess.Popen(
        ["dotnet", str(BRIDGE)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    assert process.stdin is not None
    assert process.stdout is not None
    assert process.stderr is not None
    try:
        parsed: dict[Path, tuple[Node, ...]] = {}
        for path in paths:
            process.stdin.write(
                json.dumps(
                    {
                        "path": path.relative_to(WORKTREE).as_posix(),
                        "text": path.read_text(encoding="utf-8-sig"),
                    }
                )
                + "\n"
            )
            process.stdin.flush()
            line = process.stdout.readline()
            if not line:
                raise AssertionError(
                    f"CWTools bridge exited before {path}: "
                    f"{process.stderr.read()}"
                )
            row = json.loads(line)
            if not row.get("ok"):
                raise AssertionError(f"CWTools rejected {path}: {row.get('error')}")
            parsed[path] = tuple(Node(node) for node in row["entries"])
        return parsed
    finally:
        process.stdin.close()
        process.wait(timeout=10)
        if process.stdout:
            process.stdout.close()
        if process.stderr:
            process.stderr.close()


def one_root(nodes: tuple[Node, ...], key: str) -> Node:
    matches = [node for node in nodes if node.key == key]
    if len(matches) != 1:
        raise AssertionError(f"Expected one {key}; found {len(matches)}")
    return matches[0]


def event_by_id(nodes: tuple[Node, ...], event_id: str) -> Node:
    matches = [
        node
        for node in nodes
        if node.key == "country_event" and node.scalar("id") == event_id
    ]
    if len(matches) != 1:
        raise AssertionError(f"Expected one country event {event_id}")
    return matches[0]


class DiplomacyModTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.sources = {path: path.read_text(encoding="utf-8-sig") for path in SCRIPTS}
        if BRIDGE.is_file() and shutil.which("dotnet"):
            cls.parsed = parse_with_cwtools(SCRIPTS)
        else:
            cls.parsed = None

    def require_parsed(self) -> dict[Path, tuple[Node, ...]]:
        if self.parsed is None:
            self.skipTest("local CWTools bridge or dotnet is unavailable")
        return self.parsed

    def test_descriptor_targets_local_game_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, str(WORKTREE / "scripts/release/build_diplomacy_mod.py"),
                 "--output", directory], capture_output=True, text=True, check=True,
            )
            archive = json.loads(result.stdout)["archive"]
            with zipfile.ZipFile(archive) as package:
                descriptor = package.read("ogas_diplomacy/descriptor.mod").decode()
                self.assertIn("ogas_diplomacy/interface/ogas_diplomatic_dispute.gfx", package.namelist())
                self.assertFalse(any("carrier" in item.lower() for item in package.namelist()))
        self.assertIn(f'version="{semver()}"', descriptor)
        self.assertEqual(Path(archive).name, f"OGAS-Diplomacy-Runtime-{semver()}.zip")
        self.assertIn('supported_version="4.5.*"', descriptor)

    def test_new_scripts_parse_with_existing_cwtools_bridge(self) -> None:
        parsed = self.require_parsed()
        self.assertEqual(set(parsed), set(SCRIPTS))
        self.assertTrue(all(nodes for nodes in parsed.values()))

    def test_cb_and_war_goal_are_exact_and_script_only(self) -> None:
        parsed = self.require_parsed()
        cb = one_root(parsed[SCRIPTS[0]], "cb_ogas_diplomatic_dispute")
        wg = one_root(parsed[SCRIPTS[1]], "wg_ogas_enforce_demands")

        self.assertEqual(cb.scalar("show_in_diplomacy"), "no")
        self.assertEqual(cb.one("potential").scalar("always"), "no")
        self.assertEqual(cb.one("is_valid").scalar("always"), "no")

        self.assertEqual(wg.scalar("casus_belli"), "cb_ogas_diplomatic_dispute")
        self.assertIsNone(wg.scalar("icon"))
        sprites = one_root(parsed[SCRIPTS[4]], "spriteTypes")
        icon = sprites.one("spriteType")
        self.assertEqual(icon.scalar("name"), "GFX_wg_ogas_enforce_demands")
        self.assertEqual(icon.scalar("texturefile"), "gfx/interface/icons/diplomacy/diplomacy_opinion.dds")
        self.assertEqual(wg.scalar("hide"), "no_cb")
        self.assertEqual(wg.scalar("cede_claims"), "no")
        self.assertEqual(wg.scalar("war_exhaustion"), "1")
        self.assertEqual(wg.one("ai_weight").scalar("weight"), "0")
        self.assertIsNone(wg.one("potential").one("is_ai"))
        self.assertIsNone(wg.one("total_war"))
        self.assertIsNone(wg.one("forbidden_peace_offers"))
        self.assertIsNone(wg.one("on_accept"))
        self.assertIsNone(wg.one("on_status_quo"))

    def test_reusable_effect_uses_actor_and_target_event_scope(self) -> None:
        parsed = self.require_parsed()
        effect = one_root(
            parsed[SCRIPTS[2]],
            "ogas_grant_diplomatic_dispute_cb_effect",
        )
        adds = [
            node for node in effect.descendants() if node.key == "add_casus_belli"
        ]
        self.assertEqual(len(adds), 1)
        grant = adds[0]
        self.assertEqual(grant.scalar("type"), "cb_ogas_diplomatic_dispute")
        self.assertEqual(
            grant.scalar("who"), "event_target:ogas_diplomatic_dispute_target"
        )
        self.assertEqual(grant.scalar("days"), "360")
        self.assertNotIn("is_ai", self.sources[SCRIPTS[2]])
        self.assertNotIn("$DAYS$", self.sources[SCRIPTS[2]])
        self.assertNotIn("log =", self.sources[SCRIPTS[2]])
        self.assertIn(
            "exists = event_target:ogas_diplomatic_dispute_target",
            self.sources[SCRIPTS[2]],
        )

    def test_no_blanket_or_ai_auto_declare_path(self) -> None:
        combined = "\n".join(self.sources.values())
        code = "\n".join(
            line for line in combined.splitlines() if not line.lstrip().startswith("#")
        )
        self.assertEqual(code.count("add_casus_belli ="), 1)
        self.assertNotIn("is_ai", code)
        self.assertNotIn("log =", code)
        for prohibited in (
            "declare_war",
            "on_monthly_pulse",
            "every_playable_country",
            "on_game_start",
        ):
            self.assertNotIn(prohibited, code)

    def test_fixed_hidden_event_bridge_and_cleanup(self) -> None:
        parsed = self.require_parsed()
        events = parsed[SCRIPTS[3]]
        stage = event_by_id(events, "ogas_diplomatic_dispute.10")
        grant = event_by_id(events, "ogas_diplomatic_dispute.11")
        cleanup = event_by_id(events, "ogas_diplomatic_dispute.12")

        stage_immediate = stage.one("immediate")
        stage_clear = stage_immediate.one("every_country")
        self.assertEqual(
            stage_clear.one("remove_country_flag").value,
            "ogas_diplomatic_dispute_target_staged",
        )
        timed = stage_immediate.one("set_timed_country_flag")
        self.assertEqual(
            timed.scalar("flag"), "ogas_diplomatic_dispute_target_staged"
        )
        self.assertEqual(timed.scalar("days"), "1")

        grant_immediate = grant.one("immediate")
        saved = [
            node
            for node in grant.descendants()
            if node.key == "save_event_target_as"
        ]
        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].value, "ogas_diplomatic_dispute_target")
        calls = [
            node
            for node in grant.descendants()
            if node.key == "ogas_grant_diplomatic_dispute_cb_effect"
        ]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].value, "yes")
        removals = [
            node
            for node in grant_immediate.descendants()
            if node.key == "remove_country_flag"
            and node.value == "ogas_diplomatic_dispute_target_staged"
        ]
        self.assertTrue(removals)

        self.assertEqual(
            cleanup.one("immediate").scalar("remove_country_flag"),
            "ogas_diplomatic_dispute_target_staged",
        )

    def test_english_and_simplified_chinese_localisation(self) -> None:
        expected = (
            "casus_belli_cb_ogas_diplomatic_dispute",
            "casus_belli_cb_ogas_diplomatic_dispute_acquire_hint",
            "war_goal_wg_ogas_enforce_demands",
            "war_goal_wg_ogas_enforce_demands_desc",
        )
        localisations = (
            (
                MOD / "localisation/english/ogas_diplomatic_dispute_l_english.yml",
                "l_english:",
            ),
            (
                MOD
                / "localisation/simp_chinese"
                / "ogas_diplomatic_dispute_l_simp_chinese.yml",
                "l_simp_chinese:",
            ),
        )
        for path, language_header in localisations:
            raw = path.read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"), path)
            text = raw.decode("utf-8-sig")
            self.assertIn(language_header, text)
            for key in expected:
                self.assertIn(f" {key}:0 \"", text)

    def test_docs_state_scope_contract_and_validation_limit(self) -> None:
        docs = (MOD / "docs/DIPLOMACY_DISPUTE.md").read_text(encoding="utf-8")
        self.assertIn("OGAS-managed AI countries", docs)
        self.assertIn("Fixed event bridge", docs)
        self.assertIn("event ogas_diplomatic_dispute.10", docs)
        self.assertIn("event ogas_diplomatic_dispute.11", docs)
        self.assertIn("event ogas_diplomatic_dispute.12", docs)
        self.assertNotIn("country:<", docs)
        self.assertIn("does not depend on the", docs)
        self.assertIn("ogas_grant_diplomatic_dispute_cb_effect = yes", docs)
        self.assertIn("fixed at\n`360` game days", docs)
        self.assertIn("agreed one-year", docs)
        combined = "\n".join(self.sources.values()) + docs
        self.assertNotIn("365", combined)
        self.assertIn("cannot prove", docs)
        self.assertIn("not the new diplomacy companion distribution", docs)
        self.assertIn("OGAS Diplomacy Runtime", docs)
        self.assertIn("events/ogas_diplomatic_dispute_events.txt", docs)


if __name__ == "__main__":
    unittest.main()
