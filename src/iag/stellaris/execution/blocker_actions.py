"""Owned blocker probes, exact request basis and separate queue/completion proof.

SPDX-FileCopyrightText: 2026 Nostalgia and Imperial Auto Governor contributors
SPDX-License-Identifier: GPL-3.0-only
Adapted from OGAS actions-player@ce35867402487b45414d959ab629845a5017946d,
src/iag/stellaris/execution/blocker_actions.py. The save lexer/scope semantics
follow the T-329 repaired S-1/tools/compare_player_saves.py and
S-2/tools/full_save_delta.py: comments, escaped quotes, ordered entries and
raw scalar spelling are preserved; no ID correlation or value rewriting.

Saved candidates are probes, never current eligibility or an engine quote.
4.6.2 qualification and product registration remain parent-owned and pending.
"""
from __future__ import annotations

import functools
import re
from dataclasses import dataclass
from types import SimpleNamespace

from iag.core.campaign_strategy import game_date_parts
from .blocker_native_bindings import ClearBlockerTarget, bindings
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where

ACTION = "clear_blocker"
_SPEC = SimpleNamespace(target_model=ClearBlockerTarget)
_TOKEN_RE = re.compile(
    r'(?P<ws>\s+)|(?P<comment>\#[^\n]*)|(?P<quoted>"(?:[^"\\]|\\.)*")'
    r'|(?P<op><=|>=|[<>=])|(?P<brace>[{}])|(?P<bare>[^\s{}="#]+)'
)
_ID_RE = re.compile(r"[0-9]+")
_NUMBER_RE = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")


@dataclass
class _Scope:
    text: str
    entries: list

    def one(self, key):
        values = [value for name, value in self.entries if name == key]
        if len(values) > 1:
            raise ValueError(f"Ambiguous duplicate save field: {key}")
        return values[0] if values else None


def _parse_record(text):
    """Strict T-329 lexical semantics, retaining raw text for indexed records."""
    tokens = []
    cursor = 0
    for match in _TOKEN_RE.finditer(text):
        if match.start() != cursor:
            raise ValueError(f"Unrecognized or unterminated save token at offset {cursor}")
        cursor = match.end()
        if match.lastgroup in {"ws", "comment"}:
            continue
        if match.lastgroup == "op" and match.group() != "=":
            raise ValueError(f"Unsupported save operator at offset {match.start()}")
        tokens.append((match.group(), match.start(), match.end()))
    if cursor != len(text):
        raise ValueError(f"Unrecognized or unterminated save token at offset {cursor}")

    def scope(pos, start, nested):
        entries = []
        while pos < len(tokens):
            token, begin, end = tokens[pos]
            if token == "}":
                if not nested:
                    raise ValueError("Unbalanced closing save brace")
                return _Scope(text[start:begin], entries), pos + 1
            if token == "{":
                value, pos = scope(pos + 1, end, True)
                entries.append((None, value))
                continue
            if token == "=":
                raise ValueError("Save assignment without a key")
            pos += 1
            if pos < len(tokens) and tokens[pos][0] == "=":
                pos += 1
                if pos == len(tokens) or tokens[pos][0] in {"}", "="}:
                    raise ValueError("Save assignment without a value")
                if tokens[pos][0] == "{":
                    value, pos = scope(pos + 1, tokens[pos][2], True)
                else:
                    value = tokens[pos][0]
                    pos += 1
                entries.append((_string(token), value))
            else:
                entries.append((None, token))
        if nested:
            raise ValueError("Unbalanced opening save brace")
        return _Scope(text[start:], entries), pos

    result = scope(0, 0, False)[0]
    scope = None  # Break the recursive closure and release its token stream.
    return result


# Country records change every tick and contain thousands of nested scopes.
# Keep recent reads separate from the reusable colony, job and deposit records.
_parse_small = functools.lru_cache(maxsize=4096)(_parse_record)
_parse_large = functools.lru_cache(maxsize=8)(_parse_record)


def _parse(text):
    if len(text) <= 8192:
        return _parse_small(text)
    if len(text) <= 1024 * 1024:
        return _parse_large(text)
    return _parse_record(text)


def _string(raw):
    return raw[1:-1] if isinstance(raw, str) and raw.startswith('"') and raw.endswith('"') else raw


def _id(raw):
    return int(raw) if isinstance(raw, str) and _ID_RE.fullmatch(raw) and int(raw) < 0xFFFFFFFF else None


def _section(scope, key):
    value = scope.one(key)
    if value is not None and not isinstance(value, _Scope):
        raise ValueError(f"Expected save block: {key}")
    return value


def _refs(scope, key, *, required=False):
    block = _section(scope, key)
    if block is None:
        return None if required else []
    result = []
    for name, value in block.entries:
        ref = _id(value)
        if name is not None or ref is None:
            raise ValueError(f"Expected raw object reference in {key}")
        result.append(ref)
    return result


