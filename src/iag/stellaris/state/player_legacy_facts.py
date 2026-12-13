"""Exact saved facts for the five legacy player contracts (T-365).

Only an already authorized WorldStateIndex is consumed. Omitted repeated lists
in a present 4.6 country/object are empty; a missing object table is unknown.
No runtime offsets or native authority are inferred from a save.
"""
from __future__ import annotations

import hashlib
import json

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import known_system_ids

AREAS = ("physics", "society", "engineering")
INVALID = 0xFFFFFFFF


def one(entries, key, default=None):
    values = [value for name, value in entries if name == key]
    if len(values) > 1:
        raise ValueError(f"legacy_save_ambiguous_field:{key}")
    return values[0] if values else default


def ids(entries):
    if not isinstance(entries, list) or any(k != "__value__" or not str(v).isdecimal() for k, v in entries):
        raise ValueError("legacy_save_invalid_reference_list")
    result = [int(v) for _, v in entries]
    if len(set(result)) != len(result) or any(v >= INVALID for v in result):
        raise ValueError("legacy_save_invalid_reference_list")
    return sorted(result)


def country(index, owner):
    raw = index.numeric_map("country").get(owner)
    return parse_clausewitz(raw, preserve_anonymous=True) if raw is not None else None


def research(index, owner):
    fields = country(index, owner)
    status = one(fields, "tech_status") if fields is not None else None
    if not isinstance(status, list):
        return None
    levels, pending = {}, None
    for key, value in status:
        if key == "technology":
            pending = value
        elif key == "level" and pending is not None:
            levels[pending] = int(value)
            pending = None
    queues = {}
    for area in AREAS:
        queue = one(status, area + "_queue", [])
        if not isinstance(queue, list) or any(key != "__block__" for key, _ in queue):
            return None
        rows = []
        for _, entry in queue:
            tech, project = one(entry, "technology"), one(entry, "special_project")
            if (tech is None) == (project is None):
                return None
            rows.append({"technology_id": tech, "special_project_id": project,
                         "date": one(entry, "date")})
        queues[area] = rows
    return {"queues": queues, "known_levels": levels}


def restrictions(index, owner):
    fields = country(index, owner)
    if fields is None:
        return None
    systems = index.numeric_map("galactic_object")
    raw = index.numeric_map("country")[owner]
    known = known_system_ids(raw, owner=owner, systems=systems)
    return {"restricted_systems": ids(one(fields, "restricted_systems", [])),
            "known_systems": sorted(known),
            "live_systems": sorted(key for key, block in systems.items() if key in known and block is not None)}


def _fingerprint(entries):
    return hashlib.sha256(json.dumps(entries, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def _template_state(entries):
    # The saved design collection is counted structurally: an unparsed design
    # must never disappear and make a populated template appear empty.
    designs = one(entries, "fleet_template_design", [])
    queued = one(entries, "all_queued", [])
    fleet = one(entries, "fleet")
    size = one(entries, "fleet_size", "0")
    properties = one(entries, "properties", [])
    killed = one(entries, "killed", "no") == "yes" or one(properties, "killed", "no") == "yes"
    if not isinstance(designs, list) or not isinstance(queued, list):
        raise ValueError("legacy_save_invalid_template_collections")
    identity = [(k, v) for k, v in entries if k != "killed"]
    identity = [(k, [(a, b) for a, b in v if a != "killed"] if k == "properties" else v)
                for k, v in identity]
    # Logical retirement alone may add an otherwise empty properties block.
    identity = [(k, v) for k, v in identity if k != "properties" or v]
    return {"lifecycle": "retired" if killed else "live",
            "empty": not designs and not queued and int(size) == 0,
            "design_entries": len(designs), "fleet_id": fleet,
            "human": one(entries, "is_edited_by_human", "no") == "yes",
            "identity_sha256": _fingerprint(identity)}


def templates(index, owner, *, include_ids=()):
    fields = country(index, owner)
    try:
        table = index.section("fleet_template")
        fleets = index.numeric_map("fleet")
    except ValueError:
        return None
    if fields is None:
        return None
    manager = one(fields, "fleet_template_manager", [])
    owned = ids(one(manager, "fleet_template", []))
    scoped = set(owned) | set(include_ids)
    owners = {}
    for actor, raw in index.numeric_map("country").items():
        if raw is None:
            continue
        other = parse_clausewitz(raw, preserve_anonymous=True)
        for reference in ids(one(one(other, "fleet_template_manager", []), "fleet_template", [])):
            if reference in scoped:
                owners.setdefault(str(reference), []).append(actor)
    objects = {}
    for key, entries in parse_clausewitz(table, preserve_anonymous=True):
        if not key.isdecimal():
            raise ValueError("legacy_save_invalid_template_table")
        if key in objects:
            raise ValueError("legacy_save_duplicate_template_id")
        if entries == "none":
            objects[key] = {"lifecycle": "tombstone"}
        elif isinstance(entries, list):
            objects[key] = _template_state(entries)
        else:
            raise ValueError("legacy_save_invalid_template_record")
    # Also exclude any design-free template which still backs a live fleet.
    for obj in objects.values():
        linked = obj.get("fleet_id")
        if linked is not None and int(linked) != INVALID:
            raw = fleets.get(int(linked))
            obj["empty"] = obj["empty"] and raw is not None and not one(
                parse_clausewitz(raw, preserve_anonymous=True), "ships", [])
    for raw in fleets.values():
        if raw is None:
            continue
        fleet = parse_clausewitz(raw, preserve_anonymous=True)
        reference = one(fleet, "fleet_template")
        if reference in objects and one(fleet, "killed", "no") != "yes" and one(fleet, "ships", []):
            objects[reference]["empty"] = False
    # Global allocation membership is needed to reject a reused/foreign ID, but
    # hidden template contents and country ownership never leave this reader.
    seen = sorted(_fingerprint(key) for key in objects)
    return {"owned": owned, "owners": owners,
            "objects": {key: obj for key, obj in objects.items() if int(key) in scoped},
            "seen_reference_hashes": seen}


def live_empty(state, reference, owner):
    if state is None:
        return False
    obj = state["objects"].get(str(reference), {})
    return (reference in state["owned"] and state["owners"].get(str(reference)) == [owner]
            and obj.get("lifecycle") == "live" and obj.get("empty") is True)
