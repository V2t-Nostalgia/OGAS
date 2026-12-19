"""Owned population resettlement: saved probes, current Native validation and effect proof.

The engine evaluates the resettlement policy and definition eligibility,
including gestalt and robot exemptions; saved candidates are probes only and
the shared Native query publishes currently valid offers. Effects are
attributed through the exact requested group's GROWTH_CAT_RESETTLE counter, never net
population deltas: in the r02 monthly reference the receiver worker group
shrank 2000 -> 1800 through promotion while receiving 100 resettled, and the
source group grew 183 -> 194 while losing 100. Only counters in the posted
calendar month (``current_month_growth_details``) or the immediately
following month (``last_month_growth_details``) are attributable.
The frozen 4.6.1 single-command references transfer 100, capped by source
size. Species totals alone cannot identify that command's source or receiver.
"""
import re

from iag.core.campaign_strategy import game_date_parts, game_month_index
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import marked_killed, owned_colony_planet
from iag.stellaris.state.state_index import WorldStateIndex
from .action_registry import builtin_action_registry
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding

ACTION = "resettle_population"

_DECIMAL_RE = re.compile(r"[0-9]+")
_SIGNED_RE = re.compile(r"-?[0-9]+")


def _target(action, target):
    if action != ACTION:
        raise ValueError("Unsupported population resettlement action")
    return builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")


def _group_refs(index, colony_id):
    raw_colony = index.numeric_map("colony").get(colony_id)
    if not raw_colony:
        return ()
    refs = dict(parse_clausewitz(raw_colony)).get("pop_groups")
    if not isinstance(refs, list):
        return ()
    return tuple(int(ref) for key, ref in refs
                 if key == "__value__" and isinstance(ref, str) and _DECIMAL_RE.fullmatch(ref))


def _group(index, group_id):
    raw = index.optional_numeric_map("pop_groups").get(group_id)
    if not raw:
        return None
    fields = dict(parse_clausewitz(raw))
    key = fields.get("key")
    key = dict(key) if isinstance(key, list) else {}
    species, category = key.get("species"), key.get("category")
    planet, size = fields.get("planet"), fields.get("size")
    if not isinstance(species, str) or not isinstance(category, str) \
            or not isinstance(planet, str) or not isinstance(size, str) \
            or not _DECIMAL_RE.fullmatch(planet) or not _DECIMAL_RE.fullmatch(size) \
            or int(planet) >= 0xFFFFFFFF:
        return None
    return {"group_id": group_id, "species": species, "category": category, "key": key,
            "colony_id": int(planet), "size": int(size), "killed": marked_killed(raw)}


def _live_member(index, colony_id, group_id):
    group = _group(index, group_id)
    if group is None or group["killed"] or group["size"] <= 0 or group["colony_id"] != colony_id:
        return None
    if group_id not in _group_refs(index, colony_id):
        return None
    return group


def _details(section_value):
    if not isinstance(section_value, list):
        return {}
    keys = [value for key, value in section_value if key == "key"]
    values = [value for key, value in section_value if key == "value"]
    return dict(zip(keys, values))


def _resettle_groups(index, colony_ids, species, section):
    """Read object counters for the scoped colonies in one population-table pass.

    Every category contributes because promotion may move pops between
    categories inside the month. Live groups and dead groups carrying a
    RESETTLE counter remain witnesses. An already killed, empty group with
    no such counter can be reclaimed by the next month and contributes
    neither population nor a counter to the baseline.
    """
    groups = []
    refs = {str(cid): _group_refs(index, cid) for cid in colony_ids}
    for group_id, raw in sorted(index.optional_numeric_map("pop_groups").items()):
        if not raw:
            continue
        fields = dict(parse_clausewitz(raw))
        colony = fields.get("planet")
        if colony not in refs:
            continue
        key = fields.get("key")
        key = dict(key) if isinstance(key, list) else {}
        if key.get("species") != str(species):
            continue
        value = _details(fields.get(section)).get("GROWTH_CAT_RESETTLE")
        counter = int(value) if isinstance(value, str) and _SIGNED_RE.fullmatch(value) else 0
        if marked_killed(raw) and fields.get("size") == "0" and counter == 0:
            continue
        groups.append({"group_id": group_id, "key": key, "colony_id": int(colony),
                       "size": fields.get("size"), "killed": marked_killed(raw),
                       "member": group_id in refs[colony], "counter": counter})
    return groups


