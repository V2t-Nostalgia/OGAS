"""Owned local-governance candidates, bindings and declared save effects."""
from __future__ import annotations
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.department_action_facts import (
    owned_colony_planet, owned_department_fleet, fleet_ships, marked_killed,
)
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .governance_local_t378_targets import COMMANDS, target_data, target_models
from .governance_local_t378_profile import AUTOMATION_SINGLE_RANGE, PENDING_AUTOMATION_DEFAULT
from .native_candidates import relation_unknown_fallback


def one(fields, key, default=None):
    values = [v for k, v in fields if k == key]
    if len(values) > 1:
        raise ValueError("duplicate saved governance field:"+key)
    return values[0] if values else default


def fields(raw):
    return parse_clausewitz(raw or "", preserve_anonymous=True)


def ref(value):
    return int(value) if isinstance(value, str) and value.isdecimal() and int(value) < 0xFFFFFFFF else None


def ids(block):
    return [ref(v) for k, v in block if k == "__value__" and ref(v) is not None]


def flag(value):
    return {"yes": True, "no": False}.get(value)


def owned_sectors(index, owner):
    country = fields(index.numeric_map("country").get(owner))
    owned = ids(one(one(country, "sectors", []), "owned", []))
    result = {}
    for sector in owned:
        raw = index.optional_numeric_map("sectors").get(sector)
        if not raw or marked_killed(raw):
            continue
        row = fields(raw)
        if ref(one(row, "owner")) == owner:
            result[sector] = {"capital": ref(one(row, "local_capital")),
                              "systems": ids(one(row, "systems", [])),
                              "auto_expand": flag(one(row, "auto_expand"))}
    return result


def colony(index, owner, identity):
    owned = owned_colony_planet(index, owner, identity)
    if owned is None:
        return None
    planet_id, planet_raw = owned
    system = ref(one(one(fields(planet_raw), "coordinate", []), "origin"))
    # The carrier's actual system reference is the public colony-to-system join.
    raw = index.numeric_map("colony")[identity]
    if marked_killed(raw):
        return None
    row = fields(raw)
    system_row = fields(index.numeric_map("galactic_object").get(system))
    return {"planet_id": planet_id, "system_id": system,
            "sector_id": ref(one(system_row, "sector")),
            "automation": flag(one(one(row, "automation", []), "enabled"))}


def ship(index, owner, identity):
    raw = index.optional_numeric_map("ships").get(identity)
    if not raw or marked_killed(raw):
        return None
    row = fields(raw)
    fleet_id = ref(one(row, "fleet"))
    fleet = owned_department_fleet(index, owner, fleet_id)
    if fleet is None or identity not in (fleet_ships(index, owner, fleet_id) or []):
        return None
    # Current owner comes from the current fleet, never original_owner.
    data = one(row, "colonization_data")
    if data is None:
        # Execute allocates the complete default value when the pointer is null.
        return {"fleet_id": fleet_id, "designation": None, "automation": PENDING_AUTOMATION_DEFAULT}
    if not isinstance(data, list):
        raise ValueError("expected saved colonization_data block")
    automated = one(data, "automation")
    # The current value constructor initializes +20 to false; serializer omits
    # this default. This is a recovered flag default, not a price assumption.
    return {"fleet_id": fleet_id, "designation": one(data, "designation"),
            "automation": PENDING_AUTOMATION_DEFAULT if automated is None else flag(automated)}


def measure(action, target, owner, index):
    if action == "set_pending_colony_designation":
        return ship(index, owner, target["ship_id"])
    sectors = owned_sectors(index, owner)
    if action == "delete_sector":
        return {"sector_owned": target["sector_id"] in sectors}
    if action == "set_sector_auto_expand":
        selected = sectors.get(target["sector_id"])
        return None if selected is None else {"enabled": selected["auto_expand"]}
    if action == "move_sector_capital":
        selected = sectors.get(target["sector_id"])
        return None if selected is None or colony(index, owner, target["colony_id"]) is None else {
            "capital": selected["capital"]}
    current = colony(index, owner, target["colony_id"])
    if current is None:
        return None
    if action == "set_colony_automation":
        return {"enabled": current["automation"]}
    if action == "create_sector":
        return {"known_sector_ids": list(sectors),
                "sectors_with_capital": [s for s, r in sectors.items() if r["capital"] == target["colony_id"]]}
    if action == "move_capital":
        country = fields(index.numeric_map("country").get(owner))
        return {"capital": ref(one(country, "capital"))}
    if action in ("add_planet_to_sector", "remove_planet_from_sector"):
        return {**current, "target_sector_owned": target["sector_id"] in sectors}
    raise ValueError("unknown local governance action")


