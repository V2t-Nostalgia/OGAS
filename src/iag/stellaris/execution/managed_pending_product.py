"""Table-driven pending diplomacy for bound managed and local-player sessions."""
from __future__ import annotations
import hashlib
import uuid
from .product_actions import (
    PRODUCT_ACTIONS, QUEUED_GALACTIC_COMMAND_CLASSES, QUEUED_GALACTIC_STANCE,
    WINDOWS_460, WINDOWS_PLAYER_BUILDS, WITHDRAW_GALACTIC_PROPOSAL,
)
from .execution_scope import is_managed_session, qualify_managed_capabilities
from .native_capabilities import NativeCapability, canonical
from .native_runtime import NativeRuntimeTool, NativeRuntimeOutcome, NativeRuntimeError
from .windows_managed_pending import PendingNotPosted, PendingRoute, _expected_command
from .native_windows import is_windows_session
from .department_actions import department_parameters
from .player_diplomacy_receipts import PROPOSALS

SOURCE = "windows_managed_pending"
SCOPE = "windows_managed_pending_exact"
ACCEPTED_RELATION_FLAGS = {
    tag: flag for tag, flag, bilateral in PROPOSALS.values() if bilateral
}

def descriptions(*, inbox_only=False):
    return {key: entry for key, entry in PRODUCT_ACTIONS.items()
            if entry.route == SOURCE and (not inbox_only or entry.managed_migrated)}

def supported(provider):
    context = provider.context
    return ((is_managed_session(context) or is_windows_session(context))
            and context.get("build_id") in WINDOWS_PLAYER_BUILDS)

def _available(entry, caps):
    group = caps.get(entry.managed_capability_group, {})
    if entry.operation == "vote_federation_action":
        return group.get("federation_enum_supported") is True
    if entry.operation == "cast_galactic_vote":
        return group.get("galactic_community_enum_supported") is True
    return group.get("enum_supported") is True

def _supported_entry(entry, context, managed):
    return context["build_id"] in entry.builds and (not managed or entry.managed_migrated)


def tools(provider, *, control=None):
    if not supported(provider):
        return ()
    managed = is_managed_session(provider.context)
    caps = (qualify_managed_capabilities(control if control is not None else provider.client.describe_managed_empire_control(),
        build_id=provider.context["build_id"], sdk_fingerprint=provider.context["sdk_fingerprint"])
        if managed else None)
    valid = {candidate.tool.action_type for _, candidate in provider.store.contracts()
             if candidate.construction_source == SOURCE and candidate.scope == SCOPE}
    return tuple(NativeRuntimeTool(action_type=action, action_version=1, application_id=entry.application,
        description=entry.description_en, risk_class=entry.risk_class, source="compiled",
        parameters=department_parameters(action), candidate_validation_required=True,
        verification_state="native_valid" if action in valid else "build_validation_pending",
        verification_scope=SCOPE) for action, entry in descriptions().items()
        if _supported_entry(entry, provider.context, managed) and (not managed or _available(entry, caps)))

def native_target(entry, target):
    result = dict(target)
    for native, public in entry.native_parameter_map:
        result[native] = result.pop(public)
    if entry.action_type == QUEUED_GALACTIC_STANCE:
        result["stance"] += "_proposed"
    if entry.action_type == WITHDRAW_GALACTIC_PROPOSAL:
        result["stance"] = "withdraw_proposed"
    return result

def pending_candidates(entry, state, exact=None):
    if entry.operation == "respond_diplomatic_action":
        return [{"pending_action_id": row.pending_action_id, "accept": choice}
                for row in state.actions for choice, allowed in ((True, row.can_accept), (False, row.can_reject))
                if allowed]
    if entry.operation == "vote_federation_action":
        return [{"pending_action_id": row.pending_action_id, "support": choice}
                for row in state.votes if row.is_federation_vote for choice in (True, False)
                if row.vote_state != ("yes" if choice else "no")]
    if not state.is_member:
        return []
    if entry.action_type == WITHDRAW_GALACTIC_PROPOSAL:
        return [{"resolution_id": row.resolution_id} for row in state.proposed_resolutions
                if row.proposer_country_id == state.country_id or exact == {"resolution_id": row.resolution_id}]
    if entry.action_type == QUEUED_GALACTIC_STANCE:
        return [{"resolution_id": row.resolution_id, "stance": stance}
                for row in state.proposed_resolutions
                for stance in ("support", "oppose", "abstain")
                if row.country_stance != stance or exact == {"resolution_id": row.resolution_id, "stance": stance}]
    return [{"resolution_id": row.resolution_id, "stance": stance}
            for row in ([state.voting_resolution] if state.voting_resolution else [])
            for stance in ("support", "oppose", "abstain") if row.country_stance != stance]

