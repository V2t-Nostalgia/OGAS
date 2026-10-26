import unittest

from iag.platform.war_observation import changed_postcondition


class WarDurationEvidenceTests(unittest.TestCase):
    def test_only_new_fixed_duration_cb_with_possible_countdown_confirms(self):
        before = {"casus_belli": [], "wars": []}
        after = {"casus_belli": [{"type": "cb_ogas_diplomatic_dispute", "owner": "0",
                                 "country": "1", "days_left": "360"}], "wars": []}
        action = "grant_diplomatic_dispute_cb"
        self.assertIsNotNone(changed_postcondition(before, after, action))
        after["casus_belli"][0]["days_left"] = "357"
        self.assertIsNone(changed_postcondition(before, after, action))
        self.assertIsNotNone(changed_postcondition(before, after, action, elapsed_days=3))
        existing = {"casus_belli": [dict(after["casus_belli"][0], days_left="360")]}
        self.assertIsNone(changed_postcondition(existing, after, action, elapsed_days=3))
        for value in ("0", "-1", "361", "unlimited", None):
            after["casus_belli"][0]["days_left"] = value
            self.assertIsNone(changed_postcondition(before, after, action, elapsed_days=400))
        after["casus_belli"][0] = {"expiration_date": "2201.01.01"}
        self.assertIsNone(changed_postcondition(before, after, action))
