"""Settle only a matching saved player selection, preserving other event clues."""
from collections import Counter

from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id
from iag.stellaris.state.planet_profiles import planet_active_modifiers
from iag.stellaris.state.player_events import (
    event_selection_counts, fields, first_contact_records, player_event_records, scope,
)


def declared_faction_modifiers(index, owner, declared):
    """Read declared modifiers only on factions whose saved country is the actor."""
    result = []
    if not declared:
        return result
    for faction_id, raw in index.optional_numeric_map("pop_factions").items():
        faction = dict(parse_clausewitz(raw, preserve_anonymous=True))
        if record_id(faction.get("country")) != owner:
            continue
        def walk(pairs):
            values = dict(pairs)
            for key, value in pairs:
                if key == "modifier" and isinstance(value, str) and value in declared:
                    result.append({"faction_id":faction_id,"modifier":value,"days_raw":values.get("days")})
                elif isinstance(value, list):
                    walk(value)
        walk(faction.get("timed_modifier") or [])
    return sorted(result, key=lambda row:(row["faction_id"],row["modifier"]))


def scoped_modifier_bindings(event, declared):
    """Resolve explicit script event-target names through the exact saved event scope."""
    targets = {}
    def walk(pairs):
        for key,value in pairs:
            if key == "saved_event_target" and isinstance(value,list):
                row=fields(value)
                identity=record_id(row.get("id"))
                if row.get("name") and row.get("type") and identity is not None:
                    targets.setdefault(row["name"],set()).add((row["type"],identity))
            if isinstance(value,list):walk(value)
    walk(event.get("scope") or [])
    result=[]
    for item in declared:
        path=item["context_path"]
        name=path[-1].removeprefix("event_target:")
        options=targets.get(name,set())
        if len(options)==1:
            kind,identity=next(iter(options))
            result.append({"modifier":item["modifier"],"event_target":name,"scope_type":kind,
                           "scope_id":identity,"operation":item["operation"]})
    return result


def measure_event_choice(target, owner, index, raw_country, proof):
    instance = target["open_event_id"]
    events = player_event_records(index)
    matches = [row for row in events if record_id(row.get("id")) == instance]
    if any(record_id(row.get("country")) != owner for row in matches):
        return None
    selection = event_selection_counts(index, owner, instance, managed=proof.get("managed_empire") is True)
    queued = [
        {"event_key": row["event"], "date": row.get("date"), "saved_event_id": record_id(row.get("id"))}
        for row in events if record_id(row.get("country")) == owner and row.get("event")
    ]
    country = dict(parse_clausewitz(raw_country))
    markers = fields(country.get("flags"))
    module = fields(fields(country.get("modules")).get("standard_economy_module"))
    stockpile = fields(module.get("resources"))
    modifiers = set(planet_active_modifiers(raw_country)) if proof.get("country_modifiers") else set()
    modifier_bindings = (scoped_modifier_bindings(matches[0],proof.get("scoped_modifiers",())) if len(matches)==1 else
                         (proof.get("before") or {}).get("declared_scoped_modifier_bindings",[]))
    faction_targets={(row["scope_id"],row["modifier"]) for row in modifier_bindings if row["scope_type"]=="pop_faction"}
    faction_keys=set(proof.get("faction_modifiers",())) | {marker for _,marker in faction_targets}
    faction_rows=[row for row in declared_faction_modifiers(index,owner,faction_keys)
                  if row["modifier"] in proof.get("faction_modifiers",())
                  or (row["faction_id"],row["modifier"]) in faction_targets]
    event_scope = proof.get("scope") or (scope(matches[0].get("scope")) if len(matches) == 1 else None)
    event_scope = event_scope or (proof.get("before") or {}).get("scope")
    contact = None
    if event_scope and event_scope["type"] == "first_contact":
        projected = next((row for row in first_contact_records(index, owner) if row["id"] == event_scope["id"]), None)
        if projected:
            contact = {key: projected[key] for key in ("id", "stage", "status", "event_key")}
    return {
        "saved_instances": [{"country_id": record_id(row.get("country")), "event_key": row.get("event"),
                             "date": row.get("date")} for row in matches],
        "selection_counts": [{"human": human, "option_index": option, "count": count}
                             for (human, option), count in sorted(selection.items())] if selection is not None else None,
        "declared_followups": [row for row in queued if row["event_key"] in proof.get("followups", [])],
        "declared_country_flags": {key: markers[key] for key in proof.get("country_flags", []) if key in markers},
        "declared_country_modifiers": sorted(modifiers.intersection(proof.get("country_modifiers", []))),
        "declared_faction_modifiers": faction_rows,
        "declared_scoped_modifier_bindings":modifier_bindings,
        "declared_resource_stockpiles_raw": {key: stockpile.get(key) for key in proof.get("resource_keys", [])},
        "scope": event_scope,
        "scoped_first_contact": contact,
    }


def event_choice_transition(target, before, after, proof, *, require_visible_effect=True):
    if before["selection_counts"] is None or after["selection_counts"] is None:
        return None
    # The join uses a scoped live event key or an exact earlier saved instance.
    key = proof.get("event_key")
    original = before["saved_instances"]
    if (not key and len(original) != 1) or len(original) > 1:
        return None
    if original and key and original[0]["event_key"] != key:
        return None
    if after["saved_instances"]:
        return None
    def counts(rows):
        return Counter({(row["human"], row["option_index"]): row["count"] for row in rows})
    prior = counts(before["selection_counts"])
    current = counts(after["selection_counts"])
    added = current - prior
    # A previous selection with the same ID or multiple new records leaves
    # disambiguation open. Removal of a scheduled event alone proves no choice.
    if not prior and sum(added.values()) == 1:
        (human, ordinal), = added
        expected_human = proof.get("human_id")
        managed = proof.get("managed_empire") is True and expected_human == -1
        if (human < 0 and not (managed and human == -1)) or (expected_human is not None and human != expected_human):
            return None
        if ordinal != target["option_index"]:
            return False
        if managed:
            if len(original) != 1:
                return None
        # An explicit empty disclosure leaves the recorded choice as the
        # declared effect. Older receipts without a disclosure keep their grade.
        disclosure = proof.get("effect_disclosure") or {}
        if disclosure.get("known_effects") == []:
            return True
        visible_effect = any(before[key] != after[key] for key in (
            "declared_followups", "declared_country_flags", "declared_country_modifiers",
            "declared_resource_stockpiles_raw"))
        def modifier_presence(state):
            return {(row["faction_id"],row["modifier"]) for row in state.get("declared_faction_modifiers", ())}
        visible_effect = visible_effect or modifier_presence(before) != modifier_presence(after)
        if require_visible_effect and not visible_effect:
            return None
        return True
    return None
