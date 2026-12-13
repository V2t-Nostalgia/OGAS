"""Prepared for parent after integration. Not run by W8 in T-378.46."""
from copy import deepcopy

import pytest

from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.governance_query_completion_t378 import (
    additional_records, complete_governance, correct_pending_summary,
)


# Synthetic only. Numeric map delimiters follow the game writer's own layout.
WORLD = '''
country=
{
 0=
 {
  capital=3221225472
  ruler=16777217
  autopick_leader_traits=yes
  government_date="2215.01.01"
  government=
  {
   authority="auth_democratic"
   council_positions={33554433 33554434 33554435}
   unlocked_civic_council_slots=2
  }
  sectors={owned={7}}
  flags={abandoning_ideology=2215.01.01 own_action_flag=2214.01.01}
  democratic_election=
  {
   end="2215.04.01"
   candidates={16777217 16777218}
   supported_leaders={16777217}
   num_supported_times={2}
   chosen=16777217
  }
  modules=
  {
   standard_ideology_module=
   {
    adopted_ideology=100663297
    detected_ideologies={100663297}
    active_tenets={134217729}
    ideology_action=
    {
     100663297=
     {
      value={"action_adopt_ideology"}
     }
    }
   }
  }
 }
 1=
 {
  flags={foreign_secret=yes}
 }
}
leaders=
{
 16777217=
 {
  country=0
  class="official"
 }
 16777218=
 {
  country=1
  class="official"
 }
}
council_positions=
{
 council_positions=
 {
  33554433=
  {
   country=0
   type="councilor_head_of_research"
   leader=16777217
  }
  33554434=
  {
   country=0
   type="councilor_state"
  }
  33554435=
  {
   country=1
   type="foreign_secret"
  }
 }
}
pop_factions=
{
 16777220=
 {
  country=0
  type="progressive"
  support_percent=0.25
  flags={promoted_faction=2215.01.01}
  timed_modifier={modifier="own_modifier" days=10}
 }
 16777221=
 {
  country=1
  type="foreign_secret"
 }
}
situations=
{
 situations=
 {
  67108865=
  {
   country=0
   type="situation_own"
   approach="approach_own"
   stage="stage_own"
   progress=15.25
  }
  67108866=
  {
   country=1
   type="foreign_secret"
   approach="foreign_secret"
  }
 }
}
colony=
{
 3221225472=
 {
  carrier={type=planet reference=3}
  pop_jobs={452984838 452984839}
  favorite_jobs={worker="miner"}
 }
}
planets=
{
 planet=
 {
  3=
  {
   owner=0
   colony=3221225472
   coordinate={origin=6}
  }
 }
}
galactic_object=
{
 6=
 {
  sector=7
 }
}
sectors=
{
 7=
 {
  owner=0
  local_capital=3221225472
  systems={6}
 }
}
pop_jobs=
{
 452984838=
 {
  planet=3221225472
  type="miner"
  workforce_limit=12.5
  automated_workforce_limit=2
  max_workforce=20
 }
 452984839=
 {
  planet=3
  type="foreign_secret"
 }
}
ideologies=
{
 ideologies=
 {
  100663297=
  {
   custodian=0
   name={key="Saved literal name" literal=yes}
   pending_tenets=
   {
    {
     tenets={"tenet_unity" "tenet_stability"}
     tenets_rerolls_count=2
    }
   }
  }
  100663298=
  {
   custodian=1
   name={key="foreign_secret" literal=yes}
  }
 }
}
tenets=
{
 134217729=
 {
  type="tenet_unity"
  tier=2
 }
}
'''


def rows(text=WORLD):
    return additional_records(WorldStateIndex(text), 0, game_date="2215.01.01",
                              snapshot_id="pinned")


def only(kind, records=None):
    return [r for r in (rows() if records is None else records) if r["kind"] == kind]


def base():
    return {"schema": "ogas.governance_observations.v1", "country_id": "0",
        "snapshot_id": "pinned", "game_date": "2215.01.01", "records": [
            {"kind": kind, "country_id": "0", "details": details,
             "provenance": {"country_id": "0", "snapshot_id": "pinned",
                            "game_date": "2215.01.01"}}
            for kind, details in (("government", {"authority_key": "auth_democratic"}),
                                  ("agenda", {"selected_key": "agenda_own", "progress_recorded": "15"}))
        ]}


def test_owned_fullrefs_and_exact_job_colony_join_without_foreign_dtos():
    result = rows()
    assert "foreign_secret" not in str(result)
    assert "16777218" not in str(result)
    assert {r["identity"] for r in only("council_position", result)} == {"33554433", "33554434"}
    assert {r["identity"] for r in only("job_limits", result)} == {"452984838"}
    job = only("job_limits", result)[0]["details"]
    assert (job["colony_id"], job["planet_id"]) == (3221225472, 3)
    assert job["workforce_limit"] == "12.5"
    assert "max_workforce" not in job  # already wired employment/capacity remains untouched
    assert only("colony_governance_link", result)[0]["details"] == {
        "colony_id": 3221225472, "planet_id": 3, "system_id": 6, "sector_id": 7}


