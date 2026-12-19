"""Save witnesses for a proposal and for a diplomatic leader assignment."""
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.department_action_facts import record_id
from iag.stellaris.state.fleet_profiles import direct_bare_scalar, integer_scalar, named_sections, optional_section
from iag.stellaris.state.leader_actions import location, scalar, scoped_leaders
from iag.stellaris.state.player_events import fields, repeated_top_level_records
from iag.stellaris.state.state_index import WorldStateIndex

from .pending_message_facts import messages


# The direction of a saved flag is part of its evidence contract.
PROPOSALS = {
    "research_agreement": ("action_form_research_agreement", "research_agreement", True),
    "commercial_pact": ("action_form_commercial_pact", "commercial_pact", True),
    "migration_treaty": ("action_form_migration_pact", "migration_access", True),
    "non_aggression_pact": ("action_form_non_aggression_pact", "non_aggression_pledge", True),
    "defensive_pact": ("action_form_defensive_pact", "defensive_pact", True),
    "guarantee_independence": ("action_guarantee_independence", "guarantee", False),
    "close_borders": ("action_close_borders", "closed_borders", False),
    "open_borders": ("action_open_borders", "closed_borders", False),
    "embassy": ("action_embassy", "embassy", True),
}
BORDER_OPERATIONS = {"close_borders", "open_borders"}
RELATIONSHIP_ACTION = "change_diplomatic_relationship"
RELATIONSHIP_OPERATIONS = {
    "insult": "action_insult",
    "declare_rivalry": "action_make_rival",
    "end_rivalry": "action_end_rivalry",
}

END_AGREEMENT = "end_diplomatic_agreement"
END_AGREEMENTS = {
    "research_agreement": ("action_break_research_agreement", "research_agreement", True),
    "commercial_pact": ("action_break_commercial_pact", "commercial_pact", True),
    "migration_treaty": ("action_break_migration_pact", "migration_access", True),
    "non_aggression_pact": ("action_break_non_aggression_pact", "non_aggression_pledge", True),
    "defensive_pact": ("action_break_defensive_pact", "defensive_pact", True),
    "guarantee_independence": ("action_break_guarantee", "guarantee", False),
    "embassy": ("action_recall_embassy", "embassy", True),
}
DUTY_LOCATIONS = {
    "improve_relations": ("empire", "envoy"),
    "harm_relations": ("empire", "envoy"),
    "federation": ("federation", "official"),
    "galactic_community": ("galactic_community", "official"),
    "first_contact": ("first_contact_system", "envoy"),
}


def relation(country, counterpart):
    return next((row for row in named_sections(optional_section(country, "relations_manager"), "relation")
                 if integer_scalar(row, "country") == counterpart), None)


def _queue(country, section, tag, actor, recipient):
    for key, wrapper in parse_clausewitz(optional_section(country, section), preserve_anonymous=True):
        row = fields(wrapper) if key == tag else fields(fields(wrapper).get(tag))
        identity = row.get("id")
        if (str(identity).isdigit() and row.get("actor") == str(actor)
                and (recipient is None or row.get("recipient") == str(recipient))):
            yield int(identity), row


def _proposal(index, owner, target, prior):
    recipient = target["target_country_id"]
    tag, flag, bilateral = PROPOSALS[target["proposal"]]
    countries = index.optional_numeric_map("country")
    actor, other = countries.get(owner), countries.get(recipient)
    if not actor or not other or owner == recipient:
        return None
    forward, reverse = relation(actor, recipient), relation(other, owner)
    if forward is None or bilateral and reverse is None:
        return None
    queue = dict(_queue(other, "incoming_actions", tag, owner, recipient))
    pending = {str(identity): row.get("timeout") for identity, row in queue.items()}
    rejected = set(identity for identity, row in _queue(other, "rejected_actions", tag, owner, recipient)
                   if row.get("type") == "decline")
    ids = queue.keys() | rejected
    ids |= {int(identity) for identity in (prior or {}).get("pending", {})}
    # Accepted/rejected response messages can be the first save evidence.
    for message in repeated_top_level_records(index, "message"):
        row = fields(fields(message.get("diplomatic_response")).get(tag))
        identity = row.get("id")
        if (str(identity).isdigit() and row.get("actor") == str(owner)
                and row.get("recipient") == str(recipient)):
            ids.add(int(identity))
    origin = {"tag": tag, "actor": str(owner), "recipient": str(recipient)}
    responses = {}
    for identity in sorted(ids):
        found = {row["response"] for row in messages(index, {"pending_action_id": identity}, recipient, origin)
                 if row["kind"] == "response" and row["response"] in {"accept", "decline"}}
        if len(found) == 1:
            responses[str(identity)] = found.pop()
    flags = [direct_bare_scalar(raw, flag) == "yes" for raw in ((forward, reverse) if bilateral else (forward,))]
    return {"flags": flags,
            "pending": pending, "responses": responses}