def eligible(action, target, before):
    if before is None:
        return False
    if action in ("set_colony_automation", "set_sector_auto_expand"):
        return before["enabled"] is not None and before["enabled"] != target["enabled"]
    if action == "set_pending_colony_designation":
        return before["automation"] is not None and (
            before["designation"], before["automation"]) != (target["designation"], target["automation"])
    if action == "create_sector":
        return not before["sectors_with_capital"]
    if action == "delete_sector":
        return before["sector_owned"]
    if action in ("move_sector_capital", "move_capital"):
        return before["capital"] != target["colony_id"]
    if action == "add_planet_to_sector":
        return before["system_id"] is not None and before["target_sector_owned"] and before["sector_id"] != target["sector_id"]
    if action == "remove_planet_from_sector":
        return before["target_sector_owned"] and before["sector_id"] == target["sector_id"]
    return False


def parameters(action):
    result = []
    for name, item in target_models()[action].model_json_schema()["properties"].items():
        kind = item["type"]
        details = ({"type": "boolean"} if kind == "boolean" else
                   {"type": "string", "maximum_length": item["maxLength"]} if kind == "string" else
                   {"type": "uint32", "minimum": 0, "maximum": 0xFFFFFFFE})
        result.append(NativeRuntimeParameter(name=name, description=name, required=True, **details))
    return tuple(result)


def definitions(saved):
    explicit = getattr(saved, "governance_local_definitions", None)
    if explicit is not None:
        return explicit
    rules = getattr(getattr(saved, "rules", None), "index", None)
    return [node.key for _, node in rules.effective_roots("colony_types")] if rules else []


def candidates(action, saved, **query):
    # Shared limits/filter semantics, imported lazily so offline materialization
    # does not load the global action registry.
    wanted = target_data(action, query["target"]) if query.get("target") is not None else None
    where = query.get("where") or {}
    model = target_models()[action]
    for key, value in where.items():
        if key not in model.model_fields:
            raise ValueError("unknown local-governance target filter:"+key)
        from pydantic import TypeAdapter
        TypeAdapter(model.model_fields[key].rebuild_annotation()).validate_python(value, strict=True)
    owner, index = saved.visible["country_id"], saved.snapshot.index
    sectors = owned_sectors(index, owner)
    colonies = [c for c in index.numeric_map("colony") if colony(index, owner, c) is not None]
    search_truncated = False

    def combinations(**axes):
        nonlocal search_truncated
        # Only the shared service expands unknown relations. Push typed filters
        # into the actor-owned domains before spending the existing scan budget.
        page = relation_unknown_fallback(
            tuple([(0, ((name, value),)) for value in values
                   if name not in where or value == where[name]]
                  for name, values in axes.items()),
            templated_exhausted=True,
            assess=lambda values: None if eligible(
                action, dict(values), measure(action, dict(values), owner, index)
            ) else "relation_rejected",
            candidate_limit=64, search_limit=256,
        )
        search_truncated = page["search_truncated"]
        return (dict(values) for _, values in page["tuples"])

    if wanted is not None:
        domain = [wanted]
    elif action == "set_colony_automation":
        domain = combinations(colony_id=colonies, enabled=(True, False))
    elif action == "set_pending_colony_designation":
        keys = [query["definition_key"]] if query.get("definition_key") else definitions(saved)
        from iag.stellaris.state.fleet_profiles import current_ship_size_evidence
        records = index.optional_numeric_map("ships")
        designs = index.optional_numeric_map("ship_design")
        # Current vanilla colony-ship key is observed through the actual saved
        # implementation -> design -> growth stage, not through original_owner.
        ships = [s for s in records if ship(index, owner, s) is not None
                 and current_ship_size_evidence([s], records, designs)["sizes"] == ["colonizer"]]
        domain = combinations(ship_id=ships, designation=keys, automation=(True, False))
    elif action in ("create_sector", "move_capital"):
        domain = ({"colony_id": c} for c in colonies)
    elif action == "delete_sector":
        domain = ({"sector_id": s} for s in sectors)
    elif action == "set_sector_auto_expand":
        domain = combinations(sector_id=sectors, enabled=(True, False))
    else:
        domain = combinations(colony_id=colonies, sector_id=sectors)
    rows, scanned, inspected, truncated = [], 0, 0, False
    if saved.same_version:
        for value in domain:
            if any(value.get(k) != v for k, v in where.items()):
                continue
            inspected += 1
            if inspected > 256:
                truncated = True
                break
            current = measure(action, value, owner, index)
            if not eligible(action, value, current):
                continue
            scanned += 1
            rows.append({"parameters": value, "evidence": {"before": current,
                         "cost_status": "unknown", "time_status": "unknown"}})
            if scanned >= 64:
                truncated = True
                break
    limit = query.get("limit", 8)
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or search_truncated or len(rows) > limit,
            "scan_rows": scanned, "scan_truncated": truncated or search_truncated}


