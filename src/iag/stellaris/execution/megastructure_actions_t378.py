"""Own-save megastructure probes, exact bindings and declared effect receipts.

Candidates describe sites/objects, not engine feasibility. Technology, placement,
definition conditions and affordability use the existing current Native IsValid.
No saved prerequisite approximation substitutes for that predicate.
"""
from decimal import Decimal, InvalidOperation
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import (
    marked_killed, owned_department_fleet, record_id, saved_stockpile,
)
from iag.stellaris.state.fleet_profiles import repeated_integer
from iag.stellaris.state.state_index import WorldStateIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .megastructure_targets_t378 import TARGET_MODELS
from .native_runtime import NativeProbeBinding

BUILD = "build_megastructure"
UPGRADE = "upgrade_megastructure"
DISMANTLE = "dismantle_megastructure"
ABORT = "abort_dismantle_megastructure"
MODULE = "build_megastructure_module"
REMOVE_MODULE = "dismantle_megastructure_module"
OVERCLOCK = "overclock_megastructure"
TERRAFORM_FLEET = "terraform_fleet"
NULL_REF = 0xFFFFFFFF


def _target(action, target):
    return TARGET_MODELS[action].model_validate(target).model_dump(mode="json")


def _fields(raw):
    return dict(parse_clausewitz(raw, preserve_anonymous=True))


def _block(value):
    return dict(value) if isinstance(value, list) else {}


def _mega(index, owner, object_id):
    raw = index.optional_numeric_map("megastructures").get(object_id)
    if not raw or marked_killed(raw):
        return None
    fields = _fields(raw)
    if record_id(fields.get("owner")) != owner:
        return None
    modules = fields.get("modules")
    # Keep anonymous empty entries: their ordinal is the engine module slot.
    slots = [_block(v) for k, v in modules if k == "__block__"] if isinstance(modules, list) else []
    return {"megastructure_id": object_id, "type": fields.get("type"),
            "upgrade": _block(fields.get("upgrade")), "modules": slots,
            "is_dismantling": fields.get("is_dismantling", "no"),
            "dismantle_progress": fields.get("dismantle_progress"),
            "overclock_type": fields.get("overclock_type")}


def _territory(index, owner):
    systems = {row["system_id"] for row in index.starbase_identities().values()
               if row.get("owner_country_id") == owner}
    return {system: repeated_integer(raw, "planet")
            for system, raw in index.numeric_map("galactic_object").items() if raw and system in systems}


def _site(index, owner, target):
    planets = _territory(index, owner).get(target["system_id"])
    if planets is None:
        return False
    if target["planet_id"] == NULL_REF:
        return True
    raw = index.planets().get(target["planet_id"])
    if not raw or target["planet_id"] not in planets:
        return False
    planet_owner = record_id(_fields(raw).get("owner"))
    return planet_owner is None or planet_owner == owner


def _coordinate(fields):
    try:
        values = _block(fields.get("coordinate"))
        result = []
        for key in ("x", "y"):
            value = Decimal(values[key]) * 100000
            if not value.is_finite() or value != value.to_integral_value() or not -(1 << 63) <= value < 1 << 63:
                return None
            result.append(int(value))
        return dict(zip(("x", "y"), result))
    except (KeyError, TypeError, InvalidOperation):
        return None


def _has_progress(order):
    value = order.get("progress")
    if not isinstance(value,str):
        return False
    try:
        number = Decimal(value)
        return number.is_finite() and number >= 0
    except InvalidOperation:
        return False


def _orders(index, owner, fleet_id, kind="build_megastructure_fleet_order"):
    raw = owned_department_fleet(index, owner, fleet_id)
    if raw is None:
        return None
    fields = _fields(raw)
    result = []
    containers = [fields.get("current_order")]
    queue = fields.get("queued_orders", [])
    if isinstance(queue, list):
        containers.extend(v for k, v in queue if k == "__block__")
    for container in containers:
        order = _block(_block(container).get(kind))
        if order:
            result.append(order)
    return result


