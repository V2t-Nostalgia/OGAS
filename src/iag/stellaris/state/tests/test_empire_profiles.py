"""Facts from compact fixtures preserving actual 4.5.4 and 4.6.0 save shapes."""

from iag.stellaris.state.empire_profiles import cultural_envoy_ships, ideology_eligibility, leader_roster, market_profile, willpower_observation
from iag.stellaris.state.state_index import WorldStateIndex


def test_roster_and_market_share_one_country_parse_per_owner(monkeypatch):
    from iag.stellaris.state import state_index

    index = WorldStateIndex(SAVE)
    parse = state_index.parse_clausewitz
    calls = []

    def counted(block):
        calls.append(block)
        return parse(block)

    monkeypatch.setattr(state_index, "parse_clausewitz", counted)
    leader_roster(index, 0, {})
    market_profile(index, 0)
    market_profile(index, 1)
    assert calls == [index.numeric_map("country")[owner] for owner in (0, 1)]


SAVE = '''
country=
{
 0=
 {
  owned_leaders={ 12 13 14 }
  ruler=12
  num_potential_followers=5200
  trade_conversions={ energy=0.5 trade=0.5 }
  budget=
  {
   current_month=
   {
    balance={ monthly_trades={ energy=-14 minerals=5 } taxable={ energy=20 } }
   }
  }
 }
 1={ owned_leaders={ 13 } ruler=13 }
 2={ owned_leaders={ } num_potential_followers=0 }
}
leaders=
{
 12=
 {
  name={ full_names={ key="%LEADER_2%" variables={ { key="1" value={ key="CHR_first" } } { key="2" value={ key="CHR_last" } } } } }
  country=0
  class="scientist"
  tier="leader_tier_default"
  age=39
  level=2
  bonus_skill_level=1
  location={ type=ship assignment=none id=7 }
  council_location={ type=council_position assignment=none id=2 }
  design={ traits="trait_decoy" }
  traits="leader_trait_adaptable"
  traits="leader_trait_shipwright_scientist"
 }
 13=
 {
  name={ full_names={ key="Foreign Leader" literal=yes } }
  country=1
  class="commander"
 }
 14=
 none
}
market=
{
 id={ 0 1 }
 internal_market_fluctuations=
 {
  country=1
  resources={ energy=-2.96475 minerals=-3.47817 }
  country=0
  resources={ minerals=7.4778 }
  country=2
  resources={ }
 }
 resources_bought={ country=1 amount={ 500 0 } }
 next_monthly_trade_item_id=0
 country=4294967295
}
'''


def test_owned_leader_roster_reads_repeated_traits_and_assignments():
    index = WorldStateIndex(SAVE)
    roster = leader_roster(index, 0, {"CHR_first": "Jie", "CHR_last": "Yang"})
    assert (roster["quality"], roster["ruler_id"]) == ("partial", 12)
    assert roster["leaders"] == [{
        "leader_id": 12, "name": "Jie Yang", "name_key": "%LEADER_2%", "name_resolution": "resolved",
        "saved_name": {"key": "%LEADER_2%", "variables": {"1": {"key": "CHR_first"}, "2": {"key": "CHR_last"}}},
        "class": "scientist", "tier": "leader_tier_default", "level": 2, "bonus_skill_level": 1, "age": 39,
        "traits": ["leader_trait_adaptable", "leader_trait_shipwright_scientist"],
        "location": {"type": "ship", "assignment": "none", "object_id": 7},
        "council_location": {"type": "council_position", "assignment": "none", "object_id": 2},
    }]
    assert leader_roster(index, 1, {})["leaders"][0]["name"] == "Foreign Leader"
    assert leader_roster(index, 2, {})["quality"] == "observed"


def test_market_only_exposes_recorded_scoped_values():
    index = WorldStateIndex(SAVE)
    market = market_profile(index, 0)
    assert market["internal_fluctuations"] == {"minerals": 7.4778}
    assert market["monthly_trade_budget_balance"] == {"energy": -14, "minerals": 5}
    assert market["trade_conversions"] == {"energy": 0.5, "trade": 0.5}
    assert "current_price" not in market
    assert market_profile(index, 1)["internal_fluctuations"] == {"energy": -2.96475, "minerals": -3.47817}
    assert market_profile(index, 1)["monthly_trade_budget_balance"] is None
    assert market_profile(index, 2)["internal_fluctuations"] == {}
    assert market_profile(index, 3)["internal_fluctuations"] is None


def test_ideology_count_is_eligibility_and_stays_unknown_when_absent():
    index = WorldStateIndex(SAVE)
    assert ideology_eligibility(index, 0) == {
        "potential_followers_raw": 5200, "coverage": "eligibility_only",
        "source": "country/0/num_potential_followers",
    }
    assert ideology_eligibility(index, 2)["potential_followers_raw"] == 0
    assert ideology_eligibility(index, 1) is None