def bindings(action, target, owner, index, catalog=None):
    target = target_data(action, target)
    current = measure(action, target, owner, index)
    if not eligible(action, target, current):
        raise ValueError("local_governance_target_absent_foreign_or_unchanged")
    def binding(name, kind, value, reference_type="", text_value=None):
        kw = dict(field=name, storage_kind=kind, reference_type=reference_type, value=value)
        if text_value is not None:
            kw["text_value"] = text_value
        return NativeProbeBinding(**kw)
    if action == "set_pending_colony_designation":
        return (binding("ship", "ref", target["ship_id"], "CShip"),
                binding("designation", "definition_pointer", 0, text_value=target["designation"]),
                binding("automation", "bool", int(target["automation"])))
    rows = [binding("country", "ref", owner, "CCountry")]
    if "sector_id" in target:
        rows.append(binding("sector", "ref", target["sector_id"], "CSector"))
    if action == "set_colony_automation":
        rows += [binding("colony", "ref", target["colony_id"], "CColony"),
                 binding("range", "i32", AUTOMATION_SINGLE_RANGE),
                 binding("automated_development", "bool", int(target["enabled"]))]
    elif action in ("add_planet_to_sector", "remove_planet_from_sector"):
        rows.append(binding("system", "ref", current["system_id"], "CGalacticObject"))
    elif action in ("create_sector", "move_sector_capital", "move_capital"):
        rows.append(binding("colony" if action == "move_capital" else "capital", "ref",
                            target["colony_id"], "CColony"))
    return tuple(rows)


def basis(action, target, owner, saved, **proof):
    target = target_data(action, target)
    return {"action": action, "owner": owner, "target": target, "before_game_date": saved.visible["game_date"],
            "before": measure(action, target, owner, saved.snapshot.index)}


def declared_match(action, target, before, after):
    if after is None:
        return None
    if action in ("set_colony_automation", "set_sector_auto_expand"):
        match = after["enabled"] == target["enabled"]
    elif action == "set_pending_colony_designation":
        match = (after["designation"], after["automation"]) == (target["designation"], target["automation"])
    elif action == "create_sector":
        match = bool(set(after["sectors_with_capital"]) - set(before["known_sector_ids"]))
    elif action == "delete_sector":
        match = not after["sector_owned"]
    elif action in ("move_sector_capital", "move_capital"):
        match = after["capital"] == target["colony_id"]
    else:
        match = (after["sector_id"] == target["sector_id"]) == (action == "add_planet_to_sector")
    return True if match else None


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_data(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, verdict = proof.get("before"), None, None
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    bound = (proof.get("action") == action and proof.get("owner") == owner and proof.get("target") == target
             and baseline_date_matches(proof, posted, owner) and eligible(action, target, before))
    if bound and all(dates) and dates[1] >= dates[0]:
        after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]))
        verdict = declared_match(action, target, before, after)
    return _evidence(save, posted, target, {"before": before, "after": after, "exact_target_binding": bound},
                     verdict, "local_governance_declared_effect_observed" if verdict else "local_governance_unconfirmed")


def quote_data(validation, action=None):
    return {"time": None, "time_status": "unknown", "time_unit": "days",
            "governance_local_quote": {"schema": "ogas.governance_local_t378.quote.v1",
                "price_source": validation.native_cost_source,
                "proof_sha256": validation.native_cost_proof_sha256,
                "unavailable_reason": None if validation.native_cost is not None else
                    "current evaluator/debit ABI not established for "+str(action)}}
