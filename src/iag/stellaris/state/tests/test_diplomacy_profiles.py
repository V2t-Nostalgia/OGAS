from types import SimpleNamespace

from iag.stellaris.state.diplomacy_profiles import diplomacy_profile
from iag.stellaris.state.state_index import WorldStateIndex


def test_own_contacts_unknown_flags_and_enemy_war_participation_only():
    text = '''country=
{
0=
{
relations_manager=
{
relation=
{
country=1
contact=yes
closed_borders=no
truce=9
commercial_pact=yes
details={ research_agreement=yes }
}
relation=
{
country=2
contact=no
communications=no
}
}
}
1=
{
name="Known"
}
2=
{
name="Uncontacted secret"
}
3=
{
name="Opponent"
}
}
war=
{
8=
{
attackers={ { country=0 } }
defenders={ { country=3 } }
}
9=
{
attackers={ { country=1 } }
defenders={ { country=2 } }
}
}
'''
    result = diplomacy_profile(SimpleNamespace(index=WorldStateIndex(text)), 0)
    assert {r["country_id"] for r in result["contacts"]} == {1, 3}
    first = result["contacts"][0]
    assert first["closed_borders"] is False
    assert first["hostile"] is None and first["communications"] is None
    assert first["truce_id"] == 9
    assert first["commercial_pact"] is True
    assert first["research_agreement"] is None
    assert result["active_war_ids"] == [8]
    assert result["treaty_state"]["status"] == "unknown"
    assert "Uncontacted secret" not in str(result)
