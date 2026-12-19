"""Player-owned diplomatic candidate bindings; the engine decides eligibility."""
from iag.stellaris.game_knowledge import normalized_version, parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id
from iag.stellaris.state.fleet_profiles import direct_bare_scalar, optional_section, named_sections, integer_scalar
from iag.stellaris.state.leader_actions import location, scalar, scoped_leaders
from iag.stellaris.state.player_events import first_contact_records

from .action_registry import builtin_action_registry
from .native_runtime import NativeProbeBinding
from .player_diplomacy_receipts import (
    DUTY_LOCATIONS, END_AGREEMENT, END_AGREEMENTS, PROPOSALS, RELATIONSHIP_ACTION,
    RELATIONSHIP_OPERATIONS, agreement_flags, relation, relationship_state,
)
from .product_actions import WINDOWS_462
from .product_hooks import native_bindings


def _contains(raw, key, identity):
    return ("__value__", str(identity)) in parse_clausewitz(optional_section(raw, key))


def _destinations(index, actor, *, require_communications=False):
    countries = index.optional_numeric_map("country")
    current = countries[actor]
    contacts = {country: row for row in named_sections(optional_section(current, "relations_manager"), "relation")
                if (country := integer_scalar(row, "country")) in countries and country != actor
                and direct_bare_scalar(row, "contact") == "yes"}
    relations = tuple(country for country, row in contacts.items()
                      if not require_communications or direct_bare_scalar(row, "communications") == "yes")
    # Check likely treaty partners before wildlife and enclaves. Explicit contacts remain addressable.
    from iag.stellaris.state.country_type import country_type
    proposals = sorted(contacts, key=lambda cid: (
        direct_bare_scalar(contacts[cid], "communications") != "yes",
        country_type(countries[cid] or "") != "default", cid))
    result = {"proposals": tuple(proposals), "improve_relations": relations, "harm_relations": relations}
    result["federation"] = tuple(identity for identity, raw in sorted(index.optional_numeric_map("federation").items())
                                 if raw and _contains(raw, "members", actor))
    result["galactic_community"] = ((None,) if _contains(index.optional_section("galactic_community"),
                                                       "members", actor) else ())
    result["first_contact"] = tuple(row["id"] for row in first_contact_records(index, actor)
                                    if row["status"] == "in_progress")
    return result


def _match(index, actor, action, target, destinations):
    if action == "propose_diplomatic_action":
        return target["target_country_id"] in destinations["proposals"]
    if action == RELATIONSHIP_ACTION:
        if target["target_country_id"] not in destinations["proposals"]:
            return False
        state = relationship_state(index, actor, target)
        return state is not None and (target["operation"] == "insult"
                                      or state["rival"] == (target["operation"] == "end_rivalry"))
    if action == END_AGREEMENT:
        return (target["target_country_id"] in destinations["proposals"]
                and all(agreement_flags(index, actor, target) or (False,)))
    duty = target["duty"]
    kind, leader_class = DUTY_LOCATIONS[duty]
    raw = scoped_leaders(index, actor).get(target["leader_id"])
    if not raw or scalar(raw, "class") != leader_class or target["destination_id"] not in destinations[duty]:
        return False
    return location(raw) != {"type": kind, "id": target["destination_id"], "assignment": duty, "position": "0"}


