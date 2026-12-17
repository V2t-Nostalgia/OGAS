"""Own-country diplomatic evidence, not omniscient foreign country state."""
from iag.stellaris.state.fleet_profiles import (
    active_war_opponents,
    bare_scalar,
    direct_bare_scalar,
    integer_scalar,
    integer_values,
    named_sections,
    optional_section,
)
from iag.stellaris.state.saved_names import name_projection, saved_object_name


def diplomacy_profile(snapshot, owner: int, *, localization=None) -> dict:
    countries = snapshot.index.numeric_map("country")
    country = countries[owner]
    def name(other):
        return name_projection(saved_object_name(countries.get(other) or ""), localization or {})

    opponents, wars = active_war_opponents(snapshot.index.text, owner, state_index=snapshot.index)
    from .strategic_view import war_report
    relations = []
    for block in named_sections(optional_section(country, "relations_manager"), "relation"):
        other = integer_scalar(block, "country")
        contact = bare_scalar(block, "contact")
        communications = bare_scalar(block, "communications")
        if other is None or not (contact == "yes" or communications == "yes" or other in opponents):
            continue
        flags = {key: {"yes": True, "no": False}.get(bare_scalar(block, key))
                 for key in ("contact", "communications", "hostile", "borders", "closed_borders", "subject")}
        flags.update({key: {"yes": True, "no": False}.get(direct_bare_scalar(block, key))
                      for key in ("commercial_pact", "research_agreement")})
        relations.append({
            "country_id": other, **name(other),
            **flags, "truce_id": integer_scalar(block, "truce"),
            "relation_war_ids": integer_values(block, "wars"),
            "observed_war_opponent": other in opponents,
            "source": f"country/{owner}/relations_manager/relation/{other}",
        })
    present = {r["country_id"] for r in relations}
    for other in sorted(opponents - present):
        relations.append({"country_id": other, **name(other),
                          "observed_war_opponent": True, "source": "own active war participants"})
    return {
        "schema": "game_diplomacy.v1", "owner_country_id": owner,
        "contacts": relations, "active_war_ids": wars,
        "wars": [war_report(snapshot.index.numeric_map("war")[wid], wid, owner) for wid in wars],
        "treaty_state": {"status": "unknown", "terms": None,
                         "source": "Treaty terms are not extracted by this snapshot projection"},
        "evidence_class": "stellaris_saved_state",
        "coverage": {"contacts": "own recorded contact/communications or war participation",
                     "agreements": "recorded truce identifiers and explicit commercial/research agreement flags; treaty terms unparsed",
                     "native_legality": "requires separate current Native query"},
    }
