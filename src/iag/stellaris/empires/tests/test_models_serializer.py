from __future__ import annotations

import json
import unittest

from pydantic import ValidationError

from iag.stellaris.empires.models import ConfiguredCampaignSpec, load_campaign_spec
from iag.stellaris.empires.serializer import (
    serialize_empire_design,
    serialize_headless_settings,
    serialize_user_empire_designs,
)
from iag.stellaris.empires.tests._campaigns import FIXTURES, campaign, designs


class SerializerMatchesT015HandWrittenFiles(unittest.TestCase):
    def test_e1b_design_file_is_byte_identical(self):
        spec = load_campaign_spec(FIXTURES / "t015_e1b_campaign.json")
        expected = (FIXTURES / "t015_e1b_user_empire_designs_v3.4.txt").read_bytes()
        self.assertEqual(serialize_user_empire_designs(spec).encode("utf-8"), expected)

    def test_e2b_design_file_differs_only_in_player_portrait_flag(self):
        # e2b's player entry was the only one written with
        # ignore_portrait_duplication=yes; the serializer always writes "no".
        spec = load_campaign_spec(FIXTURES / "t015_e2b_campaign.json")
        written = serialize_user_empire_designs(spec)
        expected = (FIXTURES / "t015_e2b_user_empire_designs_v3.4.txt").read_text(encoding="utf-8")
        head, tail = expected.split('"ogas_sol_clash"=', 1)
        self.assertEqual(written, head.replace("ignore_portrait_duplication=yes",
                                               "ignore_portrait_duplication=no", 1)
                         + '"ogas_sol_clash"=' + tail)
        self.assertEqual(head.count("ignore_portrait_duplication=yes"), 1)

    def test_settings_match_e1b(self):
        spec = load_campaign_spec(FIXTURES / "t015_e1b_campaign.json")
        expected = ('language="l_english"\nautosave=0\ngraphics={size={x=800 y=600} '
                    "fullScreen=no borderless=no renderer=2 vsync=no multi_sampling=0}\n"
                    'galaxy_config_sp={template="tiny" shape="elliptical" num_empires=4 '
                    "num_advanced_empires=0 num_fallen_empires=0 num_marauder_empires=0}\n")
        self.assertEqual(serialize_headless_settings(spec.galaxy), expected)

    def test_ruler_name_is_nested_in_full_names(self):
        text = serialize_empire_design(campaign(designs()["alpha"], player=None).empires[0])
        self.assertIn('\t\tname=\n\t\t{\n\t\t\tfull_names=\n\t\t\t{\n'
                      '\t\t\t\tkey="Director Krax"\n\t\t\t\tliteral=yes\n', text)
        self.assertIn("\tspawn_enabled=always\n", text)


class CampaignModel(unittest.TestCase):
    def test_default_design_key_is_namespaced(self):
        alpha = designs()["alpha"]
        alpha.pop("design_key")
        spec = campaign(alpha, player=None)
        self.assertEqual(spec.empires[0].key, "ogas_cfg_alpha")
        self.assertEqual(spec.headless_player_key(), "humans1_1")

    def test_player_slot_and_roles(self):
        d = designs()
        spec = campaign(d["player"], d["alpha"])
        self.assertEqual(spec.headless_player_key(), "ogas_player")
        self.assertEqual([e.spec_id for e in spec.ai_empires()], ["alpha"])
        self.assertEqual(spec.slot_role("player"), "player")

    def test_structural_rejections(self):
        d = designs()
        bad_name = d["alpha"] | {"name": 'Quote "Empire"'}
        cases = {
            "duplicate spec": (d["alpha"], d["alpha"]),
            "duplicate key": (d["alpha"], d["beta"] | {"design_key": "ogas_alpha"}),
            "quote in name": (bad_name,),
            "unknown field": (d["alpha"] | {"spawn_enabled": "yes"},),
            "duplicate ethic": (d["alpha"] | {"ethics": ["ethic_egalitarian"] * 2},),
            "three colours": (d["alpha"] | {"empire_flag": d["alpha"]["empire_flag"]
                                            | {"colors": ["red", "black", "null"]}},),
        }
        for label, empires in cases.items():
            with self.subTest(label), self.assertRaises(ValidationError):
                campaign(*empires, player=None)
        with self.assertRaises(ValidationError):
            campaign(d["alpha"], player="missing")
        with self.assertRaises(ValidationError):
            campaign(d["alpha"] | {"design_key": "humans1_1"}, player=None)

    def test_canonical_digest_is_stable_and_field_sensitive(self):
        d = designs()
        first = campaign(d["player"], d["alpha"])
        again = ConfiguredCampaignSpec.model_validate(json.loads(first.canonical_json()))
        self.assertEqual(first.sha256(), again.sha256())
        changed = campaign(d["player"], d["alpha"] | {"room": "other_room"})
        self.assertNotEqual(first.sha256(), changed.sha256())


if __name__ == "__main__":
    unittest.main()
