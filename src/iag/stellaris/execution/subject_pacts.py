"""Country-targeted actions gated by diplomatic roles and observation posts."""
from typing import get_args
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import (
    direct_bare_scalar, integer_scalar, named_sections, optional_section, owned_fleet_ids,
)
from iag.stellaris.state.leader_actions import scalar
from iag.stellaris.state.state_index import WorldStateIndex
from iag.stellaris.state.planet_profiles import parse_numeric_map
from .action_registry import builtin_action_registry
from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import _queue, relation
from .queued_galactic_stance import _community, _refs
from .save_reconciliation import _evidence


SUPPORT = "support_subject_independence"
FEALTY = "change_secret_fealty"
INTEGRATE = "change_subject_integration"
RIVAL = "change_ideological_rivalry"
INVITE = "invite_adopt_ideology"
OBSERVED = {"reveal_presence", "change_pre_ftl_trade", "change_pre_ftl_enlightenment"}
COUNCIL = "change_imperial_council"
ADMISSION = "request_imperium_membership"
WAYSTATION = "change_waystation_pact"
RELEASE = "ask_to_leave_federation"
END = {"break_support", "break_secret_fealty", "propose_to_break_secret_fealty",
       "cancel_subject_integration", "end_ideological_rivalry", "stop_pre_ftl_trade", "remove_imperial_council_member",
       "stop_societal_enlightenment", "stop_open_technological_enlightenment", "break_waystation_pact"}


def observation(index, owner, actor, other, country, op, pending):
    if scalar(country, "type") != "primitive":
        return None
    for station in owned_fleet_ids(actor):
        fleet = index.optional_numeric_map("fleet").get(station) or ""
        if "ship_class=shipclass_observation_station" not in fleet:
            continue
        planet = integer_scalar(fleet, "planet")
        world = index.planets().get(planet) or ""
        if direct_bare_scalar(world, "owner") != str(other):
            continue
        if direct_bare_scalar(world, "shipclass_orbital_station") != str(station):
            continue
        kind = op.removeprefix("stop_")
        if kind == "reveal_presence":
            # first_contact.6000 sets these flags before awareness is recalculated.
            active = (direct_bare_scalar(optional_section(actor, "flags"), f"first_contact_completed{other}") is not None
                      and direct_bare_scalar(optional_section(country, "flags"), f"first_contact_completed{owner}") is not None)
            if not active and direct_bare_scalar(country, "awareness") == "100":
                return None
        elif kind == "pre_ftl_trade":
            active = "preftl_action_trade_pact" in fleet
        else:
            flag = ("open_technological_enlightenment_pact" if kind == "open_technological_enlightenment"
                    else "preftl_societal_enlightenment_pact")
            active = direct_bare_scalar(optional_section(country, "flags"), flag) is not None
        return dict(station=station, planet=planet, active=active, pending=pending)
    return None


def ideology(country):
    modules = optional_section(country, "modules")
    return integer_scalar(optional_section(modules, "standard_ideology_module"), "adopted_ideology")


