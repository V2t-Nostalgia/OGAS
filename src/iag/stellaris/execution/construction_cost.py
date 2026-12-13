"""Resolve construction cost declarations against one authorized 4.6 save."""
from collections import Counter
from decimal import Decimal

from iag.stellaris.game_knowledge import NUMERIC_RE, normalized_version, parse_clausewitz, SUPPORTED_46_SAVE_RULE_VERSIONS
from iag.stellaris.state.department_action_facts import owned_colony_planet, record_id
from iag.stellaris.state.empire_profiles import owned_arkship_halls


def cost_context(index, country_id, visible, load_plan):
    version = normalized_version(visible.get("game_version"))
    if (version not in SUPPORTED_46_SAVE_RULE_VERSIONS
            or normalized_version(load_plan.game_version) != version):
        return None
    country = dict(parse_clausewitz(index.numeric_map("country").get(country_id) or ""))
    government = dict(country.get("government") or ())
    origin, authority = government.get("origin"), government.get("authority")
    facts = {}
    for field, value in (("origin", origin), ("authority", authority)):
        if isinstance(value, str):
            facts[field] = {"value": value, "source": f"country/{country_id}/government/{field}"}
    original_rules = all(layer.descriptor_path is None for layer in load_plan.layers)
    if original_rules:
        for predicate, field, expected in (
            ("is_wilderness_empire", "origin", "origin_wilderness"),
            ("is_hive_empire", "authority", "auth_hive_mind"),
            ("is_machine_empire", "authority", "auth_machine_intelligence"),
        ):
            if field in facts:
                facts[predicate] = {
                    "value": facts[field]["value"] == expected, "source": facts[field]["source"],
                    "rule": f"common/scripted_triggers/00_scripted_triggers.txt:{predicate}",
                }
    capital = record_id(country.get("capital"))
    nomadic = country.get("is_nomadic")
    if original_rules and nomadic in ("yes", "no"):
        facts["is_nomadic"] = {"value": nomadic == "yes", "source": f"country/{country_id}/is_nomadic={nomadic}"}
    elif (original_rules and nomadic is None and country.get("type") == "default" and origin == "origin_default"
            and capital is not None and owned_colony_planet(index, country_id, capital)
            and owned_arkship_halls(index, country_id, include_without_hall=True) == []):
        facts["is_nomadic"] = {"value": False, "source": {
            "field": f"country/{country_id}/is_nomadic omitted on settled vanilla country",
            "origin": f"country/{country_id}/government/origin=origin_default",
            "capital": f"colony/{capital}/carrier=planet",
            "arkships": "starbase_mgr: no owned military Arkship",
        }}
    modules = dict(country.get("modules") or ())
    economy = dict(modules.get("standard_economy_module") or ())
    resources = economy.get("resources")
    complete_stock = (isinstance(resources, list) and all(
        isinstance(value, str) and NUMERIC_RE.fullmatch(value) and key != "__value__" for key, value in resources))
    stock = ({key: float(value) for key, value in resources} if complete_stock else
             visible.get("domains", {}).get("economy", {}).get("country", {}).get("stockpile", {}))
    return {
        "date": visible["game_date"], "facts": facts,
        "stock": stock, "complete_stock": complete_stock,
    }


def evaluate_cost_condition(expr, facts, *, owner=False):
    """Closed subset of the ordered rule AST. Unsupported branches remain unknown."""
    key, op, value = expr
    if key in {"trigger", "potential", "AND", "OR", "NOT", "NOR"} and op == "=" and isinstance(value, list):
        values = [evaluate_cost_condition(child, facts, owner=owner) for child in value]
        if None in values or not values or (key == "NOT" and len(values) != 1):
            return None
        return {"AND": all(values), "OR": any(values), "NOT": not all(values),
                "NOR": not any(values)}.get(key, all(values))
    if key in {"from", "owner"} and op in {"=", "?="} and isinstance(value, list) and not owner:
        return evaluate_cost_condition(("AND", "=", value), facts, owner=True)
    if owner and op == "=":
        if key in {"is_nomadic", "is_wilderness_empire", "is_hive_empire", "is_machine_empire"} \
                and value in ("yes", "no") and key in facts:
            return facts[key]["value"] == (value == "yes")
        field = {"has_origin": "origin", "has_authority": "authority"}.get(key)
        if isinstance(value, str) and field in facts:
            return facts[field]["value"] == value
    if key == "always" and op == "=" and value in ("yes", "no"):
        return value == "yes"
    return None


def annotate_construction_cost(result, context):
    if context is None or not result.get("instances"):
        return
    facts, stock = context["facts"], context["stock"]
    summary = Counter()
    by_building = {}
    for row in result["instances"]:
        key = row["building"]
        if key in by_building:
            row["cost_assessment"] = by_building[key]
            continue
        branches, rejected, unknown = [], 0, 0
        cost = Counter()
        for branch in row["conditional_cost_vectors"]:
            verdict = evaluate_cost_condition(("AND", "=", branch["when"]), facts) if branch["when"] else True
            if verdict is False:
                rejected += 1
                continue
            if verdict is None:
                unknown += 1
            elif branch["base_cost"] is not None:
                cost.update(branch["base_cost"])
            branches.append({**branch, "applicability": "applies" if verdict is True else "undetermined"})
        unresolved_resources = any("/resources" in item["path"]
                                   and item["reason"] == "parameterized_inline_script"
                                   for item in row.get("evidence", {}).get("unresolved", ()))
        complete = not (unresolved_resources or unknown or not branches
                        or any(branch["base_cost"] is None for branch in branches))
        required = {resource: round(amount, 10) for resource, amount in sorted(cost.items())} if complete else None
        missing, shortfall = [], {}
        for resource, amount in (required or {}).items():
            if amount <= 0:
                continue
            available = stock.get(resource, 0 if context.get("complete_stock") else None)
            if type(available) not in (float, int):
                missing.append(resource)
                continue
            gap = Decimal(str(amount)) - Decimal(str(available))
            if gap > 0:
                shortfall[resource] = float(gap)
        status = ("insufficient" if shortfall else "unknown" if missing or required is None else "covered")
        assessment = {
            "definition_cost": required,
            "saved_stock_comparison": status,
            "shortfall": shortfall,
            "unobserved_stock_resources": missing,
            "excluded_branches": rejected,
            "undetermined_branches": unknown,
            "applied_conditions": [branch["when"] for branch in branches
                                   if branch["applicability"] == "applies" and branch["when"]],
            "final_charge": "unknown",
        }
        if not complete:
            assessment["remaining_branches"] = branches
        by_building[key] = row["cost_assessment"] = assessment
        summary.update({"definitions": 1, status: 1, "excluded_branches": rejected,
                        "undetermined_branches": unknown, "unresolved_vectors": int(not complete)})
    result["cost_assessment"] = {
        "as_of": context["date"], "source": "authorized_save_stockpile_and_effective_rules",
        "stockpile_coverage": ("complete_save_block_missing_resources_are_zero" if context.get("complete_stock")
                              else "partial_missing_resources_are_unknown"),
        "predicate_evidence": facts, "definition_counts": dict(summary),
        "basis": "Distinct returned definitions only. Covered means the pinned stock covers this applicable "
                 "definition cost for one item. Insufficient gives a verified definition-cost shortfall. "
                 "Unknown means the branch, amount or stock is unresolved. Runtime final charges remain unknown.",
    }
