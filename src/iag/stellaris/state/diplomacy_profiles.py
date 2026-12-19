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


def institutions(index, owner):
    from .domain_facts import fields, refs, select
    from iag.stellaris.execution.subject_relationship import agreements
    from iag.stellaris.execution.subject_terms import facts as terms
    from iag.stellaris.execution.senate_actions import _community, _refs, _facts, _floor, floor_favors

    contracts = []
    for aid, raw in agreements(index).items():
        row = fields(raw)
        pair = {row.get("owner"), row.get("target")}
        if str(owner) not in pair or row.get("active_status") != "active":
            continue
        for other in pair - {str(owner)}:
            if str(other).isdigit():
                state = terms(index, owner, {"agreement_id": aid, "target_country_id": int(other)})
                if state:
                    contracts.append({"agreement_id": aid, **state,
                                      "terms": select(dict(row.get("term_data") or ()), "discrete_terms resource_terms")})
    federations = []
    for fid, raw in index.optional_numeric_map("federation").items():
        row = fields(raw)
        members = refs(row.get("members"))
        if owner in members:
            progression = dict(row.get("federation_progression", ()))
            federation = {"federation_id": fid, "members": members,
                          **select(row, "leader president votes proposed_law"),
                          **select(progression, "federation_type cohesion levels experience")}
            laws = progression.get("laws", row.get("laws", row.get("federation_laws")))
            if laws is not None:
                federation["laws"] = dict(laws)
            federation["proposed_law_votes"] = dict(progression.get("proposed_law_votes", ()))
            federation["vote_cooldowns"] = [fields(block) for block in named_sections(raw, "proposed_law_votes_cooldowns")]
            federations.append(federation)
    community = _community(index)
    resolutions = []
    if owner in _refs(community, "members"):
        ids = _refs(community, "proposed")
        if str(community.get("voting")).isdigit() and int(community["voting"]) < 0xFFFFFFFF:
            ids.add(int(community["voting"]))
        for rid in sorted(ids):
            resolution = {"resolution_id": rid, **_facts(index, owner, rid), **_floor(index, owner, rid)}
            if resolution["voting"]:
                balances = floor_favors(index, owner, rid, community)
                resolution["favors"] = [{"country_id": cid, **state} for cid, state in balances.items()
                                        if state["available"] or state["borrowed"]]
            resolutions.append(resolution)
    return {"subject_agreements": contracts, "federations": federations, "resolutions": resolutions}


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
                      for key in ("commercial_pact", "research_agreement", "defensive_pact",
                                  "migration_access", "embassy", "non_aggression_pledge")})
        reverse = optional_section(countries.get(other) or "", "relations_manager")
        counterpart = next((row for row in named_sections(reverse, "relation")
                            if integer_scalar(row, "country") == owner), "")
        flags["counterpart_closed_borders"] = {"yes": True, "no": False}.get(
            direct_bare_scalar(counterpart, "closed_borders"))
        relations.append({
            "country_id": other, **name(other),
            **flags, "closed_to_them": flags["closed_borders"], "closed_to_us": flags["counterpart_closed_borders"],
            "truce_id": integer_scalar(block, "truce"),
            "relation_war_ids": integer_values(block, "wars"),
            "observed_war_opponent": other in opponents,
            "source": f"country/{owner}/relations_manager/relation/{other}",
        })
    present = {r["country_id"] for r in relations}
    for other in sorted(opponents - present):
        relations.append({"country_id": other, **name(other),
                          "observed_war_opponent": True, "source": "own active war participants"})
    from iag.stellaris.execution.player_espionage import _networks, _operations, network_exclusion
    from .country_type import country_type
    from .leader_actions import location, scoped_leaders
    posted = {}
    for lid, leader in scoped_leaders(snapshot.index, owner).items():
        post = location(leader)
        if post and post["type"] == "spy_network" and post["assignment"] == "spy_network":
            posted.setdefault(post["id"], []).append(lid)
    operations = _operations(snapshot.index)
    networks = []
    for nid, (target, leader) in _networks(snapshot.index, owner).items():
        raw = snapshot.index.optional_numeric_map("spy_networks")[nid]
        networks.append({
            "spy_network_id": nid, "target_country_id": target, "leader_id": leader,
            "target_country_type": country_type(countries[target]),
            "assignment_blocker": network_exclusion(snapshot.index, owner, target),
            "posted_envoy_ids": posted.get(nid, []),
            "staffed": leader is not None and leader in posted.get(nid, ()),
            "power": direct_bare_scalar(raw, "power"),
            "operations": [{"operation_id": oid, "type": kind, "target_id": dest, "auto_accept": auto}
                           for oid, (network, kind, dest, auto) in operations.items() if network == nid],
        })
    return {
        "spy_networks": networks, **institutions(snapshot.index, owner),
        "schema": "game_diplomacy.v1", "owner_country_id": owner,
        "contacts": relations, "active_war_ids": wars,
        "wars": [war_report(snapshot.index.numeric_map("war")[wid], wid, owner) for wid in wars],
        "treaty_state": {"status": "unknown", "terms": None,
                         "source": "See contacts for recorded pact flags and subject agreements for terms"},
        "evidence_class": "stellaris_saved_state",
        "coverage": {"contacts": "own recorded contact/communications or war participation",
                     "agreements": "own recorded agreements, directional restrictions and active subject terms",
                     "native_legality": "requires separate current Native query"},
    }
