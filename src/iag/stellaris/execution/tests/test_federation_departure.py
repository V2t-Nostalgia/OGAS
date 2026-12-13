import pytest

from iag.stellaris.execution.federation_departure import departure_terms, departure_witness
from iag.stellaris.state.state_index import WorldStateIndex


BEFORE = """
federation={0={members={0 8 9}}}
country={
    0=
    {
        federation=0
        relations_manager={
            relation={country=8 alliance=yes}
            relation={country=9 alliance=yes}
        }
    }
    8=
    {
        federation=0
        relations_manager={relation={country=0 alliance=yes}}
    }
    9=
    {
        federation=0
        relations_manager={relation={country=0 alliance=yes}}
    }
}
leaders={
22=
{
    country=0
    location={type=planet id=48 assignment=none position=0}
    council_location={type=council_position id=35 assignment=none position=0}
}
}
colony={48={governor=22}}
"""

AFTER = """
federation={0={members={8 9}}}
country={
    0=
    {
        relations_manager={
            relation={country=8 truce=70}
            relation={country=9 truce=70}
        }
    }
    8=
    {
        federation=0
        relations_manager={relation={country=0 truce=70}}
    }
    9=
    {
        federation=0
        relations_manager={relation={country=0 truce=70}}
    }
}
leaders={
22=
{
    country=0
    council_location={type=council_position id=35 assignment=none position=0}
}
}
colony={48={planet=42}}
truce={70={truce_type=alliance start_date="2262.02.14"}}
"""


def test_departure_quotes_expected_effects_and_checks_both_sides_of_every_truce():
    before = WorldStateIndex(BEFORE)
    terms = departure_terms(before, 0, 0)
    assert terms["truce_country_ids"] == [8, 9]
    assert terms["federation_linked_governors_may_lose_planetary_office"]
    with pytest.raises(ValueError, match="not a member"):
        departure_terms(before, 0, 1)
    assert not departure_witness(before, before, 0, 0, "2262.02.14")["membership_ended"]

    result = departure_witness(before, WorldStateIndex(AFTER), 0, 0, "2262.02.14")
    assert result["membership_ended"] and result["all_former_members_have_truce"]
    assert result["observed_mutual_truces"] == {8: 70, 9: 70}
    assert result["observed_removed_governors"] == [
        {"leader_id": 22, "colony_id": 48, "council_office_retained": True},
    ]
    before_last_peer, last_peer = AFTER.rsplit("country=0 truce=70", 1)
    unilateral = before_last_peer + "country=0" + last_peer
    partial = departure_witness(before, WorldStateIndex(unilateral), 0, 0, "2262.02.14")
    assert partial["observed_mutual_truces"] == {8: 70}
    assert not partial["all_former_members_have_truce"]
