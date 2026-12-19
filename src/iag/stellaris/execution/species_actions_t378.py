"""Current actor species candidates, exact bindings and declared save receipts.

Only ready operations are in MODELS. An unimplemented aggregate or effect reader
is not converted into a success or an executable generic command.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .native_candidates import relation_unknown_fallback
from .species_targets_t378 import (
    AiRobotSettingsTargetT378, SetDefaultSpeciesRightsTargetT378,
    SetSpeciesRightsTargetT378, SpeciesTargetT378,
    canonical_quantity,
)

RIGHTS = "set_species_rights"
DEFAULT_RIGHTS = "set_default_species_rights"
RESET = "reset_species_rights"
ROBOTS = "set_ai_robot_settings"
DELETE = "delete_species_template"
DEFAULT_SPECIES = "set_default_species"
MODELS = {RIGHTS: SetSpeciesRightsTargetT378, DEFAULT_RIGHTS: SetDefaultSpeciesRightsTargetT378,
          RESET: SpeciesTargetT378, ROBOTS: AiRobotSettingsTargetT378, DEFAULT_SPECIES: SpeciesTargetT378}
COMMANDS = {RIGHTS: "set_species_right_command", DEFAULT_RIGHTS: "set_default_species_right_command",
            RESET: "reset_species_rights_command", ROBOTS: "set_ai_robot_settings_command",
            DEFAULT_SPECIES: "set_default_species_command"}
# These are current rights, not former values or last-changed dates.
RIGHT_FIELDS = ("living_standard", "citizenship", "military_service", "slavery", "purge",
                "population_control", "colonization_control", "migration_control", "subspecies_integration")


def target_for(action, target):
    if action not in MODELS:
        raise ValueError("species_action_not_implemented")
    return MODELS[action].model_validate(target).model_dump(mode="json")


def _one(entries, key, default=None):
    values = [v for k, v in entries if k == key]
    if len(values) > 1:
        raise ValueError(f"species_save_duplicate_field:{key}")
    return values[0] if values else default


def _block(entries, key):
    value = _one(entries, key, [])
    if not isinstance(value, list):
        raise ValueError(f"species_save_expected_block:{key}")
    return value


def _ref(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and int(value) < 0xFFFFFFFF else None


def _ids(entries, key):
    value = _block(entries, key)
    if any(k != "__value__" or _ref(v) is None for k, v in value):
        raise ValueError(f"species_save_expected_refs:{key}")
    refs = [_ref(v) for _, v in value]
    if len(set(refs)) != len(refs):
        raise ValueError(f"species_save_duplicate_refs:{key}")
    return refs


def _current_rights(fields):
    result = {key: _one(fields, key) for key in RIGHT_FIELDS}
    return result if all(isinstance(v, str) and v for v in result.values()) else None


def state(index, owner, *, family=None):
    """Read one authorized country; never scan other countries' species rights."""
    raw = index.numeric_map("country").get(owner)
    if raw is None:
        return None
    fields = parse_clausewitz(raw, preserve_anonymous=True)
    species_db = index.optional_numeric_map("species_db") if family != ROBOTS else {}
    owned = _ids(fields, "owned_species_refs") if family != ROBOTS else []
    live = [ref for ref in owned if species_db.get(ref)]
    module = (_block(_block(fields, "modules"), "standard_species_rights_module")
              if family in (None, RIGHTS, DEFAULT_RIGHTS, RESET) else [])
    explicit, primary = {}, None
    rights_rows = [("primary", _block(module, "primary"))]
    # The current writer stores non-primary bundles in a vector, not as
    # direct siblings of primary/default. Missing that layer silently made
    # every resident alien appear to inherit the default.
    for name, row in _block(module, "species_rights"):
        if name != "__block__" or not isinstance(row, list):
            raise ValueError("species_save_expected_anonymous_rights_record")
        rights_rows.append(("species_rights", row))
    for name, row in rights_rows:
        species = _ref(_one(row, "species_index"))
        if species is None:
            continue
        if species in explicit:
            raise ValueError("species_save_duplicate_rights_identity")
        explicit[species] = _current_rights(row)
        if name == "primary":
            primary = species
    default = _current_rights(_block(module, "default")) if module else None
    ai = _block(fields, "ai") if family in (None, ROBOTS) else []
    robot_values = {}
    for key in ("robot_colonies", "robot_colonies_with_free_buildings"):
        value = _one(ai, key)
        # Presence is required: a missing numeric field is not an observed zero.
        try:
            robot_values[key] = canonical_quantity(value) if isinstance(value, str) and Decimal(value).is_finite() else None
        except (InvalidOperation, ValueError):
            robot_values[key] = None
    flag = _one(ai, "can_build_robots")
    # The engine's AI serializer writes this only when its flag bit is set.
    robot_values["can_build_robots"] = flag == "yes" if flag in (None, "yes", "no") else None
    default_species = {}
    for key, value in (_block(fields, "default_species") if family in (None, DEFAULT_SPECIES) else []):
        base, selected = _ref(key), _ref(value)
        if base is None or selected is None:
            raise ValueError("species_default_map_requires_full_reference_pairs")
        if base in default_species:
            raise ValueError("species_default_map_duplicate_base")
        default_species[base] = selected
    return {"owned": live, "default_species": default_species,
            "species_db": species_db, "default_rights": default, "explicit_rights": explicit,
            "primary_species_id": primary, "robot_settings": robot_values}