def _current(action, index, owner, target):
    if action == TERRAFORM_FLEET:
        raw = index.planets().get(target["planet_id"])
        if not raw:
            return None
        planet_owner = record_id(_fields(raw).get("owner"))
        if planet_owner != owner:
            if planet_owner is not None or not any(target["planet_id"] in planets
                    for planets in _territory(index, owner).values()):
                return None
        orders = _orders(index, owner, target["fleet_id"], "terraform_fleet_order")
        return {"orders": orders} if orders is not None else None
    if action == BUILD:
        if not _site(index, owner, target):
            return None
        orders = _orders(index, owner, target["fleet_id"])
        return {"orders": orders} if orders is not None else None
    return _mega(index, owner, target["megastructure_id"])


def _definitions(saved, family):
    return {node.key: node for _, node in saved.rules.index.effective_roots(family)}


def _members(node, key):
    from iag.rules.saved_department_actions import members
    return members(node, key)


def candidates(action, saved, *, limit=16, target=None, lots=1,
               definition_key=None, where=None, resource_key=None):
    model = TARGET_MODELS[action]
    if type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP or type(lots) is not int or lots != 1:
        raise ValueError("Unsupported megastructure candidate query")
    if resource_key is not None:
        raise ValueError("Megastructure resource impact requires current engine evaluation")
    wanted = _target(action, target) if target is not None else None
    where = validate_where(SimpleNamespace(target_model=model), where)
    rows, truncated = [], False
    key_field = {BUILD: "structure_key", UPGRADE: "structure_key", MODULE: "module_key",
                 REMOVE_MODULE: "expected_module_key", OVERCLOCK: "overclock_key"}.get(action)
    if definition_key is not None and key_field is None:
        raise ValueError("This action has no definition selector")

    def options():
        index, owner = saved.snapshot.index, saved.visible["country_id"]
        # Exact requested placement is validated as-is, including free placement.
        if wanted is not None:
            yield wanted
            return
        if action == TERRAFORM_FLEET:
            for pid in sorted(index.planets()):
                for fid in sorted(index.optional_numeric_map("fleet")):
                    yield {"fleet_id": fid, "planet_id": pid}
            return
        if action == BUILD:
            definitions = _definitions(saved, "megastructures")
            fleets = [fid for fid in sorted(index.optional_numeric_map("fleet"))
                      if owned_department_fleet(index, owner, fid) is not None]
            for system, planets in sorted(_territory(index, owner).items()):
                for pid in planets:
                    coords = _coordinate(_fields(index.planets().get(pid, "")))
                    if coords is None:
                        continue
                    for key, node in definitions.items():
                        if _members(node, "upgrade_from"):
                            continue
                        for fleet in fleets:
                            yield {"fleet_id": fleet, "system_id": system, "planet_id": pid,
                                   "structure_key": key, **coords}
            return
        definitions = _definitions(saved, {UPGRADE: "megastructures", MODULE: "megastructure_modules",
                                           OVERCLOCK: "megastructure_overclock_types"}[action]) \
            if action in {UPGRADE, MODULE, OVERCLOCK} else {}
        for mid in sorted(index.optional_numeric_map("megastructures")):
            current = _mega(index, owner, mid)
            if current is None:
                continue
            base = {"megastructure_id": mid}
            if action in {DISMANTLE, ABORT}:
                yield base
            elif action == UPGRADE:
                for key, node in definitions.items():
                    if current["type"] in _members(node, "upgrade_from"):
                        yield {**base, "structure_key": key}
            elif action == MODULE:
                empty = [i for i, row in enumerate(current["modules"]) if not row.get("type")]
                # Append is an engine capacity probe; do not infer capacity from
                # saved module count or assert that an append is legal.
                for slot in empty + [len(current["modules"])]:
                    for key in definitions:
                        yield {**base, "slot_index": slot, "module_key": key}
            elif action == REMOVE_MODULE:
                for slot, row in enumerate(current["modules"]):
                    if row.get("type"):
                        yield {**base, "slot_index": slot, "expected_module_key": row["type"]}
            else:
                for key in definitions:
                    if key != current["overclock_type"]:
                        yield {**base, "overclock_key": key}

    if saved.same_version:
        for selected in options():
            if not matches_where(selected, where) or (definition_key is not None and selected[key_field] != definition_key):
                continue
            current = _current(action, saved.snapshot.index, saved.visible["country_id"], selected)
            if current is None or not _selection(action, selected, current):
                continue
            if len(rows) == SCAN_ROW_CAP:
                truncated = True
                break
            rows.append({"parameters": selected, "evidence": {"before": current,
                         "eligibility": "requires_current_native_validation",
                         "governance_impact": {"one_time_cost_status": "unknown",
                                               "refund_status": "unknown", "time_status": "unknown"}}})
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or len(rows) > limit,
            "scan_rows": len(rows), "scan_truncated": truncated}