def _resettle_sum(index, colony_id, species, section):
    groups = _resettle_groups(index, (colony_id,), species, section)
    return {"total": sum(row["counter"] for row in groups),
            "member_group_ids": [row["group_id"] for row in groups], "groups": groups}


def _owned_colonies(index, owner):
    return sorted(colony_id for colony_id in index.numeric_map("colony")
                  if owned_colony_planet(index, owner, colony_id) is not None)


def _other_colony_counters(index, owner, target, key, section):
    """Competing same-key transfers make the requested route indistinguishable."""
    ends = {target["source_colony_id"], target["target_colony_id"]}
    colonies = set(_owned_colonies(index, owner)) - ends
    return {"groups": [row for row in _resettle_groups(index, colonies, key["species"], section)
                       if row["key"] == key]}


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action != ACTION or lots != 1 or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("Unsupported population resettlement query")
    if resource_key is not None:
        raise ValueError("Resettlement monthly resource impact is not a supported resource filter")
    if definition_key is not None:
        raise ValueError("Population resettlement has no rule definition filter")
    spec = builtin_action_registry().get(action)
    wanted = _target(action, target) if target is not None else None
    where = validate_where(spec, where)
    rows = []
    scan_rows = 0
    truncated = False
    if saved.same_version:
        owner = saved.visible["country_id"]
        index = saved.snapshot.index
        colonies = _owned_colonies(index, owner)
        exhausted = False
        for colony in colonies:
            for group_id in _group_refs(index, colony):
                group = _live_member(index, colony, group_id)
                if group is None:
                    continue
                for destination in colonies:
                    if destination == colony:
                        continue
                    selected = {"source_colony_id": colony, "pop_group_id": group_id,
                                "target_colony_id": destination}
                    if wanted is not None and selected != wanted:
                        continue
                    if not matches_where(selected, where):
                        continue
                    if scan_rows >= SCAN_ROW_CAP:
                        truncated = True
                        exhausted = True
                        break
                    scan_rows += 1
                    rows.append({"parameters": selected, "evidence": {
                        "species": group["species"], "category": group["category"],
                        "size": group["size"],
                        "governance_impact": {"changes": "population_resettlement",
                            "one_time_cost_status": "unknown", "time_status": "unknown",
                            "monthly_resource_impact_status": "unknown"}}})
                if exhausted:
                    break
            if exhausted:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation",
            "candidates": rows[:limit], "truncated": truncated or len(rows) > limit,
            "scan_rows": scan_rows, "scan_truncated": truncated}


def bindings(action, target, owner, index, catalog=None):
    target = _target(action, target)
    if _live_member(index, target["source_colony_id"], target["pop_group_id"]) is None:
        raise ValueError("Population group is not a live member of the source colony")
    if owned_colony_planet(index, owner, target["source_colony_id"]) is None:
        raise ValueError("Resettlement source is not an owned colony")
    if owned_colony_planet(index, owner, target["target_colony_id"]) is None:
        raise ValueError("Resettlement destination is not an owned colony")
    # CResettlePopCommand layout: pop CPopGroup+20, target CColony+24, country CCountry+28.
    return (NativeProbeBinding(field="pop", storage_kind="ref", reference_type="CPopGroup",
                               value=target["pop_group_id"]),
            NativeProbeBinding(field="target", storage_kind="ref", reference_type="CColony",
                               value=target["target_colony_id"]),
            NativeProbeBinding(field="country", storage_kind="ref", reference_type="CCountry", value=owner))


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    index = saved.snapshot.index
    group = _live_member(index, target["source_colony_id"], target["pop_group_id"])
    before = None if group is None else {key: group[key] for key in
                                         ("group_id", "species", "category", "key", "colony_id", "size")}
    sums = None
    if group is not None:
        sums = {side: _resettle_sum(index, target[side + "_colony_id"], group["species"],
                                    "current_month_growth_details")
                for side in ("source", "target")}
    return {"before": before, "owner": owner, "target": target,
            "species": None if group is None else group["species"],
            "before_game_date": getattr(saved, "visible", {}).get("game_date"),
            "expected_amount": None if group is None else min(100, group["size"]),
            "other_colony_counters_before": None if group is None else
                _other_colony_counters(index, owner, target, group["key"], "current_month_growth_details"),
            "counter_sums_before": sums}