def _assignment(index, owner, target):
    duty, leader_id = target["duty"], target["leader_id"]
    location_type, leader_class = DUTY_LOCATIONS[duty]
    raw = scoped_leaders(index, owner).get(leader_id)
    if not raw or scalar(raw, "class") != leader_class:
        return None
    post_id = target.get("destination_id")
    expected = {"type": location_type, "id": post_id, "assignment": duty, "position": "0"}
    current = location(raw)
    destination_witness = None
    if duty == "first_contact":
        contacts = fields(fields(parse_clausewitz(index.optional_section("first_contacts"))).get("contacts"))
        contact = fields(contacts.get(str(post_id)))
        if record_id(contact.get("owner")) != owner:
            return None
        destination_witness = record_id(contact.get("leader"))
    if duty in {"federation", "galactic_community"}:
        # The new official and any displaced official share the exact slot.
        destination_witness = sorted(identity for identity, raw in scoped_leaders(index, owner).items()
                                     if location(raw) == expected)
    return {"location": current, "destination_witness": destination_witness, "expected_location": expected}


def relationship_state(index, owner, target):
    recipient = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    if owner == recipient or owner not in countries or recipient not in countries:
        return None
    if target["operation"] == "insult":
        toward_actor = relation(countries[recipient], owner)
        if toward_actor is None:
            return None
        modifiers = [dict(parse_clausewitz(raw)) for raw in named_sections(toward_actor, "modifier")]
        return {"insult_modifiers": [row for row in modifiers if row.get("modifier") == "opinion_insult"]}
    toward_recipient = relation(countries[owner], recipient)
    if toward_recipient is None:
        return None
    return {"rival": direct_bare_scalar(toward_recipient, "is_rival") == "yes"}


def agreement_flags(index, owner, target):
    recipient = target["target_country_id"]
    countries = index.optional_numeric_map("country")
    if owner == recipient or owner not in countries or recipient not in countries:
        return None
    _, flag, bilateral = END_AGREEMENTS[target["agreement"]]
    rows = [relation(countries[owner], recipient)]
    if bilateral:
        rows.append(relation(countries[recipient], owner))
    return [direct_bare_scalar(row, flag) == "yes" for row in rows] if all(rows) else None


def measure(action, target, owner, index, prior=None):
    if action == "propose_diplomatic_action":
        return _proposal(index, owner, target, prior)
    if action == RELATIONSHIP_ACTION:
        return relationship_state(index, owner, target)
    if action == END_AGREEMENT:
        return agreement_flags(index, owner, target)
    return _assignment(index, owner, target)


def effect_basis(action, target, owner, saved, **proof):
    before = measure(action, target, owner, saved.snapshot.index)
    if before is None:
        raise ValueError("The current save does not establish an exact diplomatic baseline.")
    return {**proof, "owner": owner, "target": target, "before": before}


def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence

    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before") if basis.get("owner") == owner and basis.get("target") == target else None
    previous = posted.get("previous_save_effect") or {}
    prior = (previous.get("observed") or {}).get("after") if previous.get("expected") == target else None
    after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]), prior)
    grade, verified = "unconfirmed", None
    if before is not None and after is not None:
        if action == RELATIONSHIP_ACTION:
            operation = target["operation"]
            if operation == "insult":
                if any(row not in before["insult_modifiers"] for row in after["insult_modifiers"]):
                    grade, verified = "insult_observed", True
            elif before["rival"] != after["rival"] == (operation == "declare_rivalry"):
                grade, verified = "rivalry_changed", True
        elif action == END_AGREEMENT:
            if all(before) and not any(after):
                grade, verified = "agreement_ended", True
        elif action == "assign_diplomatic_leader":
            aligned = after["location"] == after["expected_location"]
            if target["duty"] == "first_contact":
                aligned &= after["destination_witness"] == target["leader_id"]
            elif target["duty"] in {"federation", "galactic_community"}:
                aligned &= after["destination_witness"] == [target["leader_id"]]
            if aligned and before["location"] != after["location"]:
                grade, verified = "assignment_observed", True
        elif target["proposal"] in BORDER_OPERATIONS:
            desired = [target["proposal"] == "close_borders"]
            if before["flags"] != desired and after["flags"] == desired:
                grade, verified = "border_state_observed", True
        else:
            old_ids = before["pending"].keys() | before["responses"].keys()
            responses = [result for msg_id, result in after["responses"].items() if msg_id not in old_ids]
            if responses == ["decline"] and not any(after["flags"]):
                grade, verified = "proposal_declined", True
            elif all(after["flags"]) and not any(before["flags"]):
                grade, verified = "relationship_observed", True
            elif after["pending"].keys() - old_ids:
                grade = "proposal_sent"
            elif prior and prior["pending"].keys() - old_ids:
                grade = "proposal_response_unknown"
    evidence = _evidence(save, posted, target, {"before": before, "after": after, "stage": grade},
                         verified, "player_diplomacy_" + grade)
    if grade != "unconfirmed":
        evidence["effect_stage"] = grade
    return evidence