def _selection(action, target, current):
    if action == DISMANTLE:
        return current["is_dismantling"] == "no"
    if action == ABORT:
        return current["is_dismantling"] == "yes"
    if action == UPGRADE:
        return not current["upgrade"]
    if action in {MODULE, REMOVE_MODULE}:
        slot, modules = target["slot_index"], current["modules"]
        if action == MODULE:
            return slot == len(modules) or (slot < len(modules) and not modules[slot].get("type"))
        return slot < len(modules) and modules[slot].get("type") == target["expected_module_key"]
    return True


def parameters(action):
    from .native_runtime import NativeRuntimeParameter
    result=[]
    for name,schema in TARGET_MODELS[action].model_json_schema()["properties"].items():
        if schema["type"]=="string":
            field={"type":"string","maximum_length":schema["maxLength"]}
        else:
            minimum=schema.get("minimum",0)
            maximum=schema.get("maximum",schema.get("exclusiveMaximum",0x100000000)-1)
            field={"type":"int64" if minimum<0 else "uint64" if maximum>0xffffffff else "uint32",
                   "minimum":minimum,"maximum":maximum}
        result.append(NativeRuntimeParameter(name=name,description=name,required=True,**field))
    return tuple(result)

def bindings(action, target, owner, index, catalog=None, *, native_game_date=None):
    target = _target(action, target)
    current = _current(action, index, owner, target)
    if current is None or not _selection(action, target, current):
        raise ValueError("Megastructure target is absent, foreign or changed")
    result = []
    def add(field, kind, value, cls=""):
        text = value if kind == "definition_pointer" else ""
        numeric = 0 if text else int(value)
        result.append(NativeProbeBinding(field=field, storage_kind=kind, reference_type=cls if kind != "definition_pointer" else "",
                                        value=numeric, text_value=text))
    if action == TERRAFORM_FLEET:
        add("fleet", "ref", target["fleet_id"], "CFleet")
        add("planet", "ref", target["planet_id"], "CPlanet")
        add("queue", "i32", 2)
    elif action == BUILD:
        add("fleet", "ref", target["fleet_id"], "CFleet")
        add("type", "definition_pointer", target["structure_key"], "CMegaStructureType")
        add("planet", "ref", target["planet_id"], "CPlanet")
        add("queue", "i32", 2)
        add("coordinate_x", "i64", target["x"])
        add("coordinate_y", "i64", target["y"])
        add("coordinate_height", "i64", 0)
        add("coordinate_origin", "ref", target["system_id"], "CGalacticObject")
        add("coordinate_randomized", "bool", False)
    else:
        field = "object" if action in {UPGRADE, OVERCLOCK} else "megastructure"
        add(field, "ref", target["megastructure_id"], "CMegaStructure")
        if action in {UPGRADE, OVERCLOCK}:
            add("paying_country", "ref", owner, "CCountry")
            add("type", "definition_pointer", target.get("structure_key", target.get("overclock_key")),
                "CMegaStructureType" if action == UPGRADE else "COverclockType")
        elif action in {DISMANTLE, ABORT}:
            add("actor", "ref", owner, "CCountry")
        else:
            add("slot", "i32", target["slot_index"])
            if action == MODULE:
                if type(native_game_date) is not int or not 0 <= native_game_date <= 0xFFFFFFFF:
                    raise ValueError("Module construction needs the current Native game date")
                add("module", "definition_pointer", target["module_key"], "CMegaStructureModule")
                add("construction_date", "game_date32", native_game_date)
    return tuple(result)


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    result = {"owner": owner, "target": target,
              "before": _current(action, saved.snapshot.index, owner, target)}
    quote = proof.get("quoted_refund_native_fixed")
    if action == REMOVE_MODULE and isinstance(quote, dict) and all(
            isinstance(k,str) and type(v) is int and v >= 0 for k,v in quote.items()):
        stock = saved_stockpile(saved.snapshot.index.numeric_map("country").get(owner,""))
        if stock is not None:
            result["refund"] = {"quote":quote, "before":{k:str(stock.get(k,0)) for k in quote}}
    return result


