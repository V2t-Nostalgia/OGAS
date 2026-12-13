"""Saved membership, truce and office witnesses for federation departure."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import integer_scalar, integer_values
from iag.stellaris.state.leader_actions import location, scalar, scoped_leaders

from .player_diplomacy_receipts import relation


def departure_terms(index, country_id, federation_id):
    """Known consequences for the quote; live cost and eligibility are separate."""
    federation = index.optional_numeric_map("federation").get(federation_id)
    members = set(integer_values(federation, "members")) if federation else set()
    actor = index.optional_numeric_map("country").get(country_id)
    if country_id not in members or not actor or integer_scalar(actor, "federation") != federation_id:
        raise ValueError("The country is not a member of the selected federation.")
    return {
        "federation_id": federation_id,
        "truce_country_ids": sorted(members - {country_id}),
        "federation_linked_governors_may_lose_planetary_office": True,
    }


def departure_witness(before, after, country_id, federation_id, save_date):
    expected = departure_terms(before, country_id, federation_id)
    former = after.optional_numeric_map("federation").get(federation_id)
    nations = after.optional_numeric_map("country")
    actor = nations.get(country_id)
    membership_ended = bool(
        actor and integer_scalar(actor, "federation") != federation_id
        and (not former or country_id not in integer_values(former, "members"))
    )
    before_nations = before.optional_numeric_map("country")
    truces = {}
    lost_offices = []
    if membership_ended:
        truce_objects = after.optional_numeric_map("truce")
        for country in expected["truce_country_ids"]:
            other = nations.get(country)
            outgoing = relation(actor, country)
            incoming = relation(other, country_id) if other else None
            truce_id = integer_scalar(outgoing, "truce") if outgoing else None
            truce = truce_objects.get(truce_id)
            old = relation(before_nations[country_id], country)
            old_id = integer_scalar(old, "truce") if old else None
            if (incoming and truce and truce_id != old_id and integer_scalar(incoming, "truce") == truce_id
                    and scalar(truce, "truce_type") == "alliance" and scalar(truce, "start_date") == save_date
                    and scalar(outgoing, "alliance") != "yes" and scalar(incoming, "alliance") != "yes"):
                truces[country] = truce_id
        before_colonies = before.optional_numeric_map("colony")
        after_colonies = after.optional_numeric_map("colony")
        leaders = scoped_leaders(after, country_id)
        for leader_id, old_leader in sorted(scoped_leaders(before, country_id).items()):
            post = location(old_leader)
            leader = leaders.get(leader_id)
            if not post or post["type"] != "planet" or not leader or location(leader):
                continue
            colony_id = post["id"]
            old_colony, colony = before_colonies.get(colony_id), after_colonies.get(colony_id)
            if old_colony and colony is not None and integer_scalar(old_colony, "governor") == leader_id and (
                integer_scalar(colony, "governor") != leader_id
            ):
                old_council = location(old_leader, "council_location")
                lost_offices.append({"leader_id": leader_id, "colony_id": colony_id,
                                     "council_office_retained": old_council is not None
                                     and old_council == location(leader, "council_location")})
    return {"expected": expected, "membership_ended": membership_ended,
            "observed_mutual_truces": truces, "observed_removed_governors": lost_offices,
            "all_former_members_have_truce": membership_ended and set(truces) == set(expected["truce_country_ids"])}
