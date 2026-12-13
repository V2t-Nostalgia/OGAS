"""Player diplomacy workspace over the desktop grant, quote and Broker paths."""

from hashlib import sha256
import re
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass, replace
from time import monotonic
from types import SimpleNamespace
from typing import get_args
from uuid import uuid4

from iag.applications.native_discovery import query_native_actions
from iag.harness.contracts import SubmissionRequest
from iag.harness.native import EVENT_QUERY_DEPARTMENT
from iag.stellaris.execution.diplomacy_families import RESOLUTION, bindings as resolution_bindings
from iag.stellaris.execution.event_product import CATEGORIES
from iag.stellaris.execution.native_runtime import NativeRuntimeError
from iag.stellaris.execution.native_windows import current_session_status
from iag.stellaris.execution.player_diplomacy import _destinations
from iag.stellaris.execution.player_diplomacy_receipts import (
    DUTY_LOCATIONS, END_AGREEMENT, END_AGREEMENTS, PROPOSALS, RELATIONSHIP_OPERATIONS, read_effect, relation,
)
from iag.stellaris.execution.federation_departure import departure_terms
from iag.stellaris.execution.federation_association import OPERATIONS as ASSOCIATION_OPERATIONS, ASSOCIATION_ENDS
from iag.stellaris.execution.product_actions import (
    PRODUCT_ACTIONS, QUEUED_GALACTIC_STANCE, WINDOWS_462, WITHDRAW_GALACTIC_PROPOSAL, hook,
)
from iag.stellaris.execution.queued_galactic_stance import _community, _refs
from iag.stellaris.execution.system_claims import claim_level
from iag.stellaris.state.department_action_facts import saved_stockpile
from iag.stellaris.execution import player_espionage, senate_actions, subject_relationship, subject_terms, war_diplomacy
from iag.stellaris.execution.windows_managed_pending import (
    CAST_GALACTIC_VOTE, RESPOND_DIPLOMATIC_ACTION, VOTE_FEDERATION_ACTION, PendingRoute,
)
from iag.stellaris.game_knowledge import parse_clausewitz
from iag.stellaris.state.fleet_profiles import integer_scalar, integer_values, optional_section
from iag.stellaris.state.leader_actions import scalar, scoped_leaders
from iag.stellaris.state.saved_names import saved_object_name

from .player_event_windows import granted_categories
from .session_policy import SessionWriteDenied

PROPOSE = "propose_diplomatic_action"
ASSIGN = "assign_diplomatic_leader"
EVENT = "select_event_option"
RESPOND = "respond_to_diplomatic_action"
FEDERATION_VOTE = "vote_on_diplomatic_action"
COMMUNITY_VOTE = "cast_galactic_vote"
MEMBERSHIP_ACTIONS = ("join_galactic_community", "leave_galactic_community")
ASSOCIATION = "change_federation_association"
RELATIONSHIP = "change_diplomatic_relationship"
LEAVE = "leave_federation"
LAW = "propose_federation_law"
R20_ACTIONS = {*MEMBERSHIP_ACTIONS, ASSOCIATION, RELATIONSHIP, END_AGREEMENT, LEAVE, LAW}
LOG_ACTIONS = tuple(key for key, desc in PRODUCT_ACTIONS.items()
                    if desc.candidate_source and desc.candidate_source.endswith("situation_log:candidates"))
CLAIM_ACTIONS = ("add_system_claim", "remove_system_claim")
WAR_ACTIONS = tuple(key for key, desc in PRODUCT_ACTIONS.items()
                    if desc.candidate_source and desc.candidate_source.endswith("war_diplomacy:candidates"))
SPY_ACTIONS = (player_espionage.ASSIGN, player_espionage.START, player_espionage.CANCEL, player_espionage.AUTO)
NEGOTIATE = "negotiate_subject_agreement"
SUBJECT_ACTIONS = (subject_relationship.ACTION, subject_relationship.PROPOSE, NEGOTIATE)
SENATE_ACTIONS = tuple(action for action in (*senate_actions.OPERATIONS, senate_actions.BORROW, "end_senate_session")
                       if action in PRODUCT_ACTIONS)
PLEDGES = ("support_subject_independence", "change_secret_fealty", "change_subject_integration")
OBSERVATION = ("reveal_presence", "change_pre_ftl_trade", "change_pre_ftl_enlightenment")
IMPERIAL = ("change_imperial_council", "request_imperium_membership")
SCOPED_PACTS = (*PLEDGES, *OBSERVATION, *IMPERIAL, "invite_adopt_ideology", "change_ideological_rivalry",
                "change_waystation_pact", "ask_to_leave_federation")
TRADE = ("offer_trade_deal", "cancel_trade_deal")
DESKTOP_TARGETS = R20_ACTIONS.union(LOG_ACTIONS, CLAIM_ACTIONS, WAR_ACTIONS, SPY_ACTIONS,
                                   SUBJECT_ACTIONS, SENATE_ACTIONS, SCOPED_PACTS, TRADE)
ORIGIN = "desktop_game_diplomacy"
REQUEST = re.compile(r"[A-Za-z0-9_-]{1,64}")


@dataclass(frozen=True)
class Operation:
    id: str
    group: str
    action: str
    target: dict
    inputs: tuple = ()
    title: str | None = None
    category: str | None = None
    available: bool = True
    candidate_source: dict | None = None
    reason_code: str | None = None
    reason_text: str | None = None
    candidate_context: dict | None = None


def choice(name, values, labels):
    return {"name": name, "type": "choice",
            "options": [{"value": value, "label": labels.get(value, str(value))} for value in values]}


def _roster_names(visible):
    military = (visible.get("domains") or {}).get("military") or {}
    leaders = (military.get("leader_roster") or {}).get("leaders") or []
    return {row["leader_id"]: row["name"] for row in leaders if row.get("name")}


def response_status(save, proposal=None):
    if save is None:
        return None
    if save.get("settlement_tier") == "consumption_verified":
        return "consumed"
    if save.get("verified") is True and save.get("reason") == "federation_proposal_observed":
        return "sent"
    stage = save.get("effect_stage")
    if stage == "proposal_declined":
        return "rejected"
    if stage == "relationship_observed" and proposal != "guarantee_independence":
        return "accepted"
    if stage in {"trade_proposed", "proposal_sent", "association_proposal_observed", "subject_proposal_observed",
                 "release_request_observed", "peace_proposal_observed", "subject_terms_proposed"}:
        return "sent"
    if stage == "proposal_response_unknown":
        return "unknown"
    if save.get("verified") is True:
        return "confirmed"
    if save.get("verified") is False:
        return "rejected"
    return None