def query(service, frame, tool, target, filters, caller_values, limit, result):
    from iag.applications.native_discovery import _matches, _rank, _same_frame
    from .windows_department import _saved
    provider = service.provider
    if not supported(provider):
        raise ValueError("Managed pending quotation requires the bound instance")
    action = tool["action_type"];entry = descriptions()[action]
    saved = _saved(service, frame)
    managed = is_managed_session(provider.context)
    if not _supported_entry(entry, provider.context, managed):
        raise ValueError("Pending action is unavailable for this execution scope")
    route = PendingRoute(service.client, provider.context, local_player=not managed)
    state = route.enumerate(entry.operation)
    rows = pending_candidates(entry, state, target)
    matched = [row for row in rows if (target is None or row == target)
               and _matches(row, filters) and all(row.get(k) == v for k, v in caller_values.items())]
    for ranked in _rank([{"parameters": row} for row in matched], result["ranking"]["order_by"]):
        selected = ranked["parameters"]
        native = route.quote(entry.operation, native_target(entry, selected))
        _same_frame(service, frame);result["coverage"]["validation_attempts"] += 1
        if native.native_is_valid is not True:
            result["rejected"].append({"target": selected, "native_rule_false": True,
                "reason": native.native_reason, "native_validation": native.model_dump(mode="json", by_alias=True)})
            continue
        proof = {"game_date": frame["game_date"], "save_sha256": saved.visible["snapshot_id"],
                 "state_digest": hashlib.sha256(canonical(state.model_dump(mode="json")).encode()).hexdigest()}
        # IsValid has already succeeded. Discovery's prior verification state is
        # not part of this offer's contract; repeated quotations must be stable.
        candidate_tool = next(t for t in tools(provider) if t.action_type == action).model_copy(
            update={"verification_state": "native_valid"})
        identity = hashlib.sha256(canonical([provider.store.context.model_dump(mode="json"), action,
            selected, proof, candidate_tool.model_dump(mode="json")]).encode()).hexdigest()
        quote = native.model_dump(mode="json", by_alias=True)
        validation = {"status": "native_valid", "native_is_valid": True, "submitted": False,
            "world_identity": frame["world_identity"], "country_id": route.country_id,
            "game_date_before": frame["game_date"], "game_date_after": frame["game_date"],
            "native_reason": native.native_reason, "pending_quote": quote}
        _, choice = PendingRoute._selectors(entry.operation, native_target(entry, selected))
        command = _expected_command(entry.operation, choice)
        native_class = QUEUED_GALACTIC_COMMAND_CLASSES.get(command, entry.native_class)
        candidate = NativeCapability(candidate_id=identity, context=provider.store.context,
            command_name=command, class_name=native_class, actor_field="country",
            actor_country_id=route.country_id, construction_source=SOURCE,
            construction_evidence={"pending_choice": proof}, bindings=(), target=selected, scope=SCOPE,
            tool=candidate_tool, validation=validation)
        candidate = service.store.register_windows_pending(candidate, quote)
        evidence = {"source": ("bound_managed_pending_native_validation" if managed else
                               "bound_player_pending_native_validation"), **proof,
                    "native_validation": quote, "price": None, "price_status": "not_quoted"}
        offer = service._record_offer(action, candidate, frame, tool, evidence)
        if not managed and action == "respond_to_diplomatic_action":
            proposal = next(row for row in state.actions if row.pending_action_id == selected["pending_action_id"])
            offer["pending_proposal"] = proposal.model_dump(mode="json")
        result["instances"].append(offer)
        result["coverage"]["validated"] += 1
        if len(result["instances"]) >= limit:
            break
    result["coverage"].update(enumerated=len(rows), matched=len(matched), domain_complete=not state.truncated,
                              scope=SCOPE)
    return {**result, "status": "native_valid" if result["instances"] else "rule_not_satisfied"}