def _attribution_section(posted_date, save_date):
    post_month, save_month = game_month_index(posted_date), game_month_index(save_date)
    if post_month is None or save_month is None:
        return None
    if save_month == post_month:
        return "current_month_growth_details"
    if save_month == post_month + 1:
        return "last_month_growth_details"
    return None


def _group_counter_deltas(before, after):
    """Compare object counters without borrowing a vanished/reused group's baseline."""
    if "groups" not in before:
        return None
    old = {row["group_id"]: row for row in before["groups"]}
    new = {row["group_id"]: row for row in after["groups"]}
    if old.keys() - new.keys():
        return None
    deltas = {}
    for gid, row in new.items():
        previous = old.get(gid)
        if previous is not None:
            if any(row[key] != previous[key] for key in ("key", "colony_id", "killed", "member")):
                return None
            delta = row["counter"] - previous["counter"]
        else:
            delta = row["counter"]
        if delta:
            if row["killed"] or not row["member"]:
                return None
            deltas[gid] = delta
    return deltas


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    species = proof.get("species")
    sums_before = proof.get("counter_sums_before") or {}
    index = save.get("index") or WorldStateIndex(save["gamestate"])
    section = _attribution_section(posted.get("game_date"), save["date"])
    after_source = _group(index, target["pop_group_id"])
    identity = (after_source is not None and before is not None
                and before["group_id"] == target["pop_group_id"]
                and before["colony_id"] == target["source_colony_id"]
                and after_source["species"] == before["species"]
                and after_source["category"] == before["category"]
                and after_source["key"] == before.get("key")
                and not after_source["killed"]
                and _live_member(index, target["source_colony_id"], target["pop_group_id"]) is not None
                and after_source["colony_id"] == target["source_colony_id"])
    owned = all(owned_colony_planet(index, owner, target[side + "_colony_id"]) is not None
                for side in ("source", "target"))
    observed = {"before": before, "month_window": section,
                "source_group_after": after_source, "owned_colonies_retained": owned}
    verified = None
    if section and before and proof.get("owner") == owner and proof.get("target") == target \
            and species and sums_before.get("source") and sums_before.get("target"):
        sums_after = {side: _resettle_sum(index, target[side + "_colony_id"], species, section)
                      for side in ("source", "target")}
        missing = {side: sorted(set(sums_before[side]["member_group_ids"])
                                - set(sums_after[side]["member_group_ids"]))
                   for side in ("source", "target")}
        deltas = {side: sums_after[side]["total"] - sums_before[side]["total"]
                  for side in ("source", "target")}
        moved = deltas["target"]
        observed.update({"counter_sums_before": sums_before, "counter_sums_after": sums_after,
                         "counter_deltas": deltas, "vanished_member_group_ids": missing,
                         "moved": moved if moved > 0 else 0})
        dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
        within_window = identity and owned and all(dates) and dates[1] >= dates[0] \
            and not missing["source"] and not missing["target"]
        group_deltas = {side: _group_counter_deltas(sums_before[side], sums_after[side])
                        for side in ("source", "target")}
        other_deltas = None if not before.get("key") else _group_counter_deltas(
            proof.get("other_colony_counters_before") or {},
            _other_colony_counters(index, owner, target, before["key"], section))
        amount = proof.get("expected_amount")
        receivers = group_deltas["target"]
        receiver = _live_member(index, target["target_colony_id"], next(iter(receivers))) \
            if receivers and len(receivers) == 1 else None
        bound = (type(amount) is int and amount == min(100, before["size"]) > 0
                 and proof.get("before_game_date") == posted["game_date"]
                 and species == before["species"]
                 and group_deltas["source"] == {target["pop_group_id"]: -amount}
                 and other_deltas == {}
                 and receiver is not None and receiver["key"] == before.get("key")
                 and receivers == {receiver["group_id"]: amount}
                 and deltas == {"source": -amount, "target": amount})
        observed.update({"expected_amount": amount, "group_counter_deltas": group_deltas,
                         "other_colony_group_counter_deltas": other_deltas,
                         "receiver_group_id": None if receiver is None else receiver["group_id"],
                         "exact_group_binding": bool(within_window and bound),
                         "exhausted_group_transfer": False})
        if within_window and bound:
            verified = True
            return _evidence(save, posted, target, observed, verified, "resettle_counters_equal_opposite")
    return _evidence(save, posted, target, observed, verified, "resettlement_unconfirmed")
