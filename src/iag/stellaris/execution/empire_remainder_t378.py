"""Saved governance candidates, typed bindings, narrowly declared save effects.

Current rules enumerate definitions; they never replace Native eligibility,
ownership, resource pricing or the existing session/Broker authorization lane.
"""
from __future__ import annotations
from itertools import zip_longest
from types import SimpleNamespace
from iag.core.campaign_strategy import game_date_parts
from iag.stellaris.state.state_index import WorldStateIndex
from .blocker_actions import _id, _parse, _refs, _section, _string, BlockerSaveIndex
from .candidate_filters import SCAN_ROW_CAP, matches_where, validate_where
from .native_runtime import NativeProbeBinding, NativeRuntimeParameter
from .empire_remainder_t378_targets import (
    SetAutopickLeaderTraitsTargetT378, EmergencyElectionTargetT378,
    ElectRulerTargetT378, SupportElectionCandidateTargetT378,
    FactionActionTargetT378, ChangeCivicsTargetT378, HireAndAssignLeaderTargetT378,
    civic_wire, location_wire,
)

AUTO, EMERGENCY = "set_autopick_leader_traits", "emergency_election"
ELECT, SUPPORT = "elect_ruler", "support_election_candidate"
FACTION, CIVICS, HIRE = "faction_action", "change_civics", "hire_and_assign_leader"
MODELS = dict(zip((AUTO, EMERGENCY, ELECT, SUPPORT, FACTION, CIVICS, HIRE), (
    SetAutopickLeaderTraitsTargetT378, EmergencyElectionTargetT378,
    ElectRulerTargetT378, SupportElectionCandidateTargetT378,
    FactionActionTargetT378, ChangeCivicsTargetT378, HireAndAssignLeaderTargetT378)))
COMMANDS = dict(zip(MODELS, (
    "set_autopick_leader_traits_command", "emergency_election_command",
    "select_election_winner_command", "support_election_candidate_command",
    "execute_faction_action_command", "change_government", "hire_and_assign_leader")))


def target_for(action, value):
    return MODELS[action].model_validate(value).model_dump(mode="json")


def parameters(action):
    rows = []
    for key, spec in MODELS[action].model_json_schema()["properties"].items():
        opts = ({"type": "string_array", "maximum_items": 16, "maximum_length": 512}
                if key == "civic_keys" else {"type": "boolean"} if key == "reset_cooldown"
                else {"type": "string", "maximum_length": 160}
                if key in ("authority_key", "action_key", "destination_type")
                else {"type": "uint32", "minimum": 0, "maximum": 0xFFFFFFFE})
        rows.append(NativeRuntimeParameter(name=key, required="default" not in spec, description=key, **opts))
    return tuple(rows)


def _country(index, owner):
    raw = index.numeric_map("country").get(owner)
    return _parse(raw) if raw else None


def _strings(row, name):
    block = _section(row, name)
    if block is None:
        return []
    values = [_string(v) for k, v in block.entries if k is None and isinstance(v, str)]
    if len(values) != len(block.entries) or len(set(values)) != len(values):
        raise ValueError("expected_distinct_saved_definition_keys:"+name)
    return values


def _election(country):
    # Own current CCountry writer selects these two distinct object labels
    # from election->type; the unrelated `election` token belongs elsewhere.
    rows = [(kind, _section(country, kind)) for kind in ("democratic_election", "oligarchic_election")]
    rows = [(kind, row) for kind, row in rows if row is not None]
    if not rows:
        return None
    if len(rows) != 1:
        raise ValueError("multiple_saved_country_elections")
    kind, row = rows[0]
    leaders = _refs(row, "supported_leaders")
    counts = _section(row, "num_supported_times")
    times = []
    for key, value in counts.entries if counts is not None else ():
        if key is not None or not isinstance(value, str) or not value.isdecimal():
            raise ValueError("election_support_counts_require_ordered_nonnegative_integers")
        times.append(int(value))
    if len(leaders) != len(times) or len(set(leaders)) != len(leaders):
        raise ValueError("election_support_parallel_arrays_differ")
    return {"kind": kind, "end": _string(row.one("end")), "candidates": _refs(row, "candidates"),
            "supported": dict(zip(leaders, times)), "chosen": _id(row.one("chosen"))}