def execute(service, action):
    from .windows_department import _saved
    store, provider = service.store, service.provider
    candidate = store.get(action.candidate.candidate_id)
    if (not supported(provider) or candidate.construction_source != SOURCE
            or candidate.scope != SCOPE or candidate.target != action.target.model_dump(mode="json")):
        raise ValueError("An exact server-issued managed pending offer is required")
    entry = descriptions()[action.action_type]
    if not _supported_entry(entry, provider.context, is_managed_session(provider.context)):
        raise ValueError("Pending action is unavailable for this execution scope")
    prior = store.reserve(action.request_id, candidate, action.authority.actor_country_id, candidate.target)
    if prior is not None:
        return prior
    frame = service._frame()
    try:
        basis = service.windows_save_basis(candidate, _saved(service, frame))
        if "department_effect_basis" not in basis:
            raise ValueError("Managed pending pre-Post save basis unavailable")
        route = PendingRoute(service.client, provider.context, local_player=not is_managed_session(provider.context))
        target = native_target(entry, candidate.target)
    except (ValueError, OSError, NativeRuntimeError) as error:
        return store.reject_before_post(action.request_id, candidate, str(error))
    try:
        reply = route.submit(entry.operation, target,
            request_id="managed-post-" + hashlib.sha256(action.request_id.encode()).hexdigest())
    except PendingNotPosted as error:
        return store.reject_before_post(action.request_id, candidate, str(error))
    except Exception as error:
        return store.finish(action.request_id, candidate, {"submitted": False, "uncertainty": str(error), **basis})
    if reply.outcome in {NativeRuntimeOutcome.REJECTED, NativeRuntimeOutcome.CONFLICT}:
        return store.reject_before_post(action.request_id, candidate, reply.detail,
            {"native_runtime_result": reply.model_dump(mode="json")})
    submitted = reply.outcome == NativeRuntimeOutcome.CONFIRMED and reply.detail == "native_posted_awaiting_save_verification"
    return store.finish(action.request_id, candidate,
        {"submitted": submitted, "native_runtime_result": reply.model_dump(mode="json"),
         "native_post": {"request_id": reply.request_id, "count": 1, "known_reply": submitted}, **basis})

def _shared_federations(index, owner, other, origin):
    from iag.stellaris.game_knowledge import parse_clausewitz
    from iag.stellaris.state.fleet_profiles import integer_values, optional_section
    shared = []
    for identity, raw in index.optional_numeric_map("federation").items():
        if not raw or not {owner, other}.issubset(integer_values(raw, "members")):
            continue
        progression = optional_section(raw, "federation_progression")
        if origin.get("federation_type") and (
                dict(parse_clausewitz(progression or "")).get("federation_type") != origin["federation_type"]):
            continue
        shared.append(identity)
    return shared


def _pending_measure(target, owner, index, prior=None):
    from iag.stellaris.game_knowledge import parse_clausewitz
    from iag.stellaris.state.fleet_profiles import optional_section, named_sections, integer_scalar, direct_bare_scalar
    country = index.optional_numeric_map("country").get(owner)
    if country is None:
        return None
    matches = []
    for _, wrapper in parse_clausewitz(optional_section(country, "incoming_actions"), preserve_anonymous=True):
        if not isinstance(wrapper, list):
            continue
        for tag, members in wrapper:
            row = dict(members) if isinstance(members, list) else {}
            if row.get("id") == str(target["pending_action_id"]) and row.get("recipient") == str(owner):
                matches.append({"tag": tag, **row})
    if len(matches) > 1:
        return None
    pending = matches[0] if matches else None
    origin = pending or (prior or {}).get("origin")
    if not origin:
        return None
    other = int(origin["actor"])
    relations = []
    extra = {}
    for actor, counterpart in ((owner, other), (other, owner)):
        raw = index.optional_numeric_map("country").get(actor)
        if raw is None:
            return None
        blocks = [block for block in named_sections(optional_section(raw, "relations_manager"), "relation")
                  if integer_scalar(block, "country") == counterpart]
        if len(blocks) != 1:
            return None
        if origin["tag"] == "action_guarantee_independence" and actor == other:
            extra["guarantee"] = direct_bare_scalar(blocks[0], "guarantee") == "yes"
        relations.append({"owner": actor, "country": counterpart, **{
            flag: direct_bare_scalar(blocks[0], flag) for flag in ACCEPTED_RELATION_FLAGS.values()
        }})
    from .pending_message_facts import messages
    from .war_diplomacy import response_war
    from .subject_relationship import response_agreements
    from .subject_terms import response_terms
    if origin["tag"] == "action_invite_to_federation":
        extra["shared_federations"] = _shared_federations(index, owner, other, origin)
    return {"origin": origin, "pending": pending, "relations": relations, **extra,
            "subject_agreements": response_agreements(index, origin, owner),
            "subject_terms": response_terms(index, origin, owner),
            "peace_war": response_war(index, origin, owner),
            "messages": messages(index, target, owner, origin)}


