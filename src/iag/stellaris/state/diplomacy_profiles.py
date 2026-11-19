"""Own-country diplomatic evidence, not omniscient foreign country state."""
from iag.stellaris.state.fleet_profiles import (
    active_war_opponents,
    bare_scalar,
    integer_scalar,
    integer_values,
    name_hint,
    named_sections,
    optional_section,
)


def diplomacy_profile(snapshot, owner: int) -> dict:
    countries = snapshot.index.numeric_map("country")
    country = countries[owner]
    opponents, wars = active_war_opponents(snapshot.index.text, owner, state_index=snapshot.index)
    relations = []
    for block in named_sections(optional_section(country, "relations_manager"), "relation"):
        other = integer_scalar(block, "country")
        contact = bare_scalar(block, "contact")
        communications = bare_scalar(block, "communications")
        if other is None or not (contact == "yes" or communications == "yes" or other in opponents):
            continue
        flags = {key: {"yes": True, "no": False}.get(bare_scalar(block, key))
                 for key in ("contact", "communications", "hostile", "borders", "closed_borders", "subject")}
        relations.append({
            "country_id": other, "name": name_hint(countries.get(other) or ""),
            **flags, "truce_id": integer_scalar(block, "truce"),
            "relation_war_ids": integer_values(block, "wars"),
            "observed_war_opponent": other in opponents,
            "source": f"country/{owner}/relations_manager/relation/{other}",
        })
    present = {r["country_id"] for r in relations}
    for other in sorted(opponents - present):
        relations.append({"country_id": other, "name": name_hint(countries.get(other) or ""),
                          "observed_war_opponent": True, "source": "own active war participants"})
    return {
        "schema": "game_diplomacy.v1", "owner_country_id": owner,
        "contacts": relations, "active_war_ids": wars,
        "treaty_state": {"status": "unknown", "terms": None,
                         "source": "Treaty terms are not extracted by this snapshot projection"},
        "evidence_class": "stellaris_saved_state",
        "coverage": {"contacts": "own recorded contact/communications or war participation",
                     "agreements": "only recorded truce identifiers; other treaty terms unparsed",
                     "native_legality": "requires separate current Native query"},
    }
