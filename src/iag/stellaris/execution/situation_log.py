"""Player-owned situation log entries and their saved visibility settings."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import optional_section
from iag.stellaris.state.player_events import owned_first_contacts
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .save_reconciliation import _evidence


def _states(action, index, owner):
    country = index.optional_numeric_map("country").get(owner)
    if not country:
        return {}
    setting = "pinned" if action.startswith("pin_") else "track"
    if action.endswith("_first_contact"):
        return {identity: row.get(setting) == "yes" for identity, row in owned_first_contacts(index, owner)
                if row.get("status") == "in_progress"}
    events = parse_clausewitz(optional_section(country, "events"))
    chains = (dict(row) for kind, row in events if kind == "event_chain" and isinstance(row, list))
    return {row["event_chain"]: row.get(setting) == "yes" for row in chains if row.get("event_chain")}


def _field(action):
    return "first_contact_id" if action.endswith("_first_contact") else "event_chain"


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    states = _states(action, saved.snapshot.index, saved.actor)
    rows = []
    for identity, current in states.items():
        parameters = {_field(action): identity, "enabled": not current}
        if where and any(parameters.get(key) != value for key, value in where.items()):
            continue
        if target is None or parameters == target:
            rows.append({"parameters": parameters, "evidence": {"basis": "player_situation_log"}})
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    identity = target[_field(action)]
    current = _states(action, index, owner).get(identity)
    if current is None or current == target["enabled"]:
        raise ValueError("The selected entry or its current state no longer matches the situation log.")
    setting = "pinned" if action.startswith("pin_") else "track"
    selector = f"{setting}.{identity}.{int(target['enabled'])}"
    return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant",
                               reference_type="", value=0, text_value=selector),)


def effect_basis(action, target, owner, saved, **proof):
    states = _states(action, saved.snapshot.index, owner)
    return {**proof, "action": action, "target": target, "owner": owner, "before": states.get(target[_field(action)])}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    matches = basis.get("owner") == owner and basis.get("target") == target and basis.get("action") == action
    before = basis.get("before") if matches else None
    after = _states(action, save.get("index") or WorldStateIndex(save["gamestate"]), owner).get(target[_field(action)])
    verified = before is not None and before != after == target["enabled"]
    return _evidence(save, posted, target, {"before": before, "after": after}, True if verified else None,
                     "situation_log_setting_changed" if verified else "situation_log_setting_unconfirmed")