def candidates(action, saved, *, limit, target=None, lots=1, where=None):
    index, actor = saved.snapshot.index, saved.actor
    destinations = _destinations(index, actor, require_communications=(
        normalized_version(getattr(saved, "visible", {}).get("game_version")) == "4.6.2"))
    if target is not None:
        target = builtin_action_registry().get(action).validate_target(target).model_dump(mode="json")
        inputs = (target,) if _match(index, actor, action, target, destinations) else ()
    elif action == "propose_diplomatic_action":
        inputs = ({"proposal": proposal, "target_country_id": country}
                  for country in destinations["proposals"] for proposal in PROPOSALS)
    elif action == RELATIONSHIP_ACTION:
        inputs = (target for country in destinations["proposals"] for operation in RELATIONSHIP_OPERATIONS
                  if _match(index, actor, action, target := {"operation": operation, "target_country_id": country},
                            destinations))
    elif action == END_AGREEMENT:
        inputs = (target for country in destinations["proposals"] for agreement in END_AGREEMENTS
                  if _match(index, actor, action, target := {"agreement": agreement, "target_country_id": country},
                            destinations))
    else:
        inputs = ({"duty": duty, "destination_id": destination, "leader_id": leader}
                  for leader, raw in sorted(scoped_leaders(index, actor).items())
                  for duty, (kind, cls) in DUTY_LOCATIONS.items() if scalar(raw, "class") == cls
                  for destination in destinations[duty]
                  if location(raw) != {"type": kind, "id": destination, "assignment": duty, "position": "0"})
    rows = []
    for item in inputs:
        if where and any(item.get(key) != value for key, value in where.items()):
            continue
        rows.append({"parameters": item, "evidence": {"source": "actor_scoped_save_reference",
                                                       "eligibility": "requires_current_engine"}})
        if len(rows) > limit:
            break
    return {"candidates": rows[:limit], "truncated": len(rows) > limit}


def bindings(action, target, owner, index, catalog=None):
    current_build = getattr(catalog, "build_id", None) == WINDOWS_462
    if not _match(index, owner, action, target, _destinations(index, owner, require_communications=current_build)):
        raise ValueError("The exact diplomatic target is absent from the actor's current save.")
    if action == "propose_diplomatic_action":
        key = PROPOSALS[target["proposal"]][0]
        return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal", reference_type="",
                                   value=0, text_value=f"{key}.{target['target_country_id']}"),)
    if action in (END_AGREEMENT, RELATIONSHIP_ACTION):
        key = (END_AGREEMENTS[target["agreement"]][0] if action == END_AGREEMENT
               else RELATIONSHIP_OPERATIONS[target["operation"]])
        return (NativeProbeBinding(field="action", storage_kind="diplomatic_proposal", reference_type="",
                                   value=0, text_value=f"{key}.{target['target_country_id']}"),)
    duty = target["duty"]
    if current_build:
        destination = target["destination_id"]
        identity = destination if destination is not None else 0xFFFFFFFF
        return (NativeProbeBinding(field="action", storage_kind="diplomacy_variant", reference_type="",
                                   value=0, text_value=f"{duty}.{target['leader_id']}.{identity}"),)
    location_type, _ = DUTY_LOCATIONS[duty]
    recovered = catalog.leader_location if catalog else {}
    values = {"location_type": recovered.get(location_type),
              "location_assignment": recovered.get("assignment_" + duty),
              "location_position": recovered.get("location_position")}
    if any(value is None for value in values.values()):
        raise ValueError("The exact SDK does not admit this diplomatic assignment.")
    return native_bindings(action, {**values, "leader": target["leader_id"], "reset_cooldown": True,
        "location_target": 0xFFFFFFFF if target["destination_id"] is None else target["destination_id"]})


def quote(action, target, validation):
    eligible = validation.native_is_valid
    result = {"eligible": eligible, "eligibility_reason": None if eligible else
              (validation.native_reason or validation.reason)}
    if action == "propose_diplomatic_action":
        acceptance = validation.native_diplomatic_acceptance
        if target["proposal"] in {"open_borders", "close_borders"}:
            result["direction"] = "actor grants or denies entry to the target; check the reverse relation for our access"
            result["acceptance"] = {"status": "not_applicable", "total": None, "factors": []}
        elif acceptance is None:
            result["acceptance"] = {"status": "unknown", "total": None, "factors": []}
        else:
            result["acceptance"] = {"status": "current_engine", "total": acceptance.total,
                                    "factors": [line for line in acceptance.factors.splitlines() if line.strip()]}
    return result
