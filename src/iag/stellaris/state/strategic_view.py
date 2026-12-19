"""Planner facts scoped to a country's surveys and wars."""
from .fleet_profiles import (anonymous_sections, bare_scalar, direct_bare_scalar, integer_scalar,
                             integer_values, optional_section, quoted_value)
from .extract_game_state import loose_quoted_scalar
from .expansion_profiles import _repeated_quoted, colonization_orders
from iag.stellaris.game_knowledge import planet_class_rule, species_habitability_rule


def expansion_targets(index, owner, systems, root):
    country = index.numeric_map("country")[owner]
    species_id = integer_scalar(country, "founder_species_ref")
    species = index.optional_numeric_map("species_db").get(species_id) or ""
    traits = tuple(_repeated_quoted(optional_section(species, "traits"), "trait"))
    reserved = {row["planet_id"] for row in colonization_orders(index, country)}
    classes = {}
    for system in systems:
        for pid in system.get("surveyed_planet_ids", ()):    # Map-only contacts have no survey.
            if pid in reserved:
                continue
            body = index.planets().get(pid) or ""
            kind = quoted_value(body, "planet_class")
            if not kind or any(integer_scalar(body, field) is not None for field in ("owner", "controller", "colony")):
                continue
            if kind not in classes:
                classes[kind] = planet_class_rule(root, kind).get("colonizable", False)
            if not classes[kind]:
                continue
            yield {"planet_id": pid, "planet_class": kind, "planet_size": integer_scalar(body, "planet_size"),
                   "system_id": system["system_id"], "system": system["display_name"],
                   "system_ownership": system["ownership_status"],
                   "survey": system["survey_status"], "founder_species_id": species_id,
                   "habitability_estimate": species_habitability_rule(root, traits, kind).get("habitability") if species else None,
                   "needs_system_control": not bool(system["owned_by_owner"]),
                   "requires": ["own_starbase", "colony_ship", "current_native_eligibility"]}


def war_report(raw, war_id, owner):
    def side(name):
        participants = [integer_scalar(entry, "country")
                        for entry in anonymous_sections(optional_section(raw, name + "s"))]
        exhaustion = direct_bare_scalar(raw, name + "_war_exhaustion")
        return {"countries": participants, "goal": quoted_value(optional_section(raw, name + "_war_goal"), "type"),
                "exhaustion": float(exhaustion) if exhaustion is not None else None}
    attackers, defenders = side("attacker"), side("defender")
    reports = []
    for battle in anonymous_sections(optional_section(raw, "battles")):
        reports.append({"date": loose_quoted_scalar(battle, "date"), "system_id": integer_scalar(battle, "system"),
                        "attackers": integer_values(battle, "attackers"), "defenders": integer_values(battle, "defenders"),
                        "attacker_victory": bare_scalar(battle, "attacker_victory"),
                        "attacker_losses": integer_scalar(battle, "attacker_losses"),
                        "defender_losses": integer_scalar(battle, "defender_losses")})
    return {"war_id": war_id, "start_date": loose_quoted_scalar(raw, "start_date"),
            "side": "attacker" if owner in attackers["countries"] else "defender",
            "attackers": attackers, "defenders": defenders, "battles": reports}
