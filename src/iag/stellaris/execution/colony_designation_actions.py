"""Owned colony designation probes and exact manual/final save receipts.

The command validator alone cannot establish requested-definition eligibility;
the offer still requires the current Native UI predicate witness.
"""
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.department_action_facts import owned_colony_planet
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding

ACTION = "set_colony_designation"


def _target(action, target):
    if action != ACTION:
        raise ValueError("Unsupported colony designation action")
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def _state(index, owner, colony):
    carrier = owned_colony_planet(index, owner, colony)
    if carrier is None:
        return None
    fields = dict(parse_clausewitz(index.numeric_map("colony")[colony]))
    return {"planet_id": carrier[0], **{key: fields.get(key) for key in
            ("designation", "final_designation", "manual_designation_changed_date")}}


def candidates(action, saved, **query):
    # Saved probes do not establish definition eligibility. windows_department
    # requires the exact current Native UI-predicate witness before an offer.
    if action != ACTION:
        raise ValueError("Unsupported colony designation query")
    return _saved_probes(action, saved, **query)


def _saved_probes(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action != ACTION or lots != 1 or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("Unsupported colony designation query")
    if resource_key is not None:
        raise ValueError("Designation monthly resource impact requires engine evaluation")
    spec = builtin_action_registry().get(action)
    wanted = _target(action, target) if target is not None else None
    where = validate_where(spec, where)
    rows = []
    scan_rows = 0
    truncated = False
    if saved.same_version:
        owner = saved.visible["country_id"]
        definitions = [node.key for _, node in saved.rules.index.effective_roots("colony_types")
                       if not any(block.scalar("always") == "no" for block in node.all("potential"))
                       and (definition_key is None or node.key == definition_key)
                       and (wanted is None or node.key == wanted["designation"])
                       and (not where or "designation" not in where or node.key == where["designation"])]
        locations = []
        for colony in saved.snapshot.index.numeric_map("colony"):
            if wanted is not None and colony != wanted["colony_id"]:
                continue
            if where and "colony_id" in where and colony != where["colony_id"]:
                continue
            current = _state(saved.snapshot.index, owner, colony)
            if current is None:
                continue
            locations.append((colony, current))
        # Spread the shared Native validation budget across colonies.
        for designation in definitions:
            for colony, current in locations:
                selected = {"colony_id": colony, "designation": designation}
                if not matches_where(selected, where) or current["designation"] == designation:
                    continue
                if scan_rows >= SCAN_ROW_CAP:
                    truncated = True
                    break
                scan_rows += 1
                rows.append({"parameters": selected, "evidence": {
                    "current_designation": current["designation"],
                    "governance_impact": {"changes": "colony_designation",
                        "one_time_cost_status": "unknown", "time_status": "unknown",
                        "monthly_resource_impact_status": "unknown"}}})
            if truncated:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or len(rows) > limit,
            "scan_rows": scan_rows, "scan_truncated": truncated}


def bindings(action, target, owner, index, catalog=None):
    target = _target(action, target)
    current = _state(index, owner, target["colony_id"])
    if current is None:
        raise ValueError("Designation target is not an owned colony")
    if current["designation"] == target["designation"]:
        raise ValueError("Colony already has this designation")
    return (NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner),
            NativeProbeBinding(field="colony", storage_kind="ref", reference_type="CColony", value=target["colony_id"]),
            NativeProbeBinding(field="designation", storage_kind="definition_pointer", reference_type="",
                               value=0, text_value=target["designation"]))


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    return {"before": _state(saved.snapshot.index, owner, target["colony_id"]),
            "owner": owner, "target": target}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    after = _state(save.get("index") or WorldStateIndex(save["gamestate"]), owner, target["colony_id"])
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verified = (True if before and after and proof.get("owner") == owner and proof.get("target") == target
                and before.get("designation") != target["designation"]
                and before.get("planet_id") is not None and before["planet_id"] == after["planet_id"]
                and after["designation"] == after["final_designation"] == target["designation"]
                and after["manual_designation_changed_date"] == posted["game_date"]
                and all(dates) and dates[1] >= dates[0] else None)
    return _evidence(save, posted, target, {"before": before, "after": after}, verified,
                     "owned_colony_designation_changed" if verified else "colony_designation_unconfirmed")