def test_saved_council_vacancy_is_not_native_capacity_or_offered_menu():
    row = only("council_capacity")[0]["details"]
    assert row["unlocked_civic_slots_recorded"] == "2"
    assert row["vacant_saved_position_ids"] == [33554434]
    assert row["additional_unlock_capacity"] is None
    assert row["offered_position_types"] is None


def test_election_support_and_faction_state_do_not_claim_offered_actions():
    election = only("election")[0]["details"]
    assert election["candidate_leader_ids"] == [16777217]
    assert election["unresolved_or_nonactor_candidate_count"] == 1
    assert election["election_kind"] == "democratic_election"
    candidate = only("election_candidate")[0]["details"]
    assert candidate["support_count_recorded"] == 2 and candidate["chosen"] is True
    assert candidate["support_cost"] is None and candidate["can_elect"] is None
    faction = only("pop_faction")[0]["details"]
    assert faction["support_percent_recorded"] == "0.25"
    assert faction["flags"][0]["key"] == "promoted_faction"
    assert faction["available_actions"] is None
    assert only("leader_auto_traits")[0]["details"]["enabled"] is True


def test_situation_and_ideology_exact_keys_queue_and_slot_with_unknown_tier():
    assert only("country_situation")[0]["details"]["approach_key"] == "approach_own"
    pending = only("pending_tenet_group")[0]["details"]
    assert pending["definition_keys"] == ["tenet_unity", "tenet_stability"]
    assert pending["index"] == 0 and pending["reroll_count_recorded"] == 2
    assert pending["tier"] is None and pending["native_selectable_options"] is None
    assert only("active_tenet_slot")[0]["details"] == {
        "ideology_id": 100663297, "tenet_id": 134217729, "index": 0}
    state = only("ideology_action_state")[0]["details"]
    assert state["literal_name"] == "Saved literal name"
    assert state["queued_action_keys"] == ["action_adopt_ideology"]
    assert state["abandoning"] is True


def test_pinned_provenance_null_engine_facts_no_duplicate_wired_kinds():
    result = rows()
    assert not {"government", "agenda", "sector", "leader", "tradition_adoptions"} & {
        r["kind"] for r in result}
    for row in result:
        assert row["country_id"] == row["provenance"]["country_id"] == "0"
        assert row["provenance"]["snapshot_id"] == "pinned"
        assert row["provenance"]["game_date"] == "2215.01.01"
        assert row["provenance"]["action_targets"]
        assert all(row["current_engine"][key] is None for key in ("cost", "time", "eligibility", "menu"))


def test_composition_copies_existing_rows_and_only_adds_declared_saved_fields():
    original = base()
    before = deepcopy(original)
    complete = complete_governance(original, WorldStateIndex(WORLD), 0,
                                  game_date="2215.01.01", snapshot_id="pinned")
    assert original == before
    government = only("government", complete["records"])[0]["details"]
    assert government["capital_colony_id"] == 3221225472 and government["capital_planet_id"] == 3
    agenda = only("agenda", complete["records"])[0]["details"]
    assert agenda["selected_key"] == "agenda_own" and agenda["progress_recorded"] == "15"
    assert agenda["normal_launch_ready"] is None and agenda["early_launch_allowed"] is None


@pytest.mark.parametrize("key,value", [("country_id", "1"), ("snapshot_id", "other"),
                                      ("game_date", "2300.01.01")])
def test_envelope_and_each_record_cannot_be_rebound(key, value):
    for record_level in (False, True):
        original = base()
        if record_level:
            original["records"][0]["provenance"][key] = value
        else:
            original[key] = value
        with pytest.raises(ValueError):
            complete_governance(original, WorldStateIndex(WORLD), 0,
                                game_date="2215.01.01", snapshot_id="pinned")


def test_legacy_false_empty_menu_corrected_without_mutating_active_tenets():
    summary = {"willpower": {"selectable_tenets": [], "active_tenets": [{"tier": 2}]}}
    before = deepcopy(summary)
    corrected = correct_pending_summary(summary, WorldStateIndex(WORLD), 0)
    assert summary == before
    assert corrected["willpower"]["selectable_tenets"] is None
    assert corrected["willpower"]["active_tenets"] == [{"tier": 2}]
    assert correct_pending_summary(summary, WorldStateIndex(WORLD), 1) is summary


def test_empty_saved_membership_and_missing_situation_do_not_invent_offers():
    text = '''
country=
{
 0=
 {
  government={authority="auth_democratic"}
 }
}
planets=
{
 planet=
 {
 }
}
'''
    result = rows(text)
    assert only("council_capacity", result)[0]["details"]["owned_position_count"] == 0
    assert only("council_capacity", result)[0]["details"]["additional_unlock_capacity"] is None
    assert not only("election_candidate", result) and not only("country_situation", result)
    assert only("election", result)[0]["details"]["can_start_emergency_election"] is None
    assert only("leader_auto_traits", result)[0]["details"]["enabled"] is False
