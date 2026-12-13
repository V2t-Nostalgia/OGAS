"""Owned ship-design and army facts for the pinned military query workspace."""
from copy import deepcopy
from decimal import Decimal, InvalidOperation

from iag.stellaris.game_knowledge import parse_clausewitz, ship_component_catalog
from iag.stellaris.state.ship_profiles import _design_profile, quoted_value
from iag.stellaris.execution.ship_design_actions_t378 import catalog_state
from iag.stellaris.execution.army_management_t378 import (
    DEPLOY, INCLUDE, _army, _transport, _owned_colony, measure,
)


def _one(entries, key):
    values = [v for k, v in entries if k == key]
    if len(values) > 1:
        raise ValueError("ambiguous saved observation field:" + key)
    return values[0] if values else None


def _number(value):
    if value is None:
        return None
    try:
        result = Decimal(value)
    except (InvalidOperation, TypeError):
        raise ValueError("invalid saved army amount") from None
    if not result.is_finite():
        raise ValueError("nonfinite saved army amount")
    return str(result)


def design_observations(index, owner, *, game_root=None, known_technologies=()):
    """Catalog membership comes only from this country's saved collection."""
    state = catalog_state(index, owner)
    if state is None or state["design_ids"] is None:
        return {"status": "catalog_unobserved", "designs": [], "components": [],
                "component_catalog_status": "unavailable"}
    designs = []
    raw_designs = index.optional_numeric_map("ship_design")
    for identity in state["design_ids"]:
        raw = raw_designs.get(identity)
        if raw is None:
            raise ValueError("owned design catalog entry missing")
        designs.append({
            **_design_profile(identity, raw,
                              automatic_design_enabled=state["automatic_design_enabled"]),
            "role": quoted_value(raw, "role") or "",
            "fleet_specialization_tag": quoted_value(raw, "fleet_specialization_tag") or "",
            "authority": "owned_saved_design",
        })
    known = set(known_technologies)
    components = []
    if game_root is not None:
        for rule in ship_component_catalog(game_root):
            alternatives = rule["prerequisite_options"]
            prerequisites_met = (not alternatives or
                                 any(set(option) <= known for option in alternatives))
            components.append({
                **deepcopy(rule), "technology_prerequisites_met": prerequisites_met,
                "authority": "installed_rule_and_saved_technology",
                "native_eligibility": None,
            })
    return {"status": "observed", "designs": designs, "components": components,
            "automatic_design_enabled": state["automatic_design_enabled"],
            "component_catalog_status": "installed_rules" if game_root is not None else "unavailable"}


def army_observations(index, owner):
    """Own armies and two reciprocal owned colony/planet setting joins."""
    armies, settings = [], []
    for identity, raw in index.optional_numeric_map("army").items():
        row = _army(index, identity)
        if row is None or row["owner"] != owner:
            continue
        fields = parse_clausewitz(raw)
        armies.append({
            **row, "name": deepcopy(_one(fields, "name")),
            "health": _number(_one(fields, "health")),
            "max_health": _number(_one(fields, "max_health")),
            "morale": _number(_one(fields, "morale")),
            "transport": _transport(index, owner, row),
            "authority": "owned_saved_army",
        })
    for colony_id, raw in index.optional_numeric_map("colony").items():
        if not raw:
            continue
        owned = _owned_colony(index, owner, colony_id)
        if owned is None:
            continue
        target = {"planet_id": owned[0], "colony_id": colony_id}
        deploy, include = (measure(action, target, owner, index) for action in (DEPLOY, INCLUDE))
        if deploy is not None and include is not None:
            settings.append({**target, "deploy_in_orbit": deploy["enabled"],
                             "include_in_army_builder": include["enabled"],
                             "authority": "owned_saved_planet_colony_flags"})
    return {"status": "observed", "armies": armies, "planet_army_settings": settings}


def military_family_observations(snapshot, owner, *, game_root=None, known_technologies=()):
    from iag.stellaris.execution.navigation_actions_t378 import observe
    return {
        "ship_designs": design_observations(snapshot.index, owner, game_root=game_root,
                                            known_technologies=known_technologies),
        "armies": army_observations(snapshot.index, owner),
        "navigation": observe(snapshot.index, owner),
    }
