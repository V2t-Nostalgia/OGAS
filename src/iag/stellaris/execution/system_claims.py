"""Exact system-claim intents; only the engine decides legality and cost."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.player_events import fields
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .save_reconciliation import _evidence


ADD = "add_system_claim"


def claim_level(index, system_id, owner):
    raw = index.optional_numeric_map("galactic_object").get(system_id)
    if raw is None or owner not in index.optional_numeric_map("country"):
        return None
    records = fields(parse_clausewitz(raw, preserve_anonymous=True)).get("claims", [])
    levels = [int(row["claims"]) for _, record in records
              if isinstance(record, list) for row in [fields(record)]
              if row.get("owner") == str(owner) and str(row.get("claims", "")).isdigit()]
    if len(levels) > 1:
        return None
    return levels[0] if levels else 0


def _matches(action, target, owner, index):
    level = claim_level(index, target["system_id"], owner)
    return level is not None and (action == ADD or level >= target["claim_count"])


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    if not target:
        return {"candidates": [], "truncated": False}
    from .action_registry import builtin_action_registry
    exact = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    found = _matches(action, exact, saved.actor, saved.snapshot.index)
    return {"candidates": [{"parameters": exact, "evidence": {"basis": "scoped_saved_system"}}] if found else [],
            "truncated": False}


def bindings(action, target, owner, index, catalog=None):
    if not _matches(action, target, owner, index):
        raise ValueError("The claim intent does not match the current saved country and system.")
    operation = "claim_add" if action == ADD else "claim_remove"
    return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant",
                               reference_type="", value=0,
                               text_value=f"{operation}.{target['system_id']}.{target['claim_count']}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "action": action, "target": target, "owner": owner,
            "before": claim_level(saved.snapshot.index, target["system_id"], owner)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("action"), basis.get("target"), basis.get("owner")) == (
        action, target, owner) else None
    after = claim_level(save.get("index") or WorldStateIndex(save["gamestate"]), target["system_id"], owner)
    expected = before + (target["claim_count"] if action == ADD else -target["claim_count"]) if before is not None else None
    passed = before is not None and after == expected
    return _evidence(save, posted, target, {"claim_level_before": before, "claim_level_after": after},
                     True if passed else None, "system_claim_changed" if passed else "system_claim_unconfirmed")
