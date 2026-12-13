from __future__ import annotations

import unittest
from copy import deepcopy

import pytest

from iag.stellaris.state.research_profiles import (
    extract_research_profile,
    research_profile_semantics,
)

FIXTURE = r'''
date="2204.09.15"
player=
{
 { name="Vertin" country=0 }
 { name="LLM" country=0 }
}
country=
{
 0=
 {
  tech_status=
  {
   technology="tech_shields_1"
   level=1
   technology="tech_power_plant_1"
   level=1
   physics_queue=
   {
    {
     progress=753.12514
     technology="tech_power_plant_2"
     date= "2202.01.05"
    }
   }
   stored_techpoints_for_tech=
   {
    tech_hyper_drive_2=400
   }
   stored_techpoints=
   {
    0 1003.12514 929.28514
   }
   alternatives=
   {
    physics=
    {
     "tech_physics_1"
     "tech_power_plant_2"
     "tech_hyper_drive_2"
    }
    society=
    {
     "tech_planetary_unification"
    }
    engineering=
    {
     "tech_ship_armor_2"
    }
   }
   auto_researching_physics=no
   auto_researching_society=no
   auto_researching_engineering=no
   always_available_tech="tech_planetary_unification"
   always_available_tech="tech_hyper_drive_2"
  }
 }
}
'''


class ResearchProfileTests(unittest.TestCase):
    def test_raw_saved_progress_is_not_a_percent_and_queue_date_is_not_eta(self):
        current = extract_research_profile(FIXTURE)["fields"]["physics"]["current"]
        self.assertEqual(current["progress"], 753.12514)
        self.assertEqual(current["progress_unit"], "raw_saved_progress_not_percentage")
        self.assertIsNone(current["completion_percentage"])
        self.assertIsNone(current["estimated_completion_date"])
        self.assertEqual(current["queue_date_raw"], "2202.01.05")

    def test_separates_completed_current_and_candidates(self) -> None:
        result = extract_research_profile(FIXTURE)
        physics = result["fields"]["physics"]

        self.assertEqual(
            result["known_technologies"],
            ["tech_power_plant_1", "tech_shields_1"],
        )
        self.assertNotIn("tech_power_plant_2", result["known_technologies"])
        self.assertEqual(
            physics["current"]["technology_id"],
            "tech_power_plant_2",
        )
        self.assertEqual(physics["stored_research_points"], 0.0)
        self.assertIn("tech_hyper_drive_2", physics["always_available"])
        self.assertEqual(
            result["fields"]["society"]["always_available"],
            ["tech_planetary_unification"],
        )

    def test_area_resolver_classifies_unrolled_always_available(self) -> None:
        text = FIXTURE.replace(
            'always_available_tech="tech_hyper_drive_2"',
            'always_available_tech="tech_unrolled_engineering"',
        )
        result = extract_research_profile(
            text,
            technology_area=lambda technology_id: (
                "engineering"
                if technology_id == "tech_unrolled_engineering"
                else None
            ),
        )
        self.assertIn(
            "tech_unrolled_engineering",
            result["fields"]["engineering"]["legal_candidate_ids"],
        )


@pytest.mark.parametrize("progress,quality", [(None, "unknown"), (0, "observed"), (753.12514, "observed")])
def test_selection_is_independent_of_progress(progress, quality):
    text = FIXTURE.replace("progress=753.12514", "" if progress is None else f"progress={progress}")
    profile = extract_research_profile(text)
    field = profile["fields"]["physics"]
    assert field["slot_status"] == "selected"
    assert field["current"]["technology_id"] == "tech_power_plant_2"
    assert field["current"]["progress"] == progress
    assert field["progress_quality"] == quality
    assert "every technology purpose" in profile["semantics"]["decision_owner"]
    assert field["current"]["estimated_completion_date"] is None


@pytest.mark.parametrize("queue,status,reason", [
    ("", "empty", "queue_block_absent"),
    ("society_queue={\n}\n", "empty", "explicitly_empty_queue"),
    ("society_queue={\n { date=2200.01.01 }\n}\n", "unknown", "no_technology_in_saved_queue"),
])
def test_empty_requires_observed_empty_queue_or_absent_block(queue, status, reason):
    profile = extract_research_profile(FIXTURE.replace('technology="tech_shields_1"', queue + 'technology="tech_shields_1"'))
    assert profile["fields"]["society"]["slot_status"] == status
    assert profile["fields"]["society"]["progress_quality"] == "unknown"
    assert profile["fields"]["society"]["progress_unknown_reason"] == reason
    assert (profile["fields"]["society"]["queue"] == []) == (status == "empty")