def _position_map(index):
    raw = index.optional_section("council_positions")
    if not raw:
        return {}
    root = _parse(raw)
    return BlockerSaveIndex._map(_section(root, "council_positions") or root)


def _destination(index, owner, target):
    from iag.stellaris.state.department_action_facts import owned_department_fleet, owned_colony_planet
    kind, identity = target["destination_type"], target["destination_id"]
    if kind == "ship":
        raw = index.optional_numeric_map("ships").get(identity)
        ship = _parse(raw) if raw else None
        fleet_id = _id(ship.one("fleet")) if ship is not None else None
        fleet_raw = owned_department_fleet(index, owner, fleet_id)
        if not fleet_raw:
            # WorldStateIndex uses the saved `fleet` collection, not an alias.
            return None
        fleet = _parse(fleet_raw)
        if identity not in _refs(fleet, "ships"):
            return None
        return {"kind": "ship", "id": identity, "occupant": _id(ship.one("leader")),
                "fleet_id": fleet_id}
    if kind == "colony":
        raw = index.numeric_map("colony").get(identity)
        colony = _parse(raw) if raw else None
        linked = owned_colony_planet(index, owner, identity)
        if colony is None or linked is None:
            return None
        return {"kind": "planet", "id": identity, "planet_id": linked[0],
                "occupant": _id(colony.one("governor"))}
    raw = _position_map(index).get(identity)
    row = _parse(raw) if raw else None
    if row is None or _id(row.one("country")) != owner:
        return None
    return {"kind": "council_position", "id": identity, "occupant": _id(row.one("leader"))}


def _location(row, key):
    block = _section(row, key)
    if block is None:
        return None
    return {"type": _string(block.one("type")), "id": _id(block.one("id")),
            "assignment": _string(block.one("assignment")), "position": _id(block.one("position"))}


def _modifiers(row):
    result = set()
    def walk(scope):
        for key, value in scope.entries:
            if key == "modifier" and isinstance(value, str):
                result.add(_string(value))
            elif hasattr(value, "entries"):
                walk(value)
    timed = _section(row, "timed_modifier")
    if timed is not None:
        walk(timed)
    return result


def measure(action, target, owner, index, declared=()):
    target = target_for(action, target)
    country = _country(index, owner)
    if country is None:
        return None
    if action == AUTO:
        value = country.one("autopick_leader_traits")
        if value not in (None, "yes", "no"):
            raise ValueError("invalid_saved_autopick_boolean")
        return {"enabled": value == "yes"}
    if action in (EMERGENCY, ELECT, SUPPORT):
        election = _election(country)
        return {"election": election, "ruler": _id(country.one("ruler")),
                "selected_support": (election["supported"].get(target.get("leader_id"), 0)
                                     if election is not None else None)}
    if action == CIVICS:
        govt = _section(country, "government")
        return ({"authority": _string(govt.one("authority")), "civics": _strings(govt, "civics")}
                if govt is not None else None)
    if action == FACTION:
        raw = index.optional_numeric_map("pop_factions").get(target["faction_id"])
        faction = _parse(raw) if raw else None
        if faction is None or _id(faction.one("country")) != owner:
            return None
        observed = []
        for item in declared:
            row = faction if item["scope"] == "faction" else country
            if item["field"] == "flag":
                flags = _section(row, "flags")
                present = flags is not None and flags.one(item["key"]) is not None
            else:
                present = item["key"] in _modifiers(row)
            observed.append({**item, "present": present})
        return {"faction_type": _string(faction.one("type")), "declared": observed}
    raw = index.optional_numeric_map("leaders").get(target["leader_id"])
    leader = _parse(raw) if raw else None
    if leader is None or _id(leader.one("country")) != owner or leader.one("killed") == "yes":
        return None
    return {"owned": target["leader_id"] in _refs(country, "owned_leaders"),
            "recruitment_date": _string(leader.one("recruitment_date")),
            "class": _string(leader.one("class")), "destination": _destination(index, owner, target),
            "location": _location(leader, "council_location" if target["destination_type"] == "council_position" else "location")}


def _definitions(saved, family, prefix=None):
    return {node.key: (source, node) for source, node in saved.rules.index.effective_roots(family)
            if prefix is None or source.relative_path.replace("\\", "/").startswith(prefix)}


