"""Allowlisted selected-country species and megastructure saved observations."""
from __future__ import annotations

from copy import deepcopy
from decimal import Decimal, InvalidOperation

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.execution.species_actions_t378 import (
    state as rights_state, _rights, _one, _block, _ref, RIGHT_FIELDS,
)
from iag.stellaris.execution.species_templates_t378 import catalog as template_catalog
from iag.stellaris.execution.species_templates_t378_copy import configuration, owned
from iag.stellaris.execution.species_scope_t378 import scopes
from iag.stellaris.execution.megastructure_actions_t378 import _mega

PARITY = {
    "species": ["stellaris_get_species", "stellaris_get_species_modification_info"],
    "megastructure": ["stellaris_get_megastructure", "stellaris_get_buildable_megastructures"],
}
RIGHT_DATES = (
    "last_changed_citizenship_type", "last_changed_military_service_type",
    "last_changed_slavery_type", "last_changed_purge_type",
    "last_changed_living_standard", "last_changed_colonization_control",
    "last_changed_population_control", "last_changed_migration_control",
)


def scalar(value):
    return value if isinstance(value, str) else None


def number(value):
    if not isinstance(value, str):
        return None
    try:
        value = Decimal(value)
    except InvalidOperation:
        return None
    return str(value) if value.is_finite() else None


def flag(value):
    return {"yes": True, "no": False}.get(value) if isinstance(value, str) else None


def _missing(family):
    if family == "species":
        return ["current_native_species_modification_predicates",
                "current_effective_trait_points_and_slots",
                "current_selectable_trait_menu", "current_rights_eligibility_and_cooldowns",
                "current_modification_project_quote_and_time"]
    return ["current_native_buildable_sites_and_definitions",
            "current_upgrade_and_module_eligibility", "current_engine_price_and_eta"]