def _proposal_measure(target, owner, index, prior=None):
    from iag.stellaris.game_knowledge import parse_clausewitz
    from iag.stellaris.state.fleet_profiles import optional_section
    holder = target["pending_action_id"] & 0xFFFFFFFF
    country = index.optional_numeric_map("country").get(holder)
    if country is None:
        return None
    matches = []
    for _, wrapper in parse_clausewitz(optional_section(country, "proposed_actions"), preserve_anonymous=True):
        if not isinstance(wrapper, list):
            continue
        for tag, members in wrapper:
            row = dict(members) if isinstance(members, list) else {}
            if (row.get("id") == str(target["pending_action_id"])
                    and str(holder) in (row.get("actor"), row.get("recipient"))):
                votes = {int(dict(v)["voter"]): dict(v).get("vote") for k, v in dict(wrapper).get("vote", [])
                         if k == "__block__" and isinstance(v, list) and str(dict(v).get("voter", "")).isdigit()}
                matches.append(({"tag": tag, **row}, votes))
    if len(matches) > 1:
        return None
    origin, votes = matches[0] if matches else ((prior or {}).get("origin"), {})
    if not origin:
        return None
    parties = {int(origin[k]) for k in ("actor", "recipient") if str(origin.get(k)).isdigit()}
    if origin["tag"] == "action_invite_to_federation":
        # The invitee is external to the federation whose members vote on the invite.
        parties = {int(origin["actor"])}
    elif origin["tag"] == "action_kick_from_federation" and prior and not matches:
        # After a kick the target may be absent. Keep the exact pre-Post federation binding.
        parties = {int(origin["actor"])}
    federations = []
    for id_, raw in index.optional_numeric_map("federation").items():
        if raw is None:
            continue
        members = {int(value) for key, value in parse_clausewitz(optional_section(raw, "members"))
                   if key == "__value__" and str(value).isdigit()}
        if (owner in members and holder in members and parties <= members
                and (prior is None or id_ == prior["federation_id"])):
            progression = dict(parse_clausewitz(optional_section(raw, "federation_progression")))
            laws = dict(progression.get("laws", []))
            federations.append({"federation_id": id_, "members": sorted(members), "laws": laws,
                                "cohesion_raw":progression.get("cohesion")})
    if len(federations) != 1 or (prior is None and owner not in votes):
        return None
    from .pending_message_facts import messages
    return {"origin": origin, "proposal_present": bool(matches), "own_vote": votes.get(owner),
            "recorded_votes":[{"country_id":key,"vote":value} for key,value in sorted(votes.items())],
            "messages": messages(index, target, owner, origin), **federations[0]}


def measure(action, target, owner, index, prior=None):
    from iag.stellaris.game_knowledge import parse_clausewitz
    if action == "respond_to_diplomatic_action":
        return _pending_measure(target, owner, index, prior)
    if action == "vote_on_diplomatic_action":
        return _proposal_measure(target, owner, index, prior)
    if action != "cast_galactic_vote":
        return None
    raw = index.optional_numeric_map("resolution").get(target["resolution_id"])
    if not raw:
        return None
    row = dict(parse_clausewitz(raw))
    def refs(key):
        return sorted(int(value) for key_, value in row.get(key, []) if key_ == "__value__" and str(value).isdigit())
    # The shared Clausewitz parser marks bare-array values with __value__.
    supporters, opponents = refs("supporters"), refs("opponents")
    return {"resolution_id": target["resolution_id"], "type": row.get("type"),
            "stance": "support" if owner in supporters else "oppose" if owner in opponents else "abstain",
            "supporters": supporters, "opponents": opponents}

def effect_basis(action, target, owner, saved, **proof):
    return {**proof, "owner": owner, "target": target,
            "before": measure(action, target, owner, saved.snapshot.index)}