def quote_data(validation):
    """Project the optional current engine refund state; never infer a rate."""
    state = validation.native_cost_state or {}
    quote = state.get("refund_native_fixed") if state.get("schema") == "ogas.megastructure_refund.v1" else None
    return {"refund_native_fixed":quote, "refund_scale":100000,
            "refund_status":"current_engine" if quote is not None else "unknown",
            "time":None, "time_status":"unknown"}


def _refund_check(proof, index, owner):
    refund = proof.get("refund")
    if not refund:
        return None
    stock = saved_stockpile(index.numeric_map("country").get(owner,""))
    if stock is None:
        return {"quoted_native_fixed":refund["quote"],"exact_match":None}
    delta = {key:(stock.get(key,Decimal(0))-Decimal(refund["before"][key]))*100000
             for key in refund["quote"]}
    return {"quoted_native_fixed":refund["quote"],
            "observed_credit_native_fixed":{k:str(v) for k,v in delta.items()},
            "exact_match":all(delta[k]==amount for k,amount in refund["quote"].items())}


def _matching_order(order, target):
    coordinate = _block(order.get("coordinate"))
    planet = record_id(order.get("planet"))
    if order.get("type") != target["structure_key"] or (planet if planet is not None else NULL_REF) != target["planet_id"]:
        return False
    return (_coordinate(order) == {"x": target["x"], "y": target["y"]}
            and record_id(coordinate.get("origin")) == target["system_id"])


def _declared(action, target, before, after):
    if action == TERRAFORM_FLEET:
        return any(record_id(row.get("planet")) == target["planet_id"]
                   and _has_progress(row) and row not in before["orders"]
                   for row in after["orders"])
    if action == BUILD:
        return any(_matching_order(row, target) and row not in before["orders"] for row in after["orders"])
    if action == UPGRADE:
        return (not before["upgrade"] and after["upgrade"].get("upgrade_to") == target["structure_key"]
                and _has_progress(after["upgrade"]))
    if action in {DISMANTLE, ABORT}:
        return (before["is_dismantling"] == ("yes" if action == ABORT else "no")
                and after["is_dismantling"] == ("no" if action == ABORT else "yes"))
    if action == OVERCLOCK:
        return after["overclock_type"] == target["overclock_key"] and before["overclock_type"] != after["overclock_type"]
    slot = target["slot_index"]
    old = before["modules"][slot] if slot < len(before["modules"]) else {}
    new = after["modules"][slot] if slot < len(after["modules"]) else {}
    if action == MODULE:
        return not old.get("type") and new.get("type") == target["module_key"] and new.get("construction_date") is not None
    return old.get("type") == target["expected_module_key"] and not new.get("type")


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    after = _current(action, index, owner, target)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified = None
    if (before is not None and after is not None and proof.get("owner") == owner and proof.get("target") == target
            and all(dates) and dates[1] >= dates[0] and _declared(action, target, before, after)):
        verified = True
    observed = {"before": before, "after": after}
    if action == REMOVE_MODULE and proof.get("owner") == owner and proof.get("target") == target:
        refund = _refund_check(proof,index,owner)
        if refund is not None:
            observed["refund_check"] = refund
    return _evidence(save, posted, target, observed, verified,
                     action + "_saved" if verified else "megastructure_effect_unconfirmed")