def _faction_definition(saved, faction_type, action_key):
    from iag.rules.inline_facts import expand_definition
    found = _definitions(saved, "pop_faction_types").get(faction_type)
    if not found:
        return None
    source, root = found
    root, _ = expand_definition(saved.rules.index, root, source)
    actions = [row for group in root.all("actions") for row in group.children or ()
               if row.key == action_key]
    return actions[0] if len(actions) == 1 else None


def _declaration(node, saved=None):
    """Declare concrete unconditional markers, never interpret arbitrary script."""
    if node is None or node.one("effect") is None:
        return ()
    result = []
    definitions = _definitions(saved, "scripted_effects") if saved is not None else {}
    def extract(effect, scope, stack=()):
        for row in effect.children or ():
            if row.key in ("set_pop_faction_flag", "remove_pop_faction_flag") and scope == "faction":
                result.append({"scope": scope, "field": "flag", "key": row.value,
                               "expected": row.key == "set_pop_faction_flag"})
            elif row.key in ("set_country_flag", "remove_country_flag") and scope == "country":
                result.append({"scope": scope, "field": "flag", "key": row.value,
                               "expected": row.key == "set_country_flag"})
            elif row.key in ("add_modifier", "remove_modifier"):
                key = row.scalar("modifier") if row.children is not None else row.value
                if key:
                    result.append({"scope": scope, "field": "modifier", "key": key,
                                   "expected": row.key == "add_modifier"})
            elif row.key == "owner" and scope == "faction":
                extract(row, "country", stack)
            elif row.key in definitions and row.key not in stack and len(stack) < 4:
                # Expand current literal script definitions only to extract
                # unconditional saved markers. Conditional/random/event bodies
                # remain unclaimed, and engine eligibility is never evaluated.
                from dataclasses import replace
                params = {p.key: p.value for p in row.children or ()
                          if p.key and p.children is None and isinstance(p.value, str)}
                def substitute(current):
                    value = current.value
                    if isinstance(value, str):
                        for key, literal in params.items():
                            value = value.replace("$"+key+"$", literal)
                    return replace(current, value=value, children=(
                        tuple(substitute(c) for c in current.children) if current.children is not None else None))
                extract(substitute(definitions[row.key][1]), scope, (*stack, row.key))
    extract(node.one("effect"), "faction")
    return tuple(row for row in result if row["key"] and "$" not in row["key"])


def _probeable(action, target, owner, index):
    state = measure(action, target, owner, index)
    if state is None:
        return False
    if action in (AUTO, EMERGENCY):
        return target["country_id"] == owner and (action == AUTO or state["election"] is None)
    if action in (ELECT, SUPPORT):
        election = state["election"]
        return (election is not None and target["leader_id"] in election["candidates"]
                and (action != ELECT or state["ruler"] != target["leader_id"]))
    if action == FACTION:
        return True  # actual key membership and definition eligibility in Native
    if action == CIVICS:
        return state["authority"] != target["authority_key"] or set(state["civics"]) != set(target["civic_keys"])
    dest = state["destination"]
    return (not state["owned"] and state["recruitment_date"] == "0.01.01"
            and state["class"] in ("official", "scientist", "commander")
            and dest is not None and dest["occupant"] != target["leader_id"])


def bindings(action, target, owner, index, catalog=None):
    target = target_for(action, target)
    if not _probeable(action, target, owner, index):
        raise ValueError("empire_target_not_current_saved_probe")
    def ref(field, type_, value):
        return NativeProbeBinding(field=field, storage_kind="ref", reference_type=type_, value=value)
    def text(field, value):
        return NativeProbeBinding(field=field, storage_kind="native_text_value",
                                  reference_type="", value=0, text_value=value)
    if action == FACTION:
        return (ref("faction", "CPopFaction", target["faction_id"]), text("action", target["action_key"]))
    rows = [ref("country", "CCountry", owner)]
    if action in (ELECT, SUPPORT):
        rows.append(ref("chosen" if action == ELECT else "leader", "CLeader", target["leader_id"]))
    elif action == CIVICS:
        rows += [NativeProbeBinding(field="government", storage_kind="definition_pointer",
                 reference_type="", value=0, text_value=target["authority_key"]),
                 text("civic", civic_wire(target["civic_keys"]))]
    elif action == HIRE:
        rows += [ref("leader", "CLeader", target["leader_id"]), text("location", location_wire(target)),
                 NativeProbeBinding(field="reset_cooldown", storage_kind="bool",
                                    reference_type="", value=int(target["reset_cooldown"]))]
    return tuple(rows)