def species_mega_observations(index, owner, *, snapshot_id, game_date, catalog=None, source="save"):
    if type(owner) is not int or not 0 <= owner < 0xFFFFFFFF or not snapshot_id:
        raise ValueError("selected_country_and_pinned_snapshot_required")
    country_raw = index.numeric_map("country").get(owner)
    if not country_raw:
        raise ValueError("selected_country_missing")
    country = parse_clausewitz(country_raw, preserve_anonymous=True)
    records = []

    def add(family, kind, identity, details, path, *, reference_type=None,
            rule_provenance=None):
        provenance = {"source": source, "snapshot_id": snapshot_id,
            "game_date": game_date, "country_id": str(owner), "path": path,
            "parity_gaps": PARITY[family]}
        if rule_provenance is not None:
            provenance.update(rule_provenance)
        records.append({"kind": kind, "identity": str(identity), "country_id": str(owner),
            "reference_type": reference_type, "details": details,
            "current_engine": {"eligibility": None, "cost": None, "time": None,
                               "missing_evidence": _missing(family)},
            "provenance": provenance})

    current = rights_state(index, owner)
    authorized = set(owned(index, owner) or [])
    templates = template_catalog(index, owner) or []
    country_path = f"country/{owner}"
    modules = _block(_block(country, "modules"), "standard_species_rights_module")
    history = {}
    for name, value in modules:
        if isinstance(value, list) and name not in ("default", "built_species"):
            identity = _ref(_one(value, "species_index"))
            if identity in authorized:
                history[identity] = {key: scalar(_one(value, key)) for key in RIGHT_DATES}
    default_history = {key: scalar(_one(_block(modules, "default"), key)) for key in RIGHT_DATES}
    add("species", "species_rights_defaults", owner, {
        "rights": deepcopy(current["default_rights"]),
        "recorded_last_changes": default_history, "cooldown_expiry": None,
        "right_categories": list(RIGHT_FIELDS),
    }, country_path + "/modules/standard_species_rights_module/default",
        reference_type="CCountry")
    colony_scopes = list(scopes(index, owner)) if index.optional_section("colony") else []
    for identity in sorted(authorized):
        raw = current["species_db"].get(identity)
        if not raw:
            continue
        fields = parse_clausewitz(raw, preserve_anonymous=True)
        config = configuration(raw)
        # Reuse the complete configuration extractor; project only semantic scalars.
        trait_keys = ([value for key, value in config["traits"]
                       if key == "trait" and isinstance(value, str)] if config else None)
        base = _ref(_one(fields, "base_ref"))
        preferred = current["default_species"].get(base if base is not None else identity)
        add("species", "species", identity, {
            "species_id": identity,
            "memberships": (["owned_species"] if identity in current["owned"] else [])
                + (["template"] if identity in templates else []),
            "is_primary": identity == current["primary_species_id"],
            "base_species_id": base if base in authorized else None,
            "recorded_preferred_species_id": preferred if preferred in authorized else None,
            "class_key": scalar(config["class"]) if config else None,
            "portrait_key": scalar(config["portrait"]) if config else None,
            "trait_keys": trait_keys,
            "rights": deepcopy(_rights(current, identity)),
            "rights_source": ("explicit" if identity in current["explicit_rights"]
                else "country_default" if identity in current["owned"] else "not_recorded_for_template"),
            "recorded_last_changes": history.get(identity),
            "cooldown_expiry": None,
            "owned_colony_scopes": [
                {"colony_id": row["source_colony_id"], "planet_id": row["planet_id"]}
                for row in colony_scopes if row["species_id"] == identity],
            "modification_ability": {"can_modify": None, "effective_trait_points": None,
                "effective_trait_slots": None, "selectable_trait_keys": None,
                "evidence": "saved_actor_membership_traits_and_colony_scopes_only"},
        }, f"{country_path}/owned_species_refs + species_templates_ref + species_db/{identity}",
            reference_type="CSpecies")
    add("species", "species_catalog_status", owner, {
        "owned_species_ids": list(current["owned"]),
        "template_species_ids": [identity for identity in templates if current["species_db"].get(identity)],
        "template_catalog_semantics": "actor_species_templates_ref",
        "default_species_map": [
            {"base_species_id": base, "preferred_species_id": selected}
            for base, selected in current["default_species"].items()
            if base in authorized and selected in authorized],
    }, country_path + "/owned_species_refs + species_templates_ref + default_species",
        reference_type="CCountry")

    owned_mega = []
    for identity in sorted(index.optional_numeric_map("megastructures")):
        row = _mega(index, owner, identity)
        if row is None:
            continue
        owned_mega.append(identity)
        fields = parse_clausewitz(index.optional_numeric_map("megastructures")[identity],
                                  preserve_anonymous=True)
        upgrade = row["upgrade"]
        add("megastructure", "megastructure", identity, {
            "megastructure_id": identity, "type_key": scalar(row["type"]),
            "construction_progress_recorded": number(_one(fields, "construction_progress")),
            "days_done_recorded": number(_one(fields, "days_done")),
            "halted_recorded": flag(_one(fields, "halted")),
            "is_dismantling_recorded": flag(_one(fields, "is_dismantling")),
            "dismantle_progress_recorded": number(row["dismantle_progress"]),
            "upgrade": {
                "target_key": scalar(upgrade.get("upgrade_to")),
                "progress_recorded": number(upgrade.get("progress")),
                "days_done_recorded": number(upgrade.get("days_done")),
                "halted_recorded": flag(upgrade.get("halted")),
            } if upgrade else None,
            "modules": [{"slot_index": ordinal, "type_key": scalar(module.get("type")),
                         "active_recorded": flag(module.get("is_active")),
                         "construction_date": scalar(module.get("construction_date")),
                         "progress_recorded": number(module.get("progress"))}
                        for ordinal, module in enumerate(row["modules"])]
                if isinstance(_one(fields, "modules"), list) else None,
            "overclock_key": scalar(row["overclock_type"]),
            "estimated_completion_days": None,
            "progress_semantics": "literal_saved_units_not_percentage_or_eta",
            "definition_upgrade_links": [], "eligible_upgrade_keys": None,
            "eligible_module_keys": None,
        }, f"megastructures/{identity} owner={owner}", reference_type="CMegaStructure")
    add("megastructure", "megastructure_catalog_status", owner, {
        "owned_megastructure_ids": owned_mega,
        "collection_recorded": bool(index.optional_section("megastructures")),
        "buildable_menu": None, "legal_placements": None,
    }, "megastructures/current_owner", reference_type="CCountry")

    rules = deepcopy(catalog) if catalog is not None else {
        "status": "unavailable", "definitions": [], "current_menu": None}
    rules.pop("source_hashes", None)
    definitions = rules.pop("definitions", [])
    for definition in definitions:
        kind = definition["kind"]
        family = "megastructure" if kind.startswith("megastructure") else "species"
        add(family, kind + "_definition", definition["key"], deepcopy(definition["details"]),
            definition["provenance"]["relative_path"], rule_provenance=definition["provenance"])
        if kind == "megastructure":
            for record in records:
                if (record["kind"] == "megastructure"
                        and record["details"]["type_key"] in definition["details"]["upgrade_from_keys"]):
                    record["details"]["definition_upgrade_links"].append({
                        "target_key": definition["key"],
                        "authority": "rule_upgrade_from_relation_not_current_eligibility",
                        "provenance": deepcopy(definition["provenance"])})
    for family in PARITY:
        add(family, family + "_definition_catalog_status", owner, deepcopy(rules),
            "definition_catalog_provenance", reference_type="CCountry")
    return {"schema": "ogas.species_mega_observations.v1", "country_id": str(owner),
            "snapshot_id": snapshot_id, "game_date": game_date, "records": records}