def read_effect(action, target, owner, save, posted):
    from .save_reconciliation import _evidence
    from iag.stellaris.state.state_index import WorldStateIndex
    basis = posted.get("department_effect_basis") or {}
    before = basis.get("before")
    after = measure(action, target, owner, save.get("index") or WorldStateIndex(save["gamestate"]), before)
    verified = None
    new_messages = ([row for row in after.get("messages", ()) if row not in before.get("messages", ())]
                    if before is not None and after is not None else [])
    if before is not None and after is not None:
        if action == "cast_galactic_vote":
            desired = target["stance"].removesuffix("_proposed")
            if before["stance"] != desired and after["stance"] == desired:
                verified = True
        elif action == "vote_on_diplomatic_action" and before["federation_id"] == after["federation_id"]:
            desired = "yes" if target["support"] else "no"
            if before["own_vote"] != desired and (after["own_vote"] == desired or any(
                    row["kind"] == "vote" and row["own_vote"] == desired for row in new_messages)):
                verified = True
        elif action == "respond_to_diplomatic_action" and before["pending"] and after["pending"] is None:
            desired = "accept" if target["accept"] else "decline"
            if any(row["kind"] == "response" and row["response"] == desired for row in new_messages):
                verified = True
            flag = ACCEPTED_RELATION_FLAGS.get(before["origin"]["tag"])
            if flag and target["accept"] and all(flag in b and a[flag] == "yes" and b[flag] != "yes"
                    for b, a in zip(before["relations"], after["relations"])):
                verified = True
            if target["accept"] and before.get("guarantee") is False and after.get("guarantee"):
                verified = True
            if target["accept"] and before.get("shared_federations") == [] and len(after.get("shared_federations", ())) == 1:
                verified = True
            if before.get("subject_agreements") is not None and target["accept"]:
                added = set(after["subject_agreements"]) - set(before["subject_agreements"])
                verified = True if added else None
            terms = before.get("subject_terms")
            if terms and target["accept"] and terms["requested"] != terms["current"]:
                current = after.get("subject_terms")
                verified = True if current and current["current"] == terms["requested"] else None
            if before["origin"]["tag"] == "action_offer_peace" and target["accept"]:
                from .war_diplomacy import concluded
                original, current = before.get("peace_war"), after.get("peace_war")
                verified = True if (original and current and original["war_id"] == current["war_id"]
                                    and concluded(original["war"], current["war"])) else None
    expired = verified is None and any(row["kind"] == "expired" for row in new_messages)
    if expired:
        verified = False
    evidence = _evidence(save, posted, target, {"before": before, "after": after,
        "new_matching_messages": new_messages}, verified,
        "managed_pending_expired_without_answer" if expired else
        "managed_pending_effect_observed" if verified else "managed_pending_effect_unconfirmed")
    if verified is None and action == "vote_on_diplomatic_action" and before is not None and after is not None:
        from decimal import Decimal, InvalidOperation
        from iag.core.campaign_strategy import game_date_parts
        from .save_consumption import consumption_provenance, consumed
        witness = False
        try:
            penalty = Decimal(before["cohesion_raw"]) - Decimal(after["cohesion_raw"])
            witness = (penalty == 10 and game_date_parts(save["date"]) == game_date_parts(posted["game_date"])
                and before["proposal_present"] is True and after["proposal_present"] is False
                and before["federation_id"] == after["federation_id"]
                and before["members"] == after["members"] and len(before["members"]) == 2
                and before["origin"]["actor"] == str(owner) and target["support"] is False
                and before["own_vote"] == "yes" and after["own_vote"] is None
                and any(row["country_id"] != owner and row["vote"] == "neutral" for row in before["recorded_votes"]))
        except (InvalidOperation, TypeError, KeyError):
            pass  # An unobserved cohesion/vote field is not an inferred zero.
        if witness:
            evidence["federation_consumption_witness"] = {"own_vote_verified":False,
                "basis":"same_day_two_member_proposal_rejected_with_exact_cohesion_penalty"}
        previous = posted.get("previous_save_effect") or {}
        expiry = game_date_parts(before["origin"].get("timeout"))
        date = game_date_parts(save["date"])
        if (previous.get("federation_consumption_witness") and previous.get("expected") == target
                and previous["observed"]["before"]["federation_id"] == before["federation_id"]
                and after["proposal_present"] is False and expiry and date and date < expiry
                and consumption_provenance(save,posted)):
            return {**consumed(evidence),"own_vote_verified":False,
                    "federation_consumption_witness":previous["federation_consumption_witness"]}
    if (verified is None and action == "respond_to_diplomatic_action" and target["accept"] is False
            and before is not None and after is not None and before["pending"] and after["pending"] is None):
        from iag.core.campaign_strategy import game_date_parts
        from .save_consumption import consumption_provenance, consumed
        expiry = game_date_parts(before["origin"].get("timeout"))
        date = game_date_parts(save["date"])
        flag = {"action_form_research_agreement": "research_agreement",
                "action_form_commercial_pact": "commercial_pact"}.get(before["origin"]["tag"])
        if (flag and expiry and date and date < expiry and consumption_provenance(save, posted)
                and all(row[flag] != "yes" for row in (*before["relations"], *after["relations"]))):
            return consumed(evidence)
    return evidence