def hire_probes(pool, destinations):
    """Cover each saved destination kind and leader before exhausting one kind.

    Native still decides which leader can hold each post. Enumerating all ships
    for the first pool leader consumed the 64-probe budget before colonies,
    council posts or the next leader were ever considered.
    """
    groups = [[(kind, identity) for current, identity in destinations if current == kind]
              for kind in ("ship", "colony", "council_position")]
    for positions in zip_longest(*groups):
        for destination in positions:
            if destination is None:
                continue
            kind, identity = destination
            for lid, cls in pool:
                if cls in ("official", "scientist", "commander"):
                    yield {"leader_id": lid, "destination_type": kind,
                           "destination_id": identity, "reset_cooldown": True}


def candidates(action, saved, *, limit=16, target=None, lots=1, definition_key=None, where=None, resource_key=None):
    if (action not in MODELS or type(limit) is not int or not 1 <= limit <= SCAN_ROW_CAP
            or type(lots) is not int or lots != 1 or definition_key is not None or resource_key is not None):
        raise ValueError("empire_candidate_request_unsupported")
    wanted = target_for(action, target) if target is not None else None
    civic_filter = None
    if action == CIVICS and where is not None and "civic_keys" in where:
        civic_filter = list(ChangeCivicsTargetT378.complete_immutable_civics(where["civic_keys"]))
        where = {k: v for k, v in where.items() if k != "civic_keys"}
    where = validate_where(SimpleNamespace(target_model=MODELS[action]), where)
    if civic_filter is not None:
        where = {**(where or {}), "civic_keys": civic_filter}
    rows, scanned, truncated = [], 0, False
    if saved.same_version:
        owner, index = saved.visible["country_id"], saved.snapshot.index
        country = _country(index, owner)
        def probes():
            if wanted is not None:
                yield wanted
                return
            if action in (AUTO, EMERGENCY):
                yield {"country_id": owner}
            elif action in (ELECT, SUPPORT):
                election = _election(country)
                for leader in election["candidates"] if election else ():
                    yield {"leader_id": leader}
            elif action == FACTION:
                from iag.rules.inline_facts import expand_definition
                definitions = _definitions(saved, "pop_faction_types")
                for fid, raw in sorted(index.optional_numeric_map("pop_factions").items()):
                    faction = _parse(raw) if raw else None
                    if faction is None or _id(faction.one("country")) != owner:
                        continue
                    source = definitions.get(_string(faction.one("type")))
                    if not source:
                        continue
                    root, _ = expand_definition(saved.rules.index, source[1], source[0])
                    for group in root.all("actions"):
                        for node in group.children or ():
                            if _declaration(node, saved):
                                yield {"faction_id": fid, "action_key": node.key}
            elif action == CIVICS:
                # A full civic set expresses a choice. Never invent a proposal
                # or silently drop existing civics to fit an engine slot limit.
                if where and "authority_key" in where and "civic_keys" in where:
                    yield {"authority_key": where["authority_key"], "civic_keys": where["civic_keys"]}
            else:
                owned = set(_refs(country, "owned_leaders"))
                pool = []
                for lid, raw in sorted(index.optional_numeric_map("leaders").items()):
                    if not raw or lid in owned:
                        continue
                    leader = _parse(raw)
                    if _id(leader.one("country")) == owner and _string(leader.one("recruitment_date")) == "0.01.01":
                        pool.append((lid, _string(leader.one("class"))))
                destinations = []
                for kind, collection in (("ship", index.optional_numeric_map("ships")),
                                         ("colony", index.numeric_map("colony")),
                                         ("council_position", _position_map(index))):
                    for identity in sorted(collection):
                        dest = _destination(index, owner, {"destination_type": kind, "destination_id": identity})
                        if dest is not None:
                            destinations.append((kind, identity))
                yield from hire_probes(pool, destinations)
        for probe in probes():
            if scanned >= SCAN_ROW_CAP:
                truncated = True
                break
            scanned += 1
            probe = target_for(action, probe)
            if not matches_where(probe, where) or not _probeable(action, probe, owner, index):
                continue
            declaration = ()
            if action == CIVICS:
                authorities = _definitions(saved, "governments", "common/governments/authorities/")
                civics = _definitions(saved, "governments", "common/governments/civics/")
                if probe["authority_key"] not in authorities or any(k not in civics for k in probe["civic_keys"]):
                    continue
            if action == FACTION:
                state = measure(action, probe, owner, index)
                declaration = _declaration(_faction_definition(saved, state["faction_type"], probe["action_key"]), saved)
                if not declaration:
                    continue
            rows.append({"parameters": probe, "evidence": {
                "authority": "saved_probe_requires_current_native_owner_definition_and_IsValid",
                "price_status": "unknown", "time_status": "unknown", "declared_effect": list(declaration)}})
    return {"schema": "saved_department_candidates.v1", "action_type": action,
            "status": "observed" if saved.same_version else "rules_version_mismatch",
            "snapshot_id": saved.visible["snapshot_id"], "game_date": saved.visible["game_date"],
            "authority": "saved_candidate_requires_current_native_validation", "candidates": rows[:limit],
            "truncated": truncated or len(rows) > limit, "scan_rows": scanned, "scan_truncated": truncated}