class BlockerSaveIndex:
    """Receipt-local index using lexical blocks instead of brace/line counting."""

    def __init__(self, text):
        self.root = _parse(text)

    @staticmethod
    def _map(scope):
        result = {}
        for key, value in scope.entries:
            ref = _id(key)
            if ref is None:
                continue
            if ref in result:
                raise ValueError(f"Duplicate save object: {ref}")
            if not isinstance(value, _Scope) and value != "none":
                raise ValueError(f"Invalid save object: {ref}")
            result[ref] = value.text if isinstance(value, _Scope) else None
        return result

    def numeric_map(self, name):
        section = _section(self.root, name)
        if section is None:
            raise ValueError(f"Missing save section: {name}")
        return self._map(section)

    def optional_numeric_map(self, name):
        section = _section(self.root, name)
        return {} if section is None else self._map(section)

    def planets(self):
        section = _section(self.root, "planets")
        if section is None:
            raise ValueError("Missing planets save section")
        nested = _section(section, "planet")
        return self._map(nested if nested is not None else section)

    def _construction(self, manager, collection):
        section = _section(self.root, "construction")
        section = _section(section, manager) if section is not None else None
        section = _section(section, collection) if section is not None else None
        return {} if section is None else self._map(section)

    def construction_queues(self):
        return self._construction("queue_mgr", "queues")

    def construction_items(self):
        return self._construction("item_mgr", "items")


def _target(action, target):
    if action != ACTION:
        raise ValueError("Unsupported blocker clearing action")
    return ClearBlockerTarget.model_validate(target).model_dump(mode="json")


def _owned_colony(index, owner, colony_id):
    raw = index.numeric_map("colony").get(colony_id)
    if not raw:
        return None
    colony = _parse(raw)
    if colony.one("killed") == "yes":
        return None
    carrier = _section(colony, "carrier")
    planet_id = _id(carrier.one("reference")) if carrier and _string(carrier.one("type")) == "planet" else None
    raw_planet = index.planets().get(planet_id)
    if not raw_planet:
        return None
    planet = _parse(raw_planet)
    if (_id(planet.one("owner")) != owner or _id(planet.one("colony")) != colony_id
            or planet.one("killed") == "yes"):
        return None
    return planet_id, planet


def _deposit(index, deposit_id):
    raw = index.optional_numeric_map("deposit").get(deposit_id)
    if not raw:
        return None
    fields = _parse(raw)
    holder = _section(fields, "deposit_holder")
    kind = _string(fields.one("type"))
    if not isinstance(kind, str) or holder is None or holder.one("type") != "0":
        return None
    return {"type": kind, "planet_id": _id(holder.one("id")),
            "swap_type": _string(fields.one("swap_type"))}


def _number(raw):
    return float(raw) if isinstance(raw, str) and _NUMBER_RE.fullmatch(raw) else None


def measure(action, target, owner, index):
    target = _target(action, target)
    owned = _owned_colony(index, owner, target["colony_id"])
    if owned is None:
        return None
    planet_id, planet = owned
    refs = _refs(planet, "deposits", required=True)
    if refs is None:
        return None
    present = target["deposit_id"] in refs
    deposit = _deposit(index, target["deposit_id"])
    # A dangling reference or wrong holder is unreadable, not proof of removal.
    if present and (deposit is None or deposit["planet_id"] != planet_id):
        return None
    queue_id = _id(planet.one("build_queue"))
    raw_queue = index.construction_queues().get(queue_id)
    if not raw_queue:
        return None
    queue = _parse(raw_queue)
    location = _section(queue, "location")
    if (_id(queue.one("owner")) != owner or _string(queue.one("type")) != "planet"
            or location is None or _id(location.one("id")) != planet_id):
        return None
    records = index.construction_items()
    items = []
    for item_id in _refs(queue, "items"):
        raw_item = records.get(item_id)
        if not raw_item:
            return None
        item = _parse(raw_item)
        payload = _section(item, "buildable_clear_deposit_blocker")
        if payload is None:
            continue
        selected = {"colony_id": _id(payload.one("planet")), "deposit_id": _id(payload.one("deposit"))}
        if selected != target:
            continue
        if _id(item.one("paying_country")) != owner or _id(item.one("queue")) != queue_id:
            return None
        resources = _section(item, "resources")
        amounts = None
        if resources is not None:
            amounts = {}
            for key, value in resources.entries:
                if key is None or key in amounts or _number(value) is None:
                    raise ValueError("Invalid saved construction resource amount")
                amounts[key] = _number(value)
        items.append({"item_id": item_id, "progress": _number(item.one("progress")),
                      "progress_needed": _number(item.one("progress_needed")), "resources": amounts})
    return {"planet_id": planet_id, "queue": queue_id, "deposit_present": present,
            "deposit_type": deposit["type"] if present else None,
            "swap_type": deposit["swap_type"] if present else None,
            "global_deposit": deposit, "queue_items": items,
            "pending_target_items": [row["item_id"] for row in items]}