def _rights(current, species):
    if species not in current["owned"]:
        return None
    return current["explicit_rights"].get(species, current["default_rights"])


def measure(action, target, owner, index):
    target = target_for(action, target)
    current = state(index, owner, family=action)
    if current is None:
        return None
    if action == ROBOTS:
        result = current["robot_settings"]
        return dict(result) if all(v is not None for v in result.values()) else None
    if action == DEFAULT_SPECIES:
        species = target["species_id"]
        if species not in current["owned"]:
            return None
        raw = current["species_db"][species]
        base_raw = _one(parse_clausewitz(raw, preserve_anonymous=True), "base_ref")
        base = _ref(base_raw) if base_raw is not None else species
        if base is None or not current["species_db"].get(base):
            return None
        return {"base_species_id": base, "preferred_species_id": current["default_species"].get(base, base)}
    if action == DEFAULT_RIGHTS:
        return {"rights": current["default_rights"],
                "template_rights": _rights(current, target["template_species_id"])}
    species = target["species_id"]
    if species not in current["owned"]:
        return None
    result = {"rights": _rights(current, species),
              "has_explicit_rights": species in current["explicit_rights"],
              "default_rights": current["default_rights"],
              "is_primary": species == current["primary_species_id"]}
    if action == RIGHTS:
        result["template_rights"] = _rights(current, target["template_species_id"])
    return result


def _eligible(action, target, before):
    if before is None:
        return False
    if action == ROBOTS:
        return before != target
    if action == DEFAULT_SPECIES:
        return before["preferred_species_id"] != target["species_id"]
    if action in (RIGHTS, DEFAULT_RIGHTS):
        return (before["rights"] is not None and before["template_rights"] is not None
                and before["rights"] != before["template_rights"])
    return (not before["is_primary"] and before["has_explicit_rights"]
            and before["default_rights"] is not None and before["rights"] != before["default_rights"])


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    before = measure(action, target, owner, index)
    if not _eligible(action, target, before):
        raise ValueError("species_target_absent_foreign_or_already_in_effect")
    rows = [NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner)]
    if "species_id" in target:
        rows.append(NativeProbeBinding(field="species", storage_kind="ref", reference_type="CSpecies",
                                       value=target["species_id"]))
    if action in (RIGHTS, DEFAULT_RIGHTS):
        rows.append(NativeProbeBinding(field="species_rights", storage_kind="native_text_value",
                                       reference_type="", value=0,
                                       text_value=str(target["template_species_id"])))
        if action == RIGHTS:
            rows.append(NativeProbeBinding(field="update_date", storage_kind="bool", reference_type="", value=1))
    if action == ROBOTS:
        rows.extend(NativeProbeBinding(field=key, storage_kind="bool" if type(value) is bool else "i64",
                                       reference_type="", value=int(value) if type(value) is bool else int(Decimal(value)*100000))
                    for key, value in target.items())
    return tuple(rows)


