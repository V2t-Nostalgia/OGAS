"""Player network ownership, scoped targets, and operation save receipts."""
from iag.stellaris.state.fleet_profiles import integer_scalar, optional_section
from iag.stellaris.state.leader_actions import location, scalar, scoped_leaders
from iag.stellaris.state.planet_profiles import parse_numeric_map
from iag.stellaris.state.state_index import WorldStateIndex

from .native_runtime import NativeProbeBinding
from .save_reconciliation import _evidence


ASSIGN = "establish_spy_network"
START = "gather_spy_network_information"
CANCEL = "cancel_spy_network_operation"
AUTO = "set_espionage_operation_auto_accept"
GATHER = "operation_gather_information"


def _operations(index):
    raw = optional_section(index.optional_section("espionage_operations"), "operations")
    return {identity: (integer_scalar(item, "spy_network"), scalar(item, "type"),
                       integer_scalar(optional_section(item, "target"), "id"),
                       # The operation constructor defaults this bit to on.
                       # The save writer elides yes and writes auto_accept=no.
                       scalar(item, "auto_accept") in (None, "yes"))
            for identity, item in parse_numeric_map(raw).items() if item}


def _networks(index, owner):
    countries = index.optional_numeric_map("country")
    return {identity: (other, integer_scalar(raw, "leader"))
            for identity, raw in index.optional_numeric_map("spy_networks").items()
            if raw and integer_scalar(raw, "owner") == owner and
            (other := integer_scalar(raw, "target")) != owner and countries.get(other)}


def _targets(action, index, owner):
    envoys = [n for n, raw in scoped_leaders(index, owner).items()
              if scalar(raw, "class") == "envoy"] if action == ASSIGN else []
    operations = _operations(index)
    for identity, (other, leader) in _networks(index, owner).items():
        if action == ASSIGN and leader is None:
            for envoy in envoys:
                yield {"spy_network_id": identity, "leader_id": envoy}, other
        elif action == START and leader is not None and not any(
                item[0] == identity for item in operations.values()):
            yield {"spy_network_id": identity, "operation_type_key": GATHER}, other
        elif action in (CANCEL, AUTO):
            for operation, (network, _, _, automatic) in operations.items():
                if network == identity:
                    params = {"spy_network_id": identity, "operation_id": operation}
                    if action == AUTO:
                        params["enabled"] = not automatic
                    yield params, other


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    rows = []
    for parameters, other in _targets(action, saved.snapshot.index, saved.actor):
        if target is not None and parameters != target:
            continue
        if where and any(parameters.get(key) != value for key, value in where.items()):
            continue
        rows.append({"parameters": parameters, "evidence": {
            "basis": "owned_spy_network", "target_country_id": other, "eligibility": "requires_current_engine"}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    other = next((country for item, country in _targets(action, index, owner) if target == item), None)
    if other is None:
        raise ValueError("The selected envoy, network or operation is not available to this country.")
    network = target["spy_network_id"]
    if action == ASSIGN:
        selector = f"spy_network.{target['leader_id']}.{network}"
    elif action == START:
        selector = f"{target['operation_type_key']}.{network}.{other}"
    elif action == AUTO:
        switch = "auto_on" if target["enabled"] else "auto_off"
        selector = f"{switch}.{network}.{target['operation_id']}"
    else:
        selector = f"cancel_operation.{network}.{target['operation_id']}"
    return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant", reference_type="",
                               value=0, text_value=selector),)


def _facts(index, owner, target):
    identity = target["spy_network_id"]
    network = _networks(index, owner).get(identity)
    if not network:
        return None
    other, leader = network
    operations = _operations(index)
    facts = {"country": other, "leader": leader,
             "operations": sorted(n for n, op in operations.items() if op[0] == identity),
             "gather": sorted(n for n, op in operations.items() if op[:3] == (identity, GATHER, other))}
    if "enabled" in target and target["operation_id"] in facts["operations"]:
        facts["auto_accept"] = operations[target["operation_id"]][3]
    return facts


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "action": action, "owner": owner, "target": target,
            "before": _facts(saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    index = WorldStateIndex(save["gamestate"])
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("action"), basis.get("owner"), basis.get("target")) == (
        action, owner, target) else None
    after = _facts(index, owner, target)
    stage = None
    if before and after and before["country"] == after["country"]:
        if action == ASSIGN:
            leader = scoped_leaders(index, owner).get(target["leader_id"])
            if (leader and before["leader"] is None and after["leader"] == target["leader_id"]
                    and location(leader) == {"type": "spy_network", "id": target["spy_network_id"],
                                             "assignment": "spy_network", "position": "0"}):
                stage = "spy_network_staffed"
        elif action == START and set(after["gather"]) - set(before["operations"]):
            stage = "espionage_operation_started"
        elif action == CANCEL and target["operation_id"] in before["operations"] and (
                target["operation_id"] not in _operations(index)):
            stage = "espionage_operation_cancelled"
        elif (action == AUTO and before.get("auto_accept") is (not target["enabled"])
              and after.get("auto_accept") is target["enabled"]):
            stage = "espionage_operation_auto_accept_changed"
    return _evidence(save, posted, target, {"before": before, "after": after},
                     True if stage else None, stage or "espionage_effect_unconfirmed")