class GameDiplomacy:
    def __init__(self, bridge):
        self.bridge = bridge
        self.service = bridge.service
        self._offers = OrderedDict()
        self._proposal_observations = {}
        self._lock = threading.RLock()

    def _identity(self, payload=None):
        service = self.service
        identity = self.bridge.identity()
        if not identity or not identity["verified"] or identity["session_id"] != service.session_id:
            raise PermissionError("Confirm your player empire before opening in-game diplomacy.")
        country = identity["country_id"]
        if payload is not None and (payload.get("session_id") != service.session_id
                                    or type(payload.get("country_id")) is not int
                                    or payload["country_id"] != country):
            raise PermissionError("The in-game diplomacy request belongs to a different player or session.")
        return country

    def _proactive(self, country, labels, visible):
        snapshot = self.service.observations.snapshot
        index = snapshot.index
        session = self.service._windows_native_session or {}
        destinations = _destinations(index, country, require_communications=session.get("build_id") == WINDOWS_462)
        contacts = choice("target_country_id", destinations["proposals"], labels)
        for name in PROPOSALS:
            yield Operation(name, "proposals", PROPOSE, {"proposal": name}, (contacts,))
        leaders = scoped_leaders(index, country)
        names = _roster_names(visible)
        destination_labels = {**labels, None: ""}
        for duty, (_, leader_class) in DUTY_LOCATIONS.items():
            inputs = [choice("leader_id", (key for key, raw in leaders.items()
                                          if scalar(raw, "class") == leader_class), names)]
            target = {"duty": duty}
            if duty == "galactic_community":
                target["destination_id"] = None
            else:
                inputs.append(choice("destination_id", destinations[duty],
                                     destination_labels if duty in {"improve_relations", "harm_relations"} else {}))
            yield Operation(duty, "assignments", ASSIGN, target, tuple(inputs),
                            available=all(field["options"] for field in inputs) and bool(destinations[duty]))

    def _pending(self, country, reason, labels):
        service = self.service
        session = service._windows_native_session
        if (reason not in (None, "governance_required") or not session
                or session["country_id"] != country):
            return [], {"available": False, "items": [], "reason": reason or "read_only"}
        try:
            service._require_own_runtime()
            route = PendingRoute(service.executor.native_client(), session, local_player=True)
            inbound = route.enumerate(RESPOND_DIPLOMATIC_ACTION)
            federation = route.enumerate(VOTE_FEDERATION_ACTION)
            community = route.enumerate(CAST_GALACTIC_VOTE)
        except (NativeRuntimeError, OSError, SessionWriteDenied, ValueError) as error:
            return [], {"available": False, "items": [], "reason": str(error)}
        ops, items = [], []

        def add(id_, kind, title, initiator, operations):
            ops.extend(operations)
            items.append({"id": id_, "kind": kind, "title": title, "detail": labels.get(initiator),
                          "date": None, "action_ids": [op.id for op in operations]})

        for row in inbound.actions:
            key = f"respond/{row.pending_action_id}"
            add(key, "response", row.action_tag, row.actor_country_id, [
                Operation(f"{key}/{name}", "responses", RESPOND,
                          {"pending_action_id": row.pending_action_id, "accept": accept},
                          title=row.action_tag, available=allowed)
                for name, accept, allowed in (("accept", True, row.can_accept), ("reject", False, row.can_reject))])
        for row in federation.votes:
            if row.is_federation_vote:
                key = f"federation-vote/{row.pending_action_id}"
                add(key, "federation", row.action_tag, row.proposer_country_id, [
                    Operation(f"{key}/{name}", "federation", FEDERATION_VOTE,
                              {"pending_action_id": row.pending_action_id, "support": support}, title=row.action_tag,
                              available=row.vote_state != ("yes" if support else "no"),
                              reason_code="current_stance" if row.vote_state == ("yes" if support else "no") else None)
                    for name, support in (("support", True), ("oppose", False))])
        if (row := community.voting_resolution) is not None:
            key = f"community-vote/{row.resolution_id}"
            add(key, "community", row.resolution_type_key, row.proposer_country_id, [
                Operation(f"{key}/{stance}", "community", COMMUNITY_VOTE,
                          {"resolution_id": row.resolution_id, "stance": stance}, title=row.resolution_type_key,
                          available=row.country_stance != stance,
                          reason_code="current_stance" if row.country_stance == stance else None)
                for stance in ("support", "oppose", "abstain")])
        if session["build_id"] in PRODUCT_ACTIONS[QUEUED_GALACTIC_STANCE].builds:
            for row in community.proposed_resolutions:
                key = f"community-queue/{row.resolution_id}"
                operations = [
                    Operation(f"{key}/{stance}", "community", QUEUED_GALACTIC_STANCE,
                              {"resolution_id": row.resolution_id, "stance": stance},
                              title=row.resolution_type_key, available=row.country_stance != stance,
                              reason_code="current_stance" if row.country_stance == stance else None)
                    for stance in ("support", "oppose", "abstain")]
                if row.proposer_country_id == country:
                    operations.append(Operation(f"{key}/withdraw", "community", WITHDRAW_GALACTIC_PROPOSAL,
                                                {"resolution_id": row.resolution_id}))
                add(key, "community_queue", row.resolution_type_key, row.proposer_country_id, operations)
        return ops, {"available": True, "items": items,
                     "truncated": inbound.truncated or federation.truncated or community.truncated}

    def _resolution_cooldowns(self, snapshot, country, session, definitions, community):
        """Check saved resolution timers on the same paused frame and keep the engine tooltip."""
        timers = dict(community.get("type_timers", ()))
        timed = [key for key in definitions if key in timers]
        if not timed:
            return {}
        service = self.service
        try:
            service._require_own_runtime()
            client = service.executor.native_client()
            live = client.inspect_campaign_identity()
            if (live.get("date") != service.observations.game_date
                    or live.get("player_country_id") != country):
                return {}
            frame = current_session_status(client, session)
            if frame.get("paused") is not True or frame.get("authorized") is not True:
                return {}
            catalog = client.describe_recovered_commands(request_id="resolution-list-" + uuid4().hex)
            command = PRODUCT_ACTIONS[RESOLUTION].command
            if catalog.build_id != WINDOWS_462 or command not in catalog.commands:
                return {}
            disabled = {}
            for key in timed:
                exact = {"definition": key, "target": None}
                identity = sha256(f"{snapshot.identity.sha256}:{country}:{key}".encode()).hexdigest()
                validation = client.validate_constraint_candidate(
                    request_id="resolution-list-" + uuid4().hex, command_name=command, catalog=catalog,
                    expected_world=frame["world_identity"], expected_date=frame["game_date"],
                    candidate_identity=identity, bindings=resolution_bindings(RESOLUTION, exact, country, snapshot.index),
                    country_id=country,
                )
                if validation.native_is_valid is False and validation.native_reason:
                    disabled[key] = validation.native_reason
            return disabled
        except (NativeRuntimeError, OSError, SessionWriteDenied, RuntimeError, ValueError):
            return {}

    def _selector_operations(self, snapshot, country, reason, countries, visible):
        service = self.service
        session = service._windows_native_session
        if (reason not in (None, "governance_required") or not session
                or session["build_id"] != WINDOWS_462 or session["country_id"] != country):
            return []
        source = {"session_id": service.session_id, "snapshot_id": snapshot.identity.sha256}
        index = snapshot.index
        own = index.optional_numeric_map("country")[country]
        contacts = {row["country_id"]: row["name"] or str(row["country_id"]) for row in countries
                    if row["normal"] and row["country_id"] != country
                    and scalar(relation(own, row["country_id"]) or "", "communications") == "yes"}
        federations = {key: dict(parse_clausewitz(raw)) for key, raw in
                       index.optional_numeric_map("federation").items() if raw}
        members = {key: _refs(row, "members") for key, row in federations.items()}
        own_member = any(country in ids for ids in members.values())

        recipients = choice("recipient_country_id", sorted(contacts), contacts)
        federated = set().union(*members.values())
        for option in recipients["options"]:
            if option["value"] in federated:
                option.update(disabled=True, reason_code="recipient_already_federated")
        create_reason = ("player_already_federated" if own_member else
                         "no_federation_creation_candidates" if
                         not any(key not in federated for key in contacts) else None)
        operations = [Operation("create_federation", "federation", "create_federation",
                                {"federation_type": "default_federation"}, (recipients,),
                                reason_code=create_reason)]

        joins = []
        if not own_member:
            for federation_id, federation in sorted(federations.items()):
                president = federation.get("leader")
                if isinstance(president, str) and president.isdecimal():
                    recipient = int(president)
                    if recipient in contacts and recipient in members[federation_id]:
                        selection = choice("recipient_country_id", (recipient,), contacts)
                        joins.append(Operation(f"join_federation/{federation_id}", "federation", "join_federation",
                                               {"federation_id": federation_id}, (selection,)))
        operations.extend(joins or [Operation("join_federation", "federation", "join_federation", {},
                                              reason_code="player_already_federated" if own_member else
                                              "no_federation_join_candidates")])
        if own_member:
            federation_id = next(key for key, ids in members.items() if country in ids)
            for action, values, base in (
                ("invite_to_federation", contacts.keys() - federated, {"federation_type": "default_federation"}),
                ("kick_from_federation", members[federation_id] - {country}, {"federation_id": federation_id}),
            ):
                descriptor = PRODUCT_ACTIONS[action]
                choices = choice(descriptor.desktop_picker_field, sorted(values), contacts)
                operations.append(Operation(action, "federation", action, base, (choices,),
                                            reason_code=None if values else "no_federation_action_candidates"))

        definitions = service.diplomacy_resolution_definitions()
        community = _community(index)
        resolution_reason = ("player_not_community_member" if country not in _refs(community, "members")
                             else "resolution_rules_unavailable" if definitions is None
                             else "no_untargeted_resolution_definitions" if not definitions else None)
        choices = choice("definition", definitions if not resolution_reason else (), {})
        if not resolution_reason:
            rejected = self._resolution_cooldowns(snapshot, country, session, definitions, community)
            for option in choices["options"]:
                if reason_text := rejected.get(option["value"]):
                    option.update(disabled=True, reason_code="resolution_native_unavailable", reason_text=reason_text)
            if all(option.get("disabled") for option in choices["options"]):
                resolution_reason = "no_available_resolution_definitions"
        operations.append(Operation(RESOLUTION, "community", RESOLUTION, {"target": None}, (choices,),
                                    reason_code=resolution_reason))
        if country in _refs(_community(index), "members"):
            economy = visible.get("domains", {}).get("economy") or {}
            ideology = (economy.get("ideology") or {}).get("willpower") or {}
            targets = {
                "country": [{"value": {"kind": "country", "id": key}, "label": title}
                            for key, title in sorted(contacts.items())],
                "ideology": [{"value": {"kind": "ideology", "id": row["ideology_id"]},
                              "label": service.observations.display_name(row["type"]),
                              "adopted_here": row.get("adopted_here") is True}
                             for row in ideology.get("local_ideologies") or ()],
            }
            for kind, keys in service.diplomacy_targeted_definitions().items():
                if keys:
                    operations.append(Operation(f"{RESOLUTION}/{kind}", "community", RESOLUTION, {},
                                                (choice("definition", keys, {}),
                                                 {"name": "target", "type": "choice", "options": targets[kind]}),
                                                reason_code=None if targets[kind] else "no_community_targets"))
        if (service.observations.snapshot is not snapshot or service.session_id != source["session_id"]
                or service._windows_native_session is not session):
            return []
        return [replace(op, candidate_source=source, available=op.reason_code is None) for op in operations]

    def _log_operations(self, saved, advertised):
        for action in LOG_ACTIONS:
            if action not in advertised:
                continue
            descriptor = PRODUCT_ACTIONS[action]
            field = "first_contact_id" if action.endswith("first_contact") else "event_chain"
            groups = {True: [], False: []}
            for row in hook(descriptor.candidate_source)(action, saved, limit=sys.maxsize)["candidates"]:
                params = row["parameters"]
                identity = params[field]
                label = None
                if field == "event_chain":
                    display = self.service.observations.display_name
                    label = display(identity + "_title") or display(identity)
                groups[params["enabled"]].append({"value": identity, "label": label})
            for enabled, options in groups.items():
                if not options and (not enabled or groups[False]):
                    continue
                yield Operation(f"{action}/{'on' if enabled else 'off'}", "situation", action,
                                {"enabled": enabled}, ({"name": field, "type": "choice", "options": options},),
                                reason_code=None if options else "no_log_entries")

    def _claim_operations(self, saved, advertised):
        if not advertised.intersection(CLAIM_ACTIONS):
            return
        systems = ((saved.visible.get("domains") or {}).get("military") or {}).get("systems") or ()
        index = saved.snapshot.index
        raw = index.optional_numeric_map("galactic_object")
        # The strategic map includes charted systems outside the fleet projection.
        # Keep chart-only names undisclosed, just as the map does.
        own = index.optional_numeric_map("country").get(saved.actor) or ""
        known = {system["system_id"]: system.get("display_name") for system in systems}
        for key in integer_values(optional_section(own, "terra_incognita"), "systems"):
            known.setdefault(key, None)
        options = []
        for key, name in sorted(known.items()):
            if key not in raw:
                continue
            level = claim_level(index, key, saved.actor) if "claims" in raw[key] else 0
            if level is not None:
                options.append({"value": key, "label": name, "level": level})
        for action in CLAIM_ACTIONS:
            if action not in advertised:
                continue
            choices = options if action == "add_system_claim" else [o for o in options if o["level"]]
            yield Operation(action, "claims", action, {},
                            ({"name": "system_id", "type": "choice", "options": choices},
                             {"name": "claim_count", "type": "integer", "min": 1, "max": 2147483647}),
                            reason_code=None if choices else "no_claim_targets")

    def _war_operations(self, saved, advertised, contacts):
        if not advertised.intersection(WAR_ACTIONS):
            return
        display = self.service.observations.display_name
        keys = self.service.diplomacy_war_goals()
        goals = choice("war_goal_type_key", keys or (), {key: display(key) for key in keys or ()})
        missing = "war_goal_catalog_unavailable" if keys is None else "no_war_goal_definitions" if not keys else None
        if war_diplomacy.DECLARE in advertised:
            recipients = choice("target_country_id", sorted(contacts), contacts)
            yield Operation(war_diplomacy.DECLARE, "wars", war_diplomacy.DECLARE, {}, (recipients, goals),
                            reason_code=missing if contacts else "no_war_contacts")
        diplomacy = (saved.visible.get("domains") or {}).get("diplomacy") or {}
        known = set(diplomacy.get("active_war_ids") or ())
        current = saved.snapshot.index._memo(("diplomacy_wars",), lambda: war_diplomacy.wars(saved.snapshot.index))
        for war_id in sorted(known.intersection(current)):
            war = current[war_id]
            if war["ended"]:
                continue
            if saved.actor in war["defenders"]:
                opponents = war["attackers"]
                action = war_diplomacy.DEFENDER
                if action in advertised:
                    yield Operation(f"{action}/war/{war_id}", "wars", action, {"war_id": war_id}, (goals,),
                                    reason_code=missing)
            elif saved.actor in war["attackers"]:
                opponents = war["defenders"]
            else:
                continue
            for action in WAR_ACTIONS:
                if action not in advertised or action in (war_diplomacy.DEFENDER, war_diplomacy.DECLARE):
                    continue
                for other in sorted(contacts.keys() & set(opponents)):
                    yield Operation(f"{action}/war/{war_id}/country/{other}", "wars", action,
                                    {"war_id": war_id, "target_country_id": other},
                                    candidate_context={"target_name": contacts[other]})

    def _senate_operations(self, saved, advertised, contacts):
        index = saved.snapshot.index
        for action in SENATE_ACTIONS:
            if action not in advertised:
                continue
            reader = hook(PRODUCT_ACTIONS[action].candidate_source)
            rows = index._memo(("senate_choices", saved.actor, action),
                               lambda: reader(action, saved, limit=sys.maxsize)["candidates"])
            lenders = {}
            for row in rows:
                target, evidence = row["parameters"], row["evidence"]
                ref = target["resolution_id"]
                if action == senate_actions.BORROW:
                    other = target["target_country_id"]
                    if other in contacts:
                        lenders.setdefault((ref, other, evidence["definition"]), []).append(target["favors"])
                    continue
                yield Operation(f"{action}/resolution/{ref}", "community", action, target,
                                candidate_context={"definition": evidence["definition"],
                                                   "proposer_country_id": evidence.get("proposer_country_id")})
            for (ref, other, key), counts in lenders.items():
                yield Operation(f"{action}/resolution/{ref}/country/{other}", "community", action,
                                {"resolution_id": ref, "target_country_id": other},
                                (choice("favors", counts, {}),),
                                candidate_context={"definition": key, "target_name": contacts[other]})

    def _pact_operations(self, saved, advertised, contacts, names):
        index = saved.snapshot.index
        for action in (*SCOPED_PACTS, *TRADE):
            if action not in advertised:
                continue
            descriptor = PRODUCT_ACTIONS[action]
            if action == "offer_trade_deal":
                stock = saved_stockpile(index.numeric_map("country")[saved.actor]) or {}
                resources = get_args(descriptor.spec.target_model.model_fields["resource"].annotation)
                caps = {key: min(int(stock[key]), 4294967294) for key in resources if stock.get(key, 0) >= 1}
                if caps and contacts:
                    materials = choice("resource", caps, {})
                    for option in materials["options"]:
                        option["max"] = caps[option["value"]]
                    yield Operation(action, "proposals", action, {},
                                    (choice("target_country_id", sorted(contacts), contacts), materials,
                                     choice("years", [0, *range(10, 31)], {}),
                                     {"type": "integer", "name": "amount", "min": 1, "max": max(caps.values())}))
                continue
            reader = hook(descriptor.candidate_source)
            rows = index._memo(("pact_choices", saved.actor, action),
                               lambda: reader(action, saved, limit=sys.maxsize)["candidates"])
            options = {}
            labels = names if action in OBSERVATION else contacts
            for row in rows:
                target = row["parameters"]
                other = target["target_country_id"]
                if other not in labels:
                    continue
                if action == "cancel_trade_deal":
                    yield Operation(f"{action}/{other}/{target['deal_id']}", "proposals", action, target,
                                    candidate_context={"target_name": labels[other]})
                else:
                    options.setdefault(target["operation"], []).append(other)
            group = "subjects" if action in PLEDGES else "community" if action in IMPERIAL else "proposals"
            for operation, ids in options.items():
                yield Operation(f"{action}/{operation}", group, action, {"operation": operation},
                                (choice("target_country_id", sorted(set(ids)), labels),))

    def _paired_operations(self, saved, advertised, contacts):
        index, owner = saved.snapshot.index, saved.actor
        for action in (*SUBJECT_ACTIONS, *SPY_ACTIONS):
            if action not in advertised:
                continue
            reader = hook(PRODUCT_ACTIONS[action].candidate_source)
            rows = index._memo(("paired_diplomacy", owner, action),
                               lambda: reader(action, saved, limit=sys.maxsize)["candidates"])
            if action == NEGOTIATE:
                choices = {}
                for row in rows:
                    target = row["parameters"]
                    other = target["target_country_id"]
                    if other in contacts:
                        key = (target["agreement_id"], other, row["evidence"]["current"])
                        choices.setdefault(key, []).append(target[subject_terms.TERM])
                for (agreement, other, current), terms in choices.items():
                    yield Operation(f"{action}/agreement/{agreement}", "subjects", action,
                                    {"agreement_id": agreement, "target_country_id": other},
                                    (choice(subject_terms.TERM, terms, {}),),
                                    candidate_context={"target_name": contacts[other], "current_term": current})
                continue
            if action in SUBJECT_ACTIONS:
                for row in rows:
                    target = row["parameters"]
                    other = target["target_country_id"]
                    if other not in contacts:
                        continue
                    suffix = f"agreement/{target['agreement_id']}" if "agreement_id" in target else f"country/{other}"
                    yield Operation(f"{action}/{target['operation']}/{suffix}", "subjects", action, target,
                                    candidate_context={"target_name": contacts[other]})
                continue
            networks = {}
            for row in rows:
                other = row["evidence"]["target_country_id"]
                if other in contacts:
                    networks.setdefault((row["parameters"]["spy_network_id"], other), []).append(row["parameters"])
            leaders = _roster_names(saved.visible) if action == player_espionage.ASSIGN else {}
            for (network, other), targets in networks.items():
                if action == player_espionage.AUTO:
                    for target in targets:
                        identity = target["operation_id"]
                        direction = "on" if target["enabled"] else "off"
                        yield Operation(f"{action}/network/{network}/operation/{identity}/{direction}",
                                        "espionage", action, target, candidate_context={"target_name": contacts[other]})
                    continue
                base, inputs = {"spy_network_id": network}, ()
                if action == player_espionage.START:
                    base["operation_type_key"] = player_espionage.GATHER
                else:
                    field = "leader_id" if action == player_espionage.ASSIGN else "operation_id"
                    values = sorted({item[field] for item in targets})
                    inputs = (choice(field, values, leaders),)
                yield Operation(f"{action}/network/{network}", "espionage", action, base, inputs,
                                candidate_context={"target_name": contacts[other]})

    def _agreement_operations(self, saved, contacts):
        index = saved.snapshot.index
        def active_agreements():
            source = hook(PRODUCT_ACTIONS[END_AGREEMENT].candidate_source)
            rows = source(END_AGREEMENT, saved, limit=len(index.optional_numeric_map("country"))
                          * len(END_AGREEMENTS))["candidates"]
            return tuple(row["parameters"] for row in rows)

        active = index._memo(("diplomacy_active_agreements", saved.actor), active_agreements)
        for key in END_AGREEMENTS:
            countries = sorted(r["target_country_id"] for r in active if r["agreement"] == key
                               and r["target_country_id"] in contacts)
            yield Operation(f"{END_AGREEMENT}/{key}", "proposals", END_AGREEMENT, {"agreement": key},
                            (choice("target_country_id", countries, contacts),),
                            reason_code=None if countries else "no_active_agreement")

    def _federation_name(self, raw):
        name = saved_object_name(raw)
        if not name:
            return None
        return name["key"] if name.get("literal") else self.service.observations.saved_display_name(name)

    def _member_operations(self, saved, advertised, contacts):
        index, actor = saved.snapshot.index, saved.actor
        federation = integer_scalar(index.optional_numeric_map("country")[actor], "federation")
        raw = index.optional_numeric_map("federation").get(federation)
        if not raw or actor not in integer_values(raw, "members"):
            return
        leader = integer_scalar(raw, "leader")
        target = {"federation_id": federation}
        context = dict(target, federation_name=self._federation_name(raw))
        if LEAVE in advertised:
            terms = departure_terms(index, actor, federation)
            yield Operation(f"{LEAVE}/{federation}", "federation", LEAVE, target,
                            candidate_context={**context, **terms, "truce_countries": [
                                contacts.get(identity, str(identity)) for identity in terms["truce_country_ids"]]},
                            reason_code="federation_chair" if leader == actor else
                            "federation_leader_unknown" if leader is None else None)
        if LAW in advertised:
            definitions = self.service.diplomacy_federation_laws()
            progression = optional_section(raw, "federation_progression")
            current = set(dict(parse_clausewitz(optional_section(progression, "laws"))).values())
            available = [key for key in definitions or () if key not in current]
            labels = {key: self.service.observations.display_name(key) or key for key in available}
            yield Operation(f"{LAW}/{federation}", "federation", LAW, target,
                            (choice("law", available, labels),), candidate_context=context,
                            reason_code="federation_leader_unknown" if leader is None else
                            "no_federation_laws" if not available else None)

    def _r20_operations(self, snapshot, country, execution, countries, visible):
        service = self.service
        session = service._windows_native_session
        if (execution["reason"] not in (None, "governance_required") or not session
                or session["build_id"] != WINDOWS_462 or session["country_id"] != country):
            return []
        advertised = {row["action_type"] for row in execution["actions"]}
        source = {"session_id": service.session_id, "snapshot_id": snapshot.identity.sha256}
        index = snapshot.index
        own = index.optional_numeric_map("country")[country]
        contacts = {row["country_id"]: row["name"] or str(row["country_id"]) for row in countries
                    if row["normal"] and row["country_id"] != country
                    and scalar(relation(own, row["country_id"]) or "", "communications") == "yes"}
        saved = SimpleNamespace(snapshot=snapshot, actor=country, visible=visible)
        operations = [*self._log_operations(saved, advertised), *self._claim_operations(saved, advertised)]
        operations.extend(self._war_operations(saved, advertised, contacts))
        operations.extend(self._paired_operations(saved, advertised, contacts))
        operations.extend(self._pact_operations(saved, advertised, contacts, {
            row["country_id"]: row["name"] or str(row["country_id"]) for row in countries
        }))
        operations.extend(self._senate_operations(saved, advertised, contacts))
        if END_AGREEMENT in advertised:
            operations.extend(self._agreement_operations(saved, contacts))
        if advertised & {LEAVE, LAW}:
            operations.extend(self._member_operations(saved, advertised, contacts))

        def eligible(action, target):
            return bool(hook(PRODUCT_ACTIONS[action].candidate_source)(
                action, saved, target=target, limit=1)["candidates"])

        community = _community(index)
        member = country in _refs(community, "members")
        for action in MEMBERSHIP_ACTIONS:
            if action in advertised:
                reason = (None if eligible(action, {}) else "community_unavailable" if not community else
                          "already_community_member" if member else "not_community_member")
                operations.append(Operation(action, "community", action, {}, reason_code=reason,
                                            candidate_context={"community_member": member}))

        if RELATIONSHIP in advertised:
            # Enumerate saved possibilities once. Exact revalidation stays on the
            # quote path. Recomputing all contacts per option stalls a mature save.
            source_fn = hook(PRODUCT_ACTIONS[RELATIONSHIP].candidate_source)
            rows = source_fn(RELATIONSHIP, saved, limit=len(index.optional_numeric_map("country"))
                             * len(RELATIONSHIP_OPERATIONS))["candidates"]
            allowed = {(r["parameters"]["target_country_id"], r["parameters"]["operation"]) for r in rows}
            for direction in RELATIONSHIP_OPERATIONS:
                choices = choice("target_country_id", sorted(contacts), contacts)
                for option in choices["options"]:
                    recipient = option["value"]
                    if (recipient, "end_rivalry") in allowed or (recipient, "declare_rivalry") in allowed:
                        option["current_rival"] = (recipient, "end_rivalry") in allowed
                    if (recipient, direction) not in allowed:
                        reason = ("rivalry_already_active" if direction == "declare_rivalry" else
                                  "rivalry_not_active" if direction == "end_rivalry" else "relationship_not_observed")
                        option.update(disabled=True, reason_code=reason)
                operations.append(Operation(f"{RELATIONSHIP}/{direction}", "proposals", RELATIONSHIP,
                                            {"operation": direction}, (choices,),
                                            reason_code=None if any(not row.get("disabled") for row in choices["options"])
                                            else "no_relationship_candidates"))

        if ASSOCIATION in advertised:
            for federation_id, raw in sorted(index.optional_numeric_map("federation").items()):
                federation = dict(parse_clausewitz(raw))
                members, associates = _refs(federation, "members"), _refs(federation, "associates")
                insider = country in members
                recipients = contacts.keys() - members if insider else contacts.keys() & members
                if not insider and not recipients:
                    continue
                name = self._federation_name(raw)
                for direction in ASSOCIATION_OPERATIONS:
                    if insider != (direction in {"offer_association", "revoke_association"}):
                        continue
                    choices = choice("target_country_id", sorted(recipients), contacts)
                    for option in choices["options"]:
                        associate = option["value"] if insider else country
                        option["current_associate"] = associate in associates
                        target = {"operation": direction, "target_country_id": option["value"],
                                  "federation_id": federation_id}
                        if not eligible(ASSOCIATION, target):
                            option.update(disabled=True, reason_code=(
                                "not_associated" if direction in ASSOCIATION_ENDS else "already_associated"))
                    operations.append(Operation(f"{ASSOCIATION}/{direction}/{federation_id}", "federation",
                                                ASSOCIATION, {"operation": direction, "federation_id": federation_id},
                                                (choices,), reason_code=None if
                                                any(not row.get("disabled") for row in choices["options"])
                                                else "no_association_candidates",
                                                candidate_context={"federation_id": federation_id,
                                                                   "federation_name": name}))
        if (service.observations.snapshot is not snapshot or service.session_id != source["session_id"]
                or service._windows_native_session is not session):
            return []
        return [replace(op, candidate_source=source, available=op.reason_code is None) for op in operations]

    def _state(self, country, locale):
        service = self.service
        execution = service.desktop_execution(country)
        snapshot = service.observations.snapshot
        visible = service.observations.visible(country, None)
        events = self.bridge._player_events((visible.get("game_version"), visible.get("player_events")), locale)
        countries = service.observations.countries()
        labels = {row["country_id"]: row["name"] for row in countries}
        ops = list(self._proactive(country, labels, visible))
        pending_ops, pending = self._pending(country, execution["reason"], labels)
        ops.extend(pending_ops)
        if snapshot is service.observations.snapshot and snapshot and visible["snapshot_id"] == snapshot.identity.sha256:
            ops.extend(self._selector_operations(snapshot, country, execution["reason"], countries, visible))
            ops.extend(self._r20_operations(snapshot, country, execution, countries, visible))
        for event in events["items"]:
            if event["source"] != "runtime":
                continue
            for option in event["options"]:
                ordinal = option["definition_ordinal"]
                open_id = event["open_event_id"]
                label = next((row["text"] for row in option["labels"] if row["text"]), None)
                ops.append(Operation(f"event/{open_id}/{ordinal}", "events", EVENT,
                                     {"open_event_id": open_id, "option_index": ordinal},
                                     title=label, category=event["category"], available=option["available"],
                                     reason_code=option.get("reason_code"), reason_text=option.get("reason_text")))
        return execution, events, pending, ops

    def _authorization(self, country, execution, operation):
        if operation.action == EVENT:
            return ("granted" if operation.category in granted_categories(self.service, country) else "off"
                    ) if execution["player_event_selection_supported"] else "unavailable"
        row = next((item for item in execution["actions"] if item["action_type"] == operation.action), None)
        if row is None:
            return "unavailable"
        return ("granted" if row["granted"] else "off") if row["supported"] else "unavailable"

    def _public_operation(self, country, execution, operation):
        descriptor = PRODUCT_ACTIONS[operation.action]
        row = next((r for r in execution["actions"] if r["action_type"] == operation.action), {})
        qualification = row.get("capability", {}).get("qualification")
        picker = descriptor.desktop_picker_field or (
            "target_country_id" if operation.action in {ASSOCIATION, RELATIONSHIP} else None)
        if operation.action in DESKTOP_TARGETS and operation.inputs:
            picker = next((field["name"] for field in operation.inputs if field["type"] == "choice"), picker)
        target = {key: str(value) if key == "pending_action_id" else value for key, value in operation.target.items()}
        return {"id": operation.id, "group": operation.group, "action_type": operation.action,
                "target": target, "inputs": operation.inputs, "title": operation.title,
                "authorization": self._authorization(country, execution, operation), "qualification": qualification,
                "candidate_available": operation.available,
                **({"picker_field": picker, "name": row.get("text", {
                    "zh-CN": {"name": descriptor.name_zh}, "en": {"name": descriptor.name_en},
                })} if picker or operation.action in DESKTOP_TARGETS else {}),
                **({"candidate_source": operation.candidate_source} if operation.candidate_source is not None else {}),
                **({"reason_code": operation.reason_code} if operation.reason_code is not None else {}),
                **({"reason_text": operation.reason_text} if operation.reason_text is not None else {}),
                **({"candidate_context": operation.candidate_context} if operation.candidate_context is not None else {})}

    def _receipt(self, row, save=None, execution=None):
        payload, result = row["payload"], row["result"] or {}
        descriptor = PRODUCT_ACTIONS.get(payload["action_type"])
        display = {}
        if descriptor:
            display["name"] = {"zh-CN": {"name": descriptor.name_zh}, "en": {"name": descriptor.name_en}}
        if key := payload.get("pending_title_key"):
            title = self._pending_title(key, payload["action_type"] in {RESPOND, FEDERATION_VOTE})
            if title:
                display["target_name"] = title
        native = result.get("evidence", {}).get("native_result", {}).get("evidence", {}).get("backend_evidence", {})
        price = (execution or {}).get("validated_price") or (native.get("execution_receipt") or {}).get("validated_price")
        if price:
            display["validated_price"] = {key: price[key] for key in ("price_status", "price") if key in price}
        blocked = native.get("event_option_unavailable", {}) if payload["action_type"] == EVENT else {}
        provenance = {key: save[key] for key in
                      ("save_sha256", "save_date", "posted_game_date", "verified", "effect_stage")
                      if save is not None and key in save}
        return {**display, "request_id": payload["request_id"], "action_type": payload["action_type"],
                "operation_id": payload["operation_id"],
                "related_commitment": payload.get("related_commitment"),
                "status": response_status(save, payload["target"].get("proposal")) or {
                    "dispatching": "pending", "accepted": "pending", "rejected": "rejected",
                }.get(row["state"], "unknown"),
                "target": payload["target"], "game_date": payload["game_date"],
                "save_date": (save or {}).get("save_date"),
                **({"save_evidence": provenance} if provenance else {}),
                **({key: payload[key] for key in ("candidate_context", "target_name") if key in payload}
                   if payload["action_type"] in DESKTOP_TARGETS else {}),
                "reason": (save or {}).get("reason") or blocked.get("reason_text") or result.get("error"),
                **({"reason_code": blocked["reason_code"]} if blocked else {})}

    def _pending_title(self, key, diplomatic):
        display = self.service.observations.display_name
        return display(key) or (display(f"{key.upper()}_TITLE") if diplomatic else None)

    def _receipts(self, country, *, commitments=None):
        service = self.service
        rows = [r for r in service.store.executions(service.session_id, country, limit=100)
                if r["payload"].get("origin") == ORIGIN
                and (commitments is None or r["payload"].get("related_commitment") in commitments)]
        requests = {}
        for row in rows:
            if run := (row["result"] or {}).get("run_id"):
                requests.setdefault(row["payload"]["application_id"], []).append(run)
        evidence = service.desktop_receipt_evidence(country, requests) if requests else {}
        output = []
        with self._lock:
            latest = {}
            for row in rows:
                observed = evidence.get((row["result"] or {}).get("run_id"), {}).get("evidence", {})
                save = observed.get("save_evidence")
                if save is None and row["payload"]["action_type"] == PROPOSE and row["state"] == "accepted":
                    save = self._proposal_observation(row, country)
                    if save and save.get("effect_stage") in {"proposal_sent", "proposal_response_unknown"}:
                        latest[row["request_id"]] = save
                output.append(self._receipt(row, save, observed.get("execution_receipt")))
            if commitments is None:
                self._proposal_observations = latest
        return output

    def commitment_receipts(self, country, commitments):
        ids = {row["commitment_id"] for row in commitments}
        return self._receipts(country, commitments=ids) if ids else []

    def _proposal_observation(self, row, country):
        """Render intermediate outgoing proposals before a final Native receipt exists."""
        payload = row["payload"]
        native = row["result"].get("evidence", {}).get("native_result", {}).get("evidence", {}).get("backend_evidence", {})
        basis = native.get("execution_receipt", {}).get("department_effect_basis")
        observations = self.service.observations
        snapshot, date = observations.snapshot, observations.game_date
        if (not basis or not snapshot or not date or not payload["game_date"] or date < payload["game_date"]
                or snapshot.identity.sha256 == basis.get("save_sha256")):
            return None
        previous = self._proposal_observations.get(row["request_id"])
        if previous and previous["save_sha256"] == snapshot.identity.sha256:
            return previous
        save = {"name": observations.original.name, "sha256": snapshot.identity.sha256,
                "date": date, "gamestate": snapshot.index.text}
        result = read_effect(PROPOSE, payload["target"], country, save, {"game_date": payload["game_date"],
                             "department_effect_basis": basis, "previous_save_effect": previous})
        if result.get("effect_stage") == "proposal_response_unknown" and previous:
            # Keep the original queue witness while the response is still unknown.
            result["observed"]["after"]["pending"] = previous["observed"]["after"]["pending"]
        return result if result.get("effect_stage") in {"proposal_sent", "proposal_response_unknown"} else None

    def view(self, locale=None, commitment_id=None):
        country = self._identity()
        execution, events, pending, ops = self._state(country, locale)
        commitment = None
        if commitment_id is not None:
            record = self._commitment(country, commitment_id)
            proposal = (record.get("execution") or {}).get("proposal")
            commitment = {
                "commitment_id": commitment_id, "text": record["text"],
                "country_id": int(record["country_id"]), "counterparty_id": int(record["counterparty_ids"][0]),
            }
            if country == commitment["country_id"]:
                ops = [op for op in ops if op.action == PROPOSE
                       and (proposal is None or op.target["proposal"] == proposal)]
            else:
                links = self._incoming_commitments(commitment["country_id"], country, proposal=proposal)
                ops = [op for op in ops if op.action == RESPOND
                       and links.get(op.target["pending_action_id"]) == commitment_id]
            active_ids = {op.id for op in ops}
            pending = {**pending, "items": [item for item in pending["items"]
                                           if active_ids.intersection(item["action_ids"])]}
            events = {**events, "items": []}
        # Pending action tags and resolution keys are identities, not titles.
        # Reuse the cached game catalogue (including the current playset).
        display_name = self.service.observations.display_name
        for item in pending["items"]:
            key = item["title"]
            title = self._pending_title(key, item["kind"] in {"response", "federation"})
            item.update(title=title, title_key=key)
        actions = [self._public_operation(country, execution, op) for op in ops]
        for action in actions:
            if action["action_type"] in SENATE_ACTIONS:
                action["title"] = display_name(action["candidate_context"]["definition"])
            if action["action_type"] != "propose_galactic_resolution":
                continue
            for field in action["inputs"]:
                if field["name"] == "definition":
                    for option in field["options"]:
                        if option["label"] == option["value"]:
                            option["label"] = display_name(option["value"])
        return {"schema": "ogas.desktop.game_diplomacy.v1", "session_id": self.service.session_id,
                "country_id": country, "available": True,
                "write_allowed": execution["reason"] is None and execution["paused"] is True,
                "reason": execution["reason"] or (None if execution["paused"] is True else "game_not_paused"),
                "actions": actions,
                "player_events": events, "pending": pending,
                "receipts": self._receipts(country, commitments={commitment_id} if commitment else None),
                **({"commitment": commitment} if commitment else {})}

    def _guard(self, country, action):
        allowed, reason = self.service.autonomous_domain_allowed(country, action)
        if not allowed:
            raise SessionWriteDenied(reason)

    def _commitment(self, country, commitment_id):
        if not isinstance(commitment_id, str):
            raise ValueError("Select a Galaxy Meeting commitment.")
        service = self.service
        context = service.political_context(country)
        record = next((row for row in context.get("commitments", ())
                       if row["commitment_id"] == commitment_id and row["state"] == "active"), None)
        if (context.get("game_session_id") != service.session_id or record is None
                or len(record["counterparty_ids"]) != 1):
            raise PermissionError("The commitment is not an active bilateral record in this session.")
        author, other = int(record["country_id"]), int(record["counterparty_ids"][0])
        if (country not in (author, other) or author == other
                or not all(service._diplomacy_participant(party) for party in (author, other))):
            raise PermissionError("Both parties must participate in Galaxy Meeting.")
        terms = record.get("execution")
        if terms is not None and (terms["kind"] != "vanilla_proposal" or terms["proposal"] not in PROPOSALS
                                  or (terms["actor_country_id"], terms["target_country_id"]) != (author, other)):
            raise PermissionError("The commitment does not designate a supported vanilla proposal for these parties.")
        return record

    def _validate_commitment(self, country, operation, target, commitment_id):
        """A political record can label a Native operation without authorizing it."""
        if commitment_id is None:
            return
        if operation.action not in (PROPOSE, RESPOND):
            raise ValueError("Select a vanilla proposal or response for the Galaxy Meeting commitment.")
        record = self._commitment(country, commitment_id)
        author, other = int(record["country_id"]), int(record["counterparty_ids"][0])
        proposal = (record.get("execution") or {}).get("proposal")
        if operation.action == PROPOSE:
            if ((country, target["target_country_id"]) != (author, other) or target["proposal"] not in PROPOSALS
                    or (proposal is not None and target["proposal"] != proposal)):
                raise PermissionError("The proposal does not match the commitment's parties or terms.")
        elif (country != other
              or self._incoming_commitments(author, other, proposal=proposal).get(target["pending_action_id"]) != commitment_id):
            raise PermissionError("The saved incoming proposal is not uniquely linked to this commitment.")

    def _incoming_commitments(self, author, recipient, *, proposal=None):
        service = self.service
        matches = {}
        for row in service.store.executions(service.session_id, author, limit=100):
            payload = row["payload"]
            if (row["state"] != "accepted" or payload.get("origin") != ORIGIN
                    or payload.get("action_type") != PROPOSE or not payload.get("related_commitment")
                    or payload["target"]["target_country_id"] != recipient
                    or (proposal is not None and payload["target"]["proposal"] != proposal)
                    or not PROPOSALS[payload["target"]["proposal"]][2]):
                continue
            save = self._proposal_observation(row, author)
            if save is None or save.get("effect_stage") != "proposal_sent":
                continue
            observed = save["observed"]
            before, after = observed["before"], observed["after"]
            introduced = after["pending"].keys() - before["pending"].keys() - before["responses"].keys()
            if len(introduced) == 1:
                pending_id = int(introduced.pop())
                matches.setdefault(pending_id, set()).add(payload["related_commitment"])
        return {pending_id: ids.pop() for pending_id, ids in matches.items() if len(ids) == 1}

    def quote(self, payload):
        country = self._identity(payload)
        execution, _, _, ops = self._state(country, None)
        operation = next((op for op in ops if op.id == payload.get("operation_id")), None)
        if operation is None:
            raise ValueError("The selected diplomatic operation is no longer available.")
        self._guard(country, operation.action)
        target = payload.get("target")
        base = self._public_operation(country, execution, operation)["target"]
        fields = {item["name"] for item in operation.inputs}
        if (not isinstance(target, dict) or set(target) != set(base) | fields
                or any(target[key] != value for key, value in base.items())):
            raise ValueError("The target does not match the selected diplomatic operation.")
        if operation.action == RESOLUTION and not operation.target:
            if any(not any(item["value"] == target[field["name"]] and not item.get("disabled")
                           for item in field["options"]) for field in operation.inputs):
                raise ValueError("The target is outside the current resolution candidates.")
        if operation.action in DESKTOP_TARGETS:
            if not operation.available:
                raise ValueError("The target is outside the current diplomatic candidates.")
            for field in operation.inputs:
                value = target[field["name"]]
                if field["type"] == "integer":
                    if type(value) is not int or not field["min"] <= value <= field["max"]:
                        raise ValueError("The requested quantity is outside the allowed range.")
                elif not any(item["value"] == value and not item.get("disabled") for item in field["options"]):
                    raise ValueError("The target is outside the current diplomatic candidates.")
        if operation.action == "offer_trade_deal":
            resources = next(field for field in operation.inputs if field["name"] == "resource")
            maximum = next(opt["max"] for opt in resources["options"] if opt["value"] == target["resource"])
            if target["amount"] > maximum:
                raise ValueError("The trade amount exceeds the available stockpile.")
        exact = {**target, **operation.target}
        entry = PRODUCT_ACTIONS[operation.action]
        session_id = payload["session_id"]
        self.service.require_scope(session_id, country)
        adapter = self.service.native_ports.adapters[entry.application].service(session_id, country)
        role = CATEGORIES[operation.category].department if operation.action == EVENT else entry.role
        commitment_id = payload.get("related_commitment")
        self._validate_commitment(country, operation, exact, commitment_id)
        marker = EVENT_QUERY_DEPARTMENT.set(role)
        try:
            result = query_native_actions(adapter, action_type=operation.action, target=exact, limit=1, allow_pause=False)
        finally:
            EVENT_QUERY_DEPARTMENT.reset(marker)
        with self._lock:
            for offer in result["instances"]:
                self._offers[offer["instance_id"]] = (
                    session_id, country, operation, role, base | {k: target[k] for k in fields}, commitment_id, monotonic(),
                )
            while len(self._offers) > 64:
                self._offers.popitem(last=False)
        return result

    def submit(self, payload):
        service = self.service
        country = self._identity(payload)
        request_id = payload.get("request_id")
        if not isinstance(request_id, str) or REQUEST.fullmatch(request_id) is None:
            raise ValueError("An explicit diplomatic request ID is required.")
        ledger_id = f"desktop-diplo-{request_id}"
        session_id, handle = payload["session_id"], payload.get("instance_id")
        if not isinstance(handle, str):
            raise ValueError("A fresh diplomatic quote is required.")
        operation_id = payload.get("operation_id")
        commitment_id = payload.get("related_commitment")
        with self._lock:
            if previous := service.store.execution(ledger_id):
                recorded = previous["payload"]
                if ((previous["session_id"], previous["country_id"], recorded.get("operation_id"),
                     recorded.get("instance_id")) != (session_id, country, operation_id, handle)
                        or recorded.get("origin") != ORIGIN or recorded.get("related_commitment") != commitment_id):
                    raise ValueError("Request ID already belongs to a different diplomatic offer.")
                return {"receipt": self._receipt(previous)}
            offer = self._offers.get(handle)
            if (offer is None or offer[:2] != (session_id, country) or offer[2].id != operation_id
                    or monotonic() - offer[-1] > 45):
                raise ValueError("The diplomatic quote is absent or expired. Request a fresh quote.")
            _, _, operation, role, target, quoted_commitment_id, _ = offer
            if commitment_id != quoted_commitment_id:
                raise ValueError("The commitment does not match the selected diplomatic quote.")
            self._guard(country, operation.action)
            self._validate_commitment(country, operation, {**target, **operation.target}, commitment_id)
            entry = PRODUCT_ACTIONS[operation.action]
            original = {"origin": ORIGIN, "request_id": request_id, "operation_id": operation_id,
                        "instance_id": handle, "action_type": operation.action, "application_id": entry.application,
                        "target": target, "game_date": service.observations.game_date}
            if operation.action in {RESPOND, FEDERATION_VOTE, COMMUNITY_VOTE, "set_galactic_proposal_stance",
                                    "withdraw_galactic_proposal"} and operation.title:
                original["pending_title_key"] = operation.title
            if operation.action in DESKTOP_TARGETS:
                if operation.candidate_context is not None:
                    original["candidate_context"] = operation.candidate_context
                names = [item["label"] for field in operation.inputs if field["type"] == "choice"
                         for item in field["options"] if item.get("label") and item["value"] == target.get(field["name"])]
                if names:
                    original["target_name"] = names[0]
            if commitment_id is not None:
                original["related_commitment"] = commitment_id
            service.store.claim_execution(ledger_id, session_id, country, original)
            del self._offers[handle]
        request = SubmissionRequest(intent_id=ledger_id, idempotency_key=ledger_id, session_id=session_id,
                                    country_id=str(country), application_id=entry.application, role=role,
                                    plan_id=ledger_id, node_id=operation.action, action_type=operation.action,
                                    arguments={"instance_id": handle})
        try:
            result = service.submit(request)
            result = result.model_dump(mode="json") if hasattr(result, "model_dump") else result
        except (SessionWriteDenied, ValueError, PermissionError) as error:
            result = {"accepted": False, "error": str(error)}
        except (NativeRuntimeError, OSError) as error:
            result = {"accepted": False, "error": str(error), "evidence": {"outcome_tier": "indeterminate"}}
        state = ("uncertain" if result.get("evidence", {}).get("outcome_tier") == "indeterminate" else
                 "accepted" if result.get("accepted") else "rejected")
        service.store.finish_execution(ledger_id, result, state)
        return {"receipt": self._receipt(service.store.execution(ledger_id))}