def _blocker_definitions(saved):
    from iag.rules.saved_department_actions import disabled, members

    result = {}
    rules_index = getattr(getattr(saved, "rules", None), "index", None)
    if rules_index is None:
        return result
    for source, node in rules_index.effective_roots("deposits"):
        category = node.scalar("category") or ""
        if category != "deposit_cat_blockers" and not category.startswith("deposit_cat_blockers_"):
            continue
        if disabled(node) or any(block.scalar("always") == "no" for block in node.all("can_be_cleared")):
            continue
        result[node.key] = {"rule": f"{source.relative_path}:{node.line}", "category": category,
                            "prerequisites": sorted(members(node, "prerequisites"))}
    return result


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if action != ACTION or type(lots) is not int or lots != 1 or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP:
        raise ValueError("Unsupported blocker clearing query")
    if definition_key is not None or resource_key is not None:
        raise ValueError("Blocker clearing has no definition or resource-impact filter")
    where = validate_where(_SPEC, where)
    wanted = _target(action, target) if target is not None else None
    rows, scanned, truncated = [], 0, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        definitions = _blocker_definitions(saved)
        for colony_id in sorted(index.numeric_map("colony")):
            if wanted is not None and wanted["colony_id"] != colony_id:
                continue
            owned = _owned_colony(index, owner, colony_id)
            if owned is None:
                continue
            refs = _refs(owned[1], "deposits", required=True)
            if refs is None:
                continue
            for deposit_id in refs:
                selected = {"colony_id": colony_id, "deposit_id": deposit_id}
                if (wanted is not None and selected != wanted) or not matches_where(selected, where):
                    continue
                if scanned >= SCAN_ROW_CAP:
                    truncated = True
                    break
                scanned += 1
                deposit = _deposit(index, deposit_id)
                definition = definitions.get(deposit["type"]) if deposit else None
                if definition is None or not set(definition["prerequisites"]) <= saved.known:
                    continue
                before = measure(action, selected, owner, index)
                if before is None or not before["deposit_present"] or before["pending_target_items"]:
                    continue
                rows.append({"parameters": selected, "evidence": {
                    **definition, "blocker_type": deposit["type"], "planet_id": owned[0],
                    "known_technologies_satisfied": definition["prerequisites"],
                    "ownership": "owned_colony_carrier_planet_deposit_membership",
                    "price_status": "unknown", "time_status": "unknown",
                    "monthly_resource_impact_status": "unknown",
                    "eligibility": "owned_save_target_requires_current_native_validation"}})
            if truncated:
                break
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation", "candidates": rows[:limit],
            "truncated": truncated or len(rows) > limit, "scan_rows": scanned, "scan_truncated": truncated}


def quote_data(validation):
    """Project a current validation quote; missing engine data stays unknown."""
    cost, timing = validation.native_cost, getattr(validation, "native_timing", None)
    current = cost is not None and validation.native_cost_source in {"current_engine", "engine_no_cost"}
    return {"price": {key: amount / 100000 for key, amount in cost.items()} if current else None,
            "price_status": validation.native_cost_source if current else "unknown",
            "price_native_fixed": cost if current else None, "price_scale": 100000,
            "price_source": {"kind": validation.native_cost_source, "exact_build": validation.build_id,
                             "static_proof_sha256": validation.native_cost_proof_sha256},
            "time": timing, "time_status": "current_engine" if timing is not None else "unknown",
            "time_unit": "days", "monthly_resource_impact_status": "unknown"}


def basis(action, target, owner, saved, **proof):
    target = _target(action, target)
    return {"before": measure(action, target, owner, saved.snapshot.index), "target": target,
            "owner": owner, "before_game_date": saved.visible["game_date"],
            "snapshot_id": saved.visible["snapshot_id"]}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches

    target = _target(action, target)
    proof = posted.get("department_effect_basis") or {}
    before, after, read_error = proof.get("before"), None, None
    bound = (before is not None and proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner))
    if bound:
        try:
            after = measure(action, target, owner, BlockerSaveIndex(save["gamestate"]))
        except ValueError as error:
            read_error = str(error)
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    verdict, stage = None, None
    if (bound and after is not None and all(dates) and dates[1] >= dates[0]
            and before["planet_id"] == after["planet_id"] and before["deposit_present"]):
        previous = {row["item_id"] for row in before["queue_items"]}
        current = {row["item_id"] for row in after["queue_items"]}
        if before["queue"] == after["queue"] and current - previous:
            verdict, stage = True, "order_recorded"
        removed = not after["deposit_present"]
        changed = (after["deposit_present"] and before["swap_type"]
                   and after["deposit_type"] == before["swap_type"]
                   and after["deposit_type"] != before["deposit_type"])
        if (removed or changed) and not after["queue_items"]:
            verdict, stage = True, "construction_completed"
    observed = {"before": before, "after": after, "exact_target_binding": bound, "read_error": read_error}
    result = _evidence(save, posted, target, observed, verdict,
                       "department_effect_observed" if verdict else "department_effect_remains_unconfirmed")
    if stage:
        result["effect_stage"] = stage
    return result