def facts(action, index, owner, params):
    op, other = params["operation"], params["target_country_id"]
    countries = index.optional_numeric_map("country")
    if owner == other or not countries.get(owner) or not countries.get(other):
        return None
    pair = relation(countries[owner], other)
    if not pair or direct_bare_scalar(pair, "contact") != "yes":
        return None
    pending = sorted(i for i, _ in _queue(countries[other], "incoming_actions", "action_" + op, owner, other))
    if action in OBSERVED:
        return observation(index, owner, countries[owner], other, countries[other], op, pending)
    if action == RELEASE:
        from .diplomacy_families import _federation
        federation = _federation(index, owner)
        if federation is None or _federation(index, other) != federation:
            return None
        raw = index.optional_numeric_map("federation")[federation]
        if integer_scalar(raw, "leader") != other:
            return None
        return dict(federation=federation, active=False, pending=pending)
    if action == WAYSTATION:
        nomads = [ref for ref in (owner, other) if optional_section(
            optional_section(countries[ref], "waystation_networks_manager"), "waystation_networks").strip()]
        if not nomads:
            return None
        active = direct_bare_scalar(pair, "waystation_pact") == "yes"
        return dict(nomads=nomads, active=active, pending=pending)
    if action in (COUNCIL, ADMISSION):
        community = _community(index)
        emperor = owner if action == COUNCIL else other
        if community.get("empire") != "yes" or community.get("leader") != str(emperor):
            return None
        members = _refs(community, "members")
        if action == COUNCIL:
            if other not in members:
                return None
            active = other in _refs(community, "council")
        else:
            active = owner in members
        return dict(emperor=emperor, active=active, pending=pending)
    if action in (RIVAL, INVITE):
        own, theirs = ideology(countries[owner]), ideology(countries[other])
        if own in (None, 0xFFFFFFFF):
            return None
        if action == RIVAL:
            definitions = parse_numeric_map(optional_section(index.optional_section("ideologies"), "ideologies"))
            if (own == theirs or integer_scalar(definitions.get(own) or "", "custodian") != owner
                    or integer_scalar(definitions.get(theirs) or "", "custodian") != other):
                return None
            active = direct_bare_scalar(pair, "is_ideological_rival") == "yes"
        else:
            active = own == theirs
        return dict(ideology=own, rival_ideology=theirs if action == RIVAL else None, active=active, pending=pending)
    subject, third = ((owner, other) if op in ("pledge_secret_fealty", "break_secret_fealty")
                      else (other, owner))
    lord = integer_scalar(countries[subject], "overlord")
    if lord in (None, 0xFFFFFFFF) or (lord == third) != (action == INTEGRATE):
        return None
    if action == INTEGRATE:
        # A reload inserts budget blocks of the same name before the actual list.
        active = any(dict(entry).get("subject") == str(subject)
                     for raw in named_sections(countries[owner], "subject_integration")
                     for key, entry in parse_clausewitz(raw, preserve_anonymous=True)
                     if key == "__block__" and isinstance(entry, list))
    else:
        flag = "support_independence" if action == SUPPORT else "secret_fealty"
        source = third if action == SUPPORT else subject
        dest = subject if action == SUPPORT else third
        active = direct_bare_scalar(relation(countries[source], dest) or "", flag) == "yes"
    return dict(subject=subject, overlord=lord, active=active, pending=pending)


def available(row, target):
    return bool(row and not row["pending"] and row["active"] == (target["operation"] in END))


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    index, owner = saved.snapshot.index, saved.actor
    spec = builtin_action_registry().get(action)
    if target is not None:
        inputs = (spec.validate_target(target).model_dump(mode="json"),)
    else:
        inputs = (dict(operation=op, target_country_id=other)
                  for other in sorted(index.optional_numeric_map("country"))
                  for op in get_args(spec.target_model.model_fields["operation"].annotation))
    rows = []
    for params in inputs:
        if where and any(params.get(key) != value for key, value in where.items()):
            continue
        if available(facts(action, index, owner, params), params):
            source = ("actor_observation_post" if action in OBSERVED else
                      "federation_president" if action == RELEASE else
                      "waystation_networks" if action == WAYSTATION else
                      "imperial_membership" if action in (COUNCIL, ADMISSION) else
                      "actor_ideology" if action in (RIVAL, INVITE) else "actor_subject_relationship")
            rows.append({"parameters": params, "evidence": {"source": source, "eligibility": "requires_current_engine"}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    params = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
    if not available(facts(action, index, owner, params), params):
        if action == RELEASE:
            raise ValueError("The current federation or its president has changed.")
        if action in OBSERVED:
            raise ValueError("The observation post, observed empire or pact has changed.")
        if action == WAYSTATION:
            raise ValueError("The waystation network or pact has changed.")
        if action in (COUNCIL, ADMISSION):
            raise ValueError("The Emperor, council seat or membership has changed.")
        if action in (RIVAL, INVITE):
            raise ValueError("The ideology, custodian or current diplomatic relationship has changed.")
        raise ValueError("The subject, overlord or current diplomatic relationship has changed.")
    return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal", reference_type="", value=0,
            text_value=f"action_{params['operation']}.{params['target_country_id']}"),)


def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target, "before": facts(action, saved.snapshot.index, owner, target)}


def read_effect(action, target, owner, save, posted):
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if (basis.get("owner"), basis.get("target")) == (owner, target) else None
    after = facts(action, save.get("index") or WorldStateIndex(save["gamestate"]), owner, target)
    stage = "unconfirmed"
    identity = ("ideology", "rival_ideology") if action in (RIVAL, INVITE) else ("overlord",)
    if action in OBSERVED:
        identity = ("station", "planet")
    if action in (COUNCIL, ADMISSION):
        identity = ("emperor",)
    if action == WAYSTATION:
        identity = ("nomads",)
    if action == RELEASE:
        identity = ("federation",)
    if available(before, target) and after and all(before[k] == after[k] for k in identity):
        if before["active"] != after["active"]:
            stage = target["operation"] + "_confirmed"
        elif set(after["pending"]) - set(before["pending"]):
            stage = "proposal_sent"
    result = _evidence(save, posted, target, {"before": before, "after": after},
                       True if stage != "unconfirmed" else None, stage)
    if result["verified"]:
        result["effect_stage"] = stage
    return result