def basis(action, target, owner, saved, **proof):
    target = target_for(action, target)
    index = saved.snapshot.index
    if not _probeable(action, target, owner, index):
        raise ValueError("empire_before_basis_missing")
    declared = ()
    if action == FACTION:
        kind = measure(action, target, owner, index)["faction_type"]
        declared = _declaration(_faction_definition(saved, kind, target["action_key"]), saved)
        if not declared:
            raise ValueError("faction_action_has_no_supported_declared_saved_marker")
    return {"target": target, "owner": owner, "declared": list(declared),
            "before": measure(action, target, owner, index, declared),
            "before_game_date": saved.visible["game_date"], "snapshot_id": saved.visible["snapshot_id"]}


def transition(action, target, before, after):
    if action == AUTO:
        return after["enabled"] is not before["enabled"]
    if action == EMERGENCY:
        return before["election"] is None and after["election"] is not None
    if action == ELECT:
        return before["ruler"] != target["leader_id"] == after["ruler"]
    if action == SUPPORT:
        old, new = before["election"], after["election"]
        return (old is not None and new is not None and old["kind"] == new["kind"] and old["end"] == new["end"]
                and target["leader_id"] in old["candidates"] and target["leader_id"] in new["candidates"]
                and after["selected_support"] == before["selected_support"] + 1)
    if action == CIVICS:
        return (after["authority"] == target["authority_key"] and
                set(after["civics"]) == set(target["civic_keys"]) and before != after)
    if action == FACTION:
        return (before["faction_type"] == after["faction_type"] and bool(after["declared"])
                and any(a["present"] != b["present"] for a, b in zip(before["declared"], after["declared"]))
                and all(r["present"] == r["expected"] for r in after["declared"]))
    dest = after["destination"]
    loc = after["location"]
    return (not before["owned"] and after["owned"] and dest is not None
            and dest["occupant"] == target["leader_id"] and loc is not None
            and loc["type"] == dest["kind"] and loc["id"] == dest["id"]
            and loc["assignment"] == "none" and loc["position"] == 0)


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence, baseline_date_matches
    target = target_for(action, target)
    proof = posted.get("department_effect_basis") or {}
    before = proof.get("before")
    bound = (before is not None and proof.get("target") == target and proof.get("owner") == owner
             and baseline_date_matches(proof, posted, owner))
    dates = game_date_parts(posted["game_date"]), game_date_parts(save["date"])
    after, error, verified = None, None, None
    if bound and all(dates) and dates[1] >= dates[0]:
        try:
            after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]), proof.get("declared", ()))
        except ValueError as exc:
            error = str(exc)
        if after is not None:
            verified = True if transition(action, target, before, after) else None
    return _evidence(save, posted, target, {"before": before, "after": after,
                     "exact_target_binding": bound, "read_error": error}, verified,
                     "department_effect_observed" if verified else "department_effect_remains_unconfirmed")