def parameters(action):
    if action not in MODELS:
        raise ValueError("species_action_not_implemented")
    # Numeric robot ratios are fixed-point i64 values on the native boundary.
    result = []
    for key, field in MODELS[action].model_json_schema()["properties"].items():
        if field["type"] == "boolean":
            opts = {"type": "boolean"}
        elif field["type"] == "string":
            opts = {"type": "string", "maximum_length": field["maxLength"]}
        else:
            maximum = field.get("maximum", field.get("exclusiveMaximum", 0x100000000)-1)
            opts = {"type": "uint64" if maximum > 0xFFFFFFFF else "uint32",
                    "minimum": field["minimum"], "maximum": maximum}
        result.append(NativeRuntimeParameter(name=key, description=key, required=True, **opts))
    return tuple(result)


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or type(lots) is not int or lots != 1:
        raise ValueError("species_candidate_request_unsupported")
    if definition_key is not None or resource_key is not None:
        raise ValueError("species_candidate_definition_filter_unsupported")
    wanted = target_for(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    rows, scanned = [], 0
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        current = state(index, owner, family=action)
        probes = []
        if wanted is not None:
            probes = [wanted]
        elif current is not None:
            if action == RIGHTS:
                # Both domains retain the actor's saved ownership. Pair proposals
                # use the shared bounded service; they are not Native witnesses.
                domains = tuple(
                    [(0, ((field, ref),)) for ref in current["owned"]]
                    for field in ("species_id", "template_species_id")
                )
                page = relation_unknown_fallback(
                    domains, templated_exhausted=True, assess=lambda _: None,
                    candidate_limit=SCAN_ROW_CAP, search_limit=SCAN_ROW_CAP,
                )
                probes = (dict(values) for _, values in page["tuples"])
            elif action == DEFAULT_RIGHTS:
                probes = ({"template_species_id": ref} for ref in current["owned"])
            elif action in (RESET, DEFAULT_SPECIES):
                probes = ({"species_id": ref} for ref in current["owned"])
            elif action == ROBOTS and where is not None and set(where) == set(MODELS[action].model_fields):
                probes = [where]
        for probe in probes:
            if scanned == SCAN_ROW_CAP:
                break
            scanned += 1
            if not matches_where(probe, where):
                continue
            before = measure(action, probe, owner, index)
            if _eligible(action, probe, before):
                rows.append({"parameters": probe, "evidence": {
                    "ownership": "current_actor_owned_species_or_template",
                    "price_status": "unknown", "time_status": "unknown",
                    "eligibility": "saved_candidate_requires_current_native_validation"}})
            if len(rows) > limit:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": len(rows) > limit or scanned == SCAN_ROW_CAP,
            "scan_rows": scanned, "scan_truncated": scanned == SCAN_ROW_CAP}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    return {"target": target, "owner": owner, "before_game_date": saved.visible["game_date"],
            "snapshot_id": saved.visible["snapshot_id"], "before": measure(action, target, owner, saved.snapshot.index)}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, error = proof.get("before"), None, None
    bound = (proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner) and _eligible(action, target, before))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        except ValueError as exc:
            error = str(exc)
    verdict = None
    if after is not None:
        if action in (RIGHTS, DEFAULT_RIGHTS):
            verdict = True if after["rights"] == before["template_rights"] else None
        elif action == RESET:
            verdict = True if after["rights"] == before["default_rights"] else None
        elif action == ROBOTS:
            verdict = True if after == target else None
        elif action == DEFAULT_SPECIES:
            verdict = True if (after["base_species_id"] == before["base_species_id"]
                               and after["preferred_species_id"] == target["species_id"]) else None
    result = _evidence(save, posted, target, {"before": before, "after": after, "exact_target_binding": bool(bound),
                                            "read_error": error}, verdict,
                       "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if verdict:
        result["effect_stage"] = "species_settings_recorded"
    return result
