from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from iag.rules.service import RuleService
from iag.stellaris.empires.tests._campaigns import campaign, designs
from iag.stellaris.empires.tests._rule_fixtures import FixtureParser, write_game
from iag.stellaris.empires.validator import PrevalidationError, validate_campaign


class PrevalidationAgainstRuleService(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        root = write_game(Path(cls.temporary.name))
        cls.parser = FixtureParser()
        cls.rules = RuleService(game_root=root, read_launcher_order=False, parser=cls.parser)

    @classmethod
    def tearDownClass(cls):
        cls.rules.close()
        cls.temporary.cleanup()

    def setUp(self):
        self.d = designs()
        # The acceptance player: e2b's design with a unique origin and no initializer.
        self.d["player"] |= {"origin": "origin_galactic_doorstep", "initializer": ""}

    def validate(self, spec):
        return validate_campaign(spec, self.rules, self.parser)

    def errors(self, spec):
        return [(issue.code, issue.spec_id) for issue in self.validate(spec).errors]

    def test_three_valid_designs_pass_with_explicit_unchecked_list(self):
        report = self.validate(campaign(self.d["player"], self.d["alpha"], self.d["beta"]))
        self.assertTrue(report.ok, report.errors)
        unchecked = {issue.code for issue in report.unchecked}
        self.assertTrue({"species_traits", "dlc_ownership", "assets", "ruler",
                         "government_derivation"} <= unchecked)
        self.assertIn(("trigger_not_evaluated", "player"),
                      {(i.code, i.spec_id) for i in report.unchecked})  # is_nomadic
        self.assertIn(("rule_file_unparsed", "common/governments/99_README_GOVERNMENT.txt"),
                      {(i.code, i.source) for i in report.unchecked})
        body = report.as_dict()
        self.assertEqual(body["campaign_sha256"], campaign(
            self.d["player"], self.d["alpha"], self.d["beta"]).sha256())
        report.raise_for_errors()

    def test_t015_invalid_design_is_rejected_on_civic_constraints(self):
        report = self.validate(campaign(self.d["alpha"], self.d["invalid"], player=None))
        self.assertEqual({(i.code, i.spec_id, i.source.split(":")[0]) for i in report.errors}, {
            ("trigger_failed", "invalid", "common/governments/civics/00_civics.txt"),
        })
        self.assertEqual(len(report.errors), 2)  # imperial cult and aristocratic elite
        with self.assertRaises(PrevalidationError):
            report.raise_for_errors()

    def test_ethics_axis_and_points(self):
        alpha = self.d["alpha"]
        cases = {
            "axis": (["ethic_fanatic_materialist", "ethic_spiritualist"], "mutually_exclusive_ethics"),
            "too few points": (["ethic_materialist", "ethic_egalitarian"], "ethic_points"),
            "too many points": (["ethic_fanatic_materialist", "ethic_fanatic_egalitarian"],
                                "ethic_points"),
            "unknown": (["ethic_fanatic_materialist", "ethic_pacifist"], "unknown_ethic"),
        }
        for label, (ethics, code) in cases.items():
            with self.subTest(label):
                self.assertIn((code, "alpha"),
                              self.errors(campaign(alpha | {"ethics": ethics}, player=None)))

    def test_authority_and_government_triggers(self):
        alpha = self.d["alpha"]
        # Fanatic egalitarian is forbidden by auth_oligarchic.possible.
        self.assertIn(("trigger_failed", "alpha"), self.errors(campaign(
            alpha | {"ethics": ["ethic_fanatic_egalitarian", "ethic_materialist"]}, player=None)))
        # gov_divine_empire needs imperial authority via a scripted trigger.
        report = self.validate(campaign(alpha | {"government": "gov_divine_empire"}, player=None))
        self.assertEqual([(i.code, i.source.split(":")[0]) for i in report.errors],
                         [("trigger_failed", "common/governments/03_civic_governments.txt")])
        for code, change in (("unknown_government", {"government": "gov_missing"}),
                             ("unknown_authority", {"authority": "auth_missing"}),
                             ("unknown_species_class", {"species": alpha["species"]
                                                        | {"class": "XXX"}})):
            with self.subTest(code):
                self.assertIn((code, "alpha"), self.errors(campaign(alpha | change, player=None)))

    def test_civic_and_origin_definitions(self):
        alpha = self.d["alpha"]
        cases = {
            "unknown_civic": {"civics": ["civic_technocracy", "civic_missing"]},
            "civic_count": {"civics": ["civic_technocracy", "civic_meritocracy",
                                       "civic_aristocratic_elite"]},
            "origin_as_civic": {"civics": ["civic_technocracy", "origin_default"]},
            "civic_not_pickable_at_start": {"civics": ["civic_technocracy",
                                                       "civic_retired_example"]},
            "unknown_origin": {"origin": "civic_meritocracy"},
        }
        for code, change in cases.items():
            with self.subTest(code):
                self.assertIn((code, "alpha"), self.errors(campaign(alpha | change, player=None)))
        # origin_mechanists requires materialist ethics.
        beta = self.d["beta"] | {"origin": "origin_mechanists"}
        self.assertIn(("trigger_failed", "beta"), self.errors(campaign(beta, player=None)))

    def test_campaign_wide_uniqueness(self):
        d = self.d
        doorstep = d["alpha"] | {"origin": "origin_galactic_doorstep"}
        self.assertIn(("duplicate_unique_origin", None),
                      self.errors(campaign(d["player"], doorstep)))
        sol = {"initializer": "sol_system_initializer"}
        self.assertIn(("duplicate_initializer", None),
                      self.errors(campaign(d["player"] | sol, d["alpha"] | sol)))
        # humans1_1 in the player slot already owns sol_system_initializer.
        self.assertIn(("duplicate_initializer", None),
                      self.errors(campaign(d["alpha"] | sol, player=None)))
        twin = d["beta"] | {"spec_id": "beta_twin", "design_key": "ogas_beta_twin"}
        self.assertIn(("duplicate_fingerprint", None),
                      self.errors(campaign(d["player"], d["alpha"], d["beta"], twin,
                                           num_empires=3)))
        self.assertIn(("design_key_shadowed", "alpha"), self.errors(campaign(
            d["alpha"] | {"design_key": "humans1_1"}, player="alpha", num_empires=0)))

    def test_galaxy_limits(self):
        d = self.d
        three = (d["player"], d["alpha"], d["beta"])
        self.assertIn(("forced_spawn_exceeds_num_empires", None),
                      self.errors(campaign(*three, num_empires=1)))
        self.assertIn(("num_empires_outside_template", None),
                      self.errors(campaign(*three, num_empires=7)))
        self.assertIn(("unknown_galaxy_template", None), self.errors(campaign(
            *three).model_copy(update={"galaxy": campaign(*three).galaxy.model_copy(
                update={"template": "colossal"})})))
        self.assertIn(("unknown_default_player_empire", None), self.errors(campaign(
            d["alpha"], player=None, default_player_empire="nobody")))


if __name__ == "__main__":
    unittest.main()
