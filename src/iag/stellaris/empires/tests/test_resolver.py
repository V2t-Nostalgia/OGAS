"""Resolver tests on gamestate fragments cut from the T-015 e1b/e2b opening saves.

The fragments keep every ``type="default"`` country of those saves with the
keys the resolver reads, verbatim (``opus/T-031/trim_save_fixture.py``).
"""

from __future__ import annotations

import hashlib
import tempfile
import unittest
import zipfile
from pathlib import Path

from iag.stellaris.empires.fingerprint import extract_country_profiles
from iag.stellaris.empires.resolver import resolve_campaign
from iag.stellaris.empires.tests._campaigns import FIXTURES, campaign, designs, t015
from iag.stellaris.state.state_index import WorldStateIndex


def fragment(name: str) -> str:
    return (FIXTURES / f"t015_{name}_day0.gamestate").read_text(encoding="utf-8")


class SaveFixture:
    def __init__(self, case: unittest.TestCase) -> None:
        temporary = tempfile.TemporaryDirectory()
        case.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def write(self, gamestate: str, name: str = "opening.sav") -> Path:
        path = self.directory / name
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("meta", 'version="Cygnus v4.5.4"\ndate="2200.01.01"\n')
            archive.writestr("gamestate", gamestate)
        return path


class ResolveT015Saves(unittest.TestCase):
    def setUp(self):
        self.saves = SaveFixture(self)
        self.d = designs()

    def test_e1b_two_forced_ai_resolve_with_normalisation_drift(self):
        spec = campaign(self.d["alpha"], self.d["beta"], player=None, num_empires=4)
        path = self.saves.write(fragment("e1b"))
        result = resolve_campaign(spec, path)
        self.assertTrue(result.ok, result.failures)
        self.assertEqual(dict(result.spec_to_country), {"alpha": 1, "beta": 2})
        drifts = {b.spec_id: {d.code for d in b.drifts} for b in result.bindings}
        self.assertEqual(drifts["alpha"], {"ethics_reordered", "species_climate_preference_added",
                                           "flag_colors_padded"})
        self.assertEqual(drifts["beta"], {"ethics_reordered", "species_climate_preference_added",
                                          "flag_colors_padded", "ruler_traits_added"})
        self.assertTrue(all(b.status == "matched_with_drift" for b in result.bindings))
        self.assertEqual(result.save.sha256, hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(result.as_dict()["unconfigured_default_country_ids"],
                         [0, 3, 33, 38, 16777220, 16777221])
        with self.assertRaises(TypeError):
            result.spec_to_country["alpha"] = 9

    def test_silently_skipped_design_fails_whole_resolution(self):
        spec = campaign(self.d["alpha"], self.d["beta"], self.d["invalid"], player=None,
                        num_empires=4)
        result = resolve_campaign(spec, self.saves.write(fragment("e1b")))
        self.assertFalse(result.ok)
        self.assertEqual(result.bindings, ())
        (failure,) = result.failures
        self.assertEqual((failure.spec_id, failure.code), ("invalid", "not_spawned"))
        self.assertTrue(failure.closest_mismatches)
        self.assertEqual(result.as_dict()["spec_to_country"], {})

    def test_e2b_player_and_same_name_ai_resolve_uniquely(self):
        e2b = {e["spec_id"]: e for e in t015("e2b")["empires"]}
        spec = campaign(e2b["player"], e2b["dup_a"], e2b["dup_c"])
        result = resolve_campaign(spec, self.saves.write(fragment("e2b")))
        self.assertTrue(result.ok, result.failures)
        self.assertEqual(dict(result.spec_to_country), {"player": 0, "dup_a": 1, "dup_c": 2})
        self.assertEqual(result.bindings[0].slot_role, "player")
        truncated = campaign(e2b["player"], e2b["dup_a"], e2b["dup_b"], e2b["dup_c"],
                             num_empires=3)
        failed = resolve_campaign(truncated, self.saves.write(fragment("e2b"), "b.sav"))
        self.assertEqual([(f.spec_id, f.code) for f in failed.failures], [("dup_b", "not_spawned")])

    def test_slot_role_is_part_of_identity(self):
        spec = campaign(self.d["alpha"] | {"spec_id": "player"}, self.d["beta"], player="player")
        result = resolve_campaign(spec, self.saves.write(fragment("e1b")))
        self.assertEqual([(f.spec_id, f.code) for f in result.failures], [("player", "not_spawned")])

    def test_hard_fields_reject_a_near_match(self):
        changes = {
            "government": {"government": "gov_technocratic_dictatorship"},
            "ruler name": {"ruler": self.d["alpha"]["ruler"] | {"name": "Director Kraz"}},
            "initializer": {"initializer": "random_empire_init_01"},
            "traits": {"species": self.d["alpha"]["species"]
                       | {"traits": ["trait_organic", "trait_intelligent"]}},
            "colours": {"empire_flag": self.d["alpha"]["empire_flag"]
                        | {"colors": ["green", "black", "null", "red"]}},
        }
        path = self.saves.write(fragment("e1b"))
        for label, change in changes.items():
            with self.subTest(label):
                result = resolve_campaign(campaign(self.d["alpha"] | change, player=None), path)
                self.assertEqual(result.failures[0].code, "not_spawned")
                self.assertEqual(result.failures[0].closest_country_id, 1)

    def test_matching_initializer_and_visual_fallback(self):
        alpha = self.d["alpha"] | {"initializer": "random_empire_init_05",
                                   "graphical_culture": "mammalian_01"}
        result = resolve_campaign(campaign(alpha, player=None), self.saves.write(fragment("e1b")))
        self.assertTrue(result.ok, result.failures)
        codes = {d.code for d in result.bindings[0].drifts}
        self.assertIn("graphical_culture_fallback", codes)

    def test_duplicate_country_in_save_is_ambiguous(self):
        text = fragment("e1b")
        start = text.index("\n\t1=\n\t{\n", text.index("\ncountry=\n{"))
        end = text.index("\n\t}\n", start) + 4
        duplicated = text[:end] + text[start + 1:end].replace("\t1=", "\t77=", 1) + text[end:]
        result = resolve_campaign(campaign(self.d["alpha"], player=None),
                                  self.saves.write(duplicated))
        (failure,) = result.failures
        self.assertEqual((failure.code, failure.candidate_country_ids),
                         ("ambiguous_countries", (1, 77)))

    def test_identical_designs_collide_on_one_country(self):
        twin = self.d["alpha"] | {"spec_id": "alpha_twin", "design_key": "ogas_alpha_twin"}
        result = resolve_campaign(campaign(self.d["alpha"], twin, player=None),
                                  self.saves.write(fragment("e1b")))
        self.assertEqual({(f.spec_id, f.code) for f in result.failures},
                         {("alpha", "fingerprint_collision"), ("alpha_twin", "fingerprint_collision")})
        self.assertEqual(result.bindings, ())

    def test_world_identity_is_content_not_file_bytes(self):
        spec = campaign(self.d["alpha"], player=None)
        first = resolve_campaign(spec, self.saves.write(fragment("e1b"), "one.sav"))
        path = self.saves.directory / "two.sav"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("gamestate", fragment("e1b"))
        second = resolve_campaign(spec, path)
        self.assertNotEqual(first.save.sha256, second.save.sha256)
        self.assertEqual(first.save.world_sha256, second.save.world_sha256)
        other = resolve_campaign(spec, self.saves.write(fragment("e1b").replace(
            "random_seed=0", "random_seed=1"), "three.sav"))
        self.assertNotEqual(first.save.world_sha256, other.save.world_sha256)

    def test_profiles_read_4_5_4_layout(self):
        _, profiles = extract_country_profiles(WorldStateIndex(fragment("e1b")))
        alpha = next(p for p in profiles if p.country_id == 1)
        self.assertEqual(alpha.ethics, ("ethic_egalitarian", "ethic_fanatic_materialist"))
        self.assertEqual((alpha.planet_name, alpha.planet_class), ("Alpha Prime", "pc_continental"))
        self.assertEqual(alpha.ruler, ("Director Krax", "female", "official"))
        self.assertEqual(len(alpha.flag_colors), 6)


if __name__ == "__main__":
    unittest.main()