def test_willpower_empty_managers_and_unrecorded_counts_are_distinct():
    index = WorldStateIndex("""
galaxy={ ideologies_enabled=yes }
country={ 0={ modules={ standard_ideology_module={ } } } }
ideologies={ ideologies={ } }
tenets={ }
megastructures={ 0={ type="gateway_ruined" } }
""")
    observed = willpower_observation(index, 0, {})
    assert observed["galaxy_enabled"] is True
    assert observed["own_module_status"] == "empty"
    assert observed["active_ideology_status"] == "none"
    assert observed["active_tenets"] == observed["galactic_halls"] == []
    assert observed["actual_followers_raw"] is observed["willpower_stockpile"] is None
    assert willpower_observation(index, 0, {"willpower": 0.0})["willpower_stockpile"] == 0.0


def test_willpower_joins_only_local_adoption_and_owned_factions():
    index = WorldStateIndex("""
galaxy={ ideologies_enabled=yes }
country={
    0=
    {
        modules={ standard_ideology_module={ adopted_ideology=0 value=60.77891
            past_monthly_strength_momenta={ 1.9972 2.29975 } } }
    }
    7={ modules={ standard_ideology_module={ } } }
    8={ modules={ standard_ideology_module={ intel={ 0={ intel=80 } } } } }
    9={ modules={ standard_ideology_module={ detected_ideologies={ 1 } } } }
}
ideologies={ ideologies={
    0={ type=xenophile origin=0 custodian=0
        affected_empires={ 0={ faction=5 } 8={ faction=6 } } }
    1={ type=materialist origin=21 custodian=21
        affected_empires={ 9={ faction=4294967295 } } }
} }
pop_factions={
    5={ country=0 ideology=0 last_month_pops=5170 }
    6={ country=8 ideology=0 last_month_pops=231 }
}
tenets={ }
""")
    own = willpower_observation(index, 0, {})
    assert own["active_ideology_status"] == "observed"
    assert own["active_ideology"] == {
        "ideology_id": 0, "type": "xenophile", "adopted_here": True, "founded_here": True,
        "local_custodian": True, "faction_id": 5, "last_month_followers_raw": 5170,
        "reach": {"own_emitters": None, "visible_systems_from_own_emitters": None,
                  "visible_affected_system_ids": None, "counts": {"own_emitters": None,
                    "distinct_visible_systems_from_own_emitters": None, "all_visible_affected_systems": None}},
        "own_advocate_leader_ids": [],
    }
    assert (own["ideological_strength_points"], own["last_month_ideological_momentum"],
            own["actual_followers_raw"]) == (60.77891, 2.29975, 5170)
    assert own["active_tenets"] == [] and own["willpower_stockpile"] is None
    stranger = willpower_observation(index, 7, {})
    assert stranger["active_ideology_status"] == "none" and stranger["local_ideologies"] == []
    affected = willpower_observation(index, 8, {})
    assert affected["active_ideology"] is None and affected["actual_followers_raw"] is None
    assert affected["local_ideologies"][0]["last_month_followers_raw"] == 231
    detected = willpower_observation(index, 9, {})
    assert detected["local_ideologies"][0]["ideology_id"] == 1
    assert detected["local_ideologies"][0]["last_month_followers_raw"] is None


def test_cultural_envoys_are_owned_ship_instances_with_the_saved_design_stage():
    index = WorldStateIndex("""
ship_design={
    102={ growth_stages={ { ship_size="cultural_envoy_ship" } } }
    103={ growth_stages={ { ship_size="corvette" } } }
}
ships={
    1={ ship_design_implementation={ design=102 growth_stage=0 } }
    2={ ship_design_implementation={ design=103 growth_stage=0 } }
    3={ ship_design_implementation={ design=102 growth_stage=0 } }
}
""")
    military = {"fleets": [{"ship_ids": [1, 2], "fleet_id": 9,
                           "ship_size_evidence": {"complete": True, "sizes": ["corvette", "cultural_envoy_ship"]}}]}
    actual = cultural_envoy_ships(index, military)
    assert actual["quality"] == "observed"
    assert actual["ships"] == [{"ship_id": 1, "fleet_id": 9, "ship_size": "cultural_envoy_ship"}]
    assert cultural_envoy_ships(index, {"fleets": []})["ships"] == []


def test_advocate_rule_evidence_distinguishes_class_permission_and_assignment():
    from iag.stellaris.state.empire_profiles import apply_advocate_rules

    initial = [{"leader_id": 2, "class": "official", "is_ruler": True, "listed_as_advocate": False,
                "eligible_for_new_assignment": None},
               {"leader_id": 10, "class": "official", "is_ruler": False, "listed_as_advocate": True,
                "eligible_for_new_assignment": None}]
    role_rule = {"allows": True, "source": "leader_classes/00_base_classes.txt:15"}
    denial = {"allows": False, "source": "game_rules/00_rules.txt:5038"}
    apply_advocate_rules({"advocate_roster": initial}, {"classes": {"official": role_rule}, "ruler": denial})
    assert initial[0]["class_advocate_rule"] == role_rule and initial[0]["eligible_for_new_assignment"] is False
    assert initial[1]["listed_as_advocate"] is True and initial[1]["eligible_for_new_assignment"] is None