def test_semantics_do_not_modify_raw_evidence():
    raw = {"fields": {"society": {"current": {"technology_id": "tech_genome_mapping", "progress": None}, "stored_research_points": 141.4}}}
    original = deepcopy(raw)
    result = research_profile_semantics(raw)
    assert raw == original
    assert result["fields"]["society"]["slot_status"] == "selected"
    assert result["fields"]["society"]["progress_quality"] == "unknown"
    assert result["fields"]["society"]["stored_research_points"] == 141.4


def _society_queue_field(queue):
    text = '''date="2389.08.16"
country={
 1=
 {
  tech_status={
   society_queue={
''' + queue + '''
   }
  }
 }
}
'''
    return extract_research_profile(text, owner=1)["fields"]["society"]


def test_frozen_country1_mixed_queue_keeps_technology_date():
    # ascension149-stop-cbec5246/autosave_2389.08.16.sav, Country 1 society_queue.
    # SHA256 ea741cb5cbdc0fd69b309a11bc88b9c9ca0d7eda74eeb1926a5dbf1c29e4c93c
    field = _society_queue_field('''
    {
     special_project=237
     date= "2389.08.09"
    }
    {
     progress=22901.36151
     technology="tech_doctrine_fleet_size_5"
     date= "2387.10.02"
    }
''')
    assert field["current"]["technology_id"] == "tech_doctrine_fleet_size_5"
    assert field["current"]["progress"] == 22901.36151
    assert field["current"]["queue_date_raw"] == "2387.10.02"
    assert field["current"]["estimated_completion_date"] is None
    assert field["current"]["completion_percentage"] is None
    assert field["selection_started_at"] is None
    assert field["slot_status"] == "selected"
    assert [(item["special_project_id"], item["technology_id"]) for item in field["queue"]] == [
        (237, None), (None, "tech_doctrine_fleet_size_5"),
    ]


@pytest.mark.parametrize("progress", [None, "0", "12.5"])
@pytest.mark.parametrize("date", [None, "2387.10.02"])
def test_queue_fields_do_not_leak_from_adjacent_records(progress, date):
    selected = '\n technology="tech_doctrine_fleet_size_5"\n'
    if progress is not None:
        selected += f" progress={progress}\n"
    if date is not None:
        selected += f' date="{date}"\n'
    field = _society_queue_field('''
    {
     special_project=237
     progress=999
     date="2389.08.09"
    }
    {''' + selected + '''
    }
    {
     technology="tech_later"
     progress=888
     date="2389.08.10"
    }
''')
    assert field["current"]["technology_id"] == "tech_doctrine_fleet_size_5"
    assert field["current"]["progress"] == (float(progress) if progress is not None else None)
    assert field["current"]["queue_date_raw"] == date
    assert field["progress_quality"] == ("observed" if progress is not None else "unknown")
    assert field["selection_started_at"] is None
    assert field["current"]["estimated_completion_date"] is None


def test_project_only_queue_is_unknown_not_empty_or_selected():
    field = _society_queue_field('''
    {
     special_project=237
     progress=999
     date="2389.08.09"
    }
''')
    assert field["current"] is None
    assert field["queue_observation"] == "unparsed"
    assert field["slot_status"] == "unknown"
    assert field["progress_quality"] == "unknown"


def test_queue_nested_fields_are_not_selected_item_fields():
    field = _society_queue_field('''
    {
     special_project=237
     details={
      technology="tech_nested_project"
     }
    }
    {
     technology="tech_doctrine_fleet_size_5"
     details={
      progress=111
      date="2389.08.11"
     }
    }
''')
    assert field["current"]["technology_id"] == "tech_doctrine_fleet_size_5"
    assert field["current"]["progress"] is None
    assert field["current"]["queue_date_raw"] is None


def test_pure_technology_record_keeps_missing_date_unknown():
    field = _society_queue_field('''
    {
     technology="tech_doctrine_fleet_size_5"
     progress=0
    }
''')
    assert field["current"]["technology_id"] == "tech_doctrine_fleet_size_5"
    assert field["current"]["progress"] == 0
    assert field["current"]["queue_date_raw"] is None


if __name__ == "__main__":
    unittest.main()
