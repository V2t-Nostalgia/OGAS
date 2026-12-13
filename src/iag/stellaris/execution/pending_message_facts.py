"""R-39: join engine response/vote messages to the exact saved pending action."""
from iag.stellaris.state.player_events import fields, repeated_top_level_records


def messages(index, target, owner, origin):
    result = []
    for message in repeated_top_level_records(index, "message"):
        for wrapper in ("diplomatic_response", "diplomatic_action_3rd_party"):
            action = fields(fields(message.get(wrapper)).get(origin["tag"]))
            if (action.get("id") != str(target["pending_action_id"])
                    or any(action.get(key) != origin.get(key) for key in ("actor", "recipient"))):
                continue
            if origin.get("law") and action.get("law") != origin["law"]:
                continue
            own_votes = [fields(body).get("resolution") for key, body in message.get("vote", ())
                         if key == "__block__" and fields(body).get("country") == str(owner)]
            kind = ("response" if wrapper == "diplomatic_response" else
                    "expired" if str(message.get("localization", "")).endswith("_PROPOSAL_FAILED_ACTOR") else
                    "vote" if "_VOTE_" in str(message.get("type", "")) else "other")
            result.append({"kind": kind, "response": action.get("type") if kind == "response" else None,
                           "own_vote": own_votes[0] if len(own_votes) == 1 else None,
                           "message_type": message.get("type"), "date": message.get("date"),
                           "pending_action_id": int(action["id"]), "actor": action.get("actor"),
                           "recipient": action.get("recipient"), "law": action.get("law")})
    # Player responses may be retained on the responder instead of in messages.
    # Their wrapper date is a retention/cooldown date, not the response time.
    if origin.get("recipient") == str(owner):
        from iag.stellaris.game_knowledge import parse_clausewitz
        from iag.stellaris.state.fleet_profiles import optional_section
        raw = index.optional_numeric_map("country").get(owner) or ""
        for tag, wrapper in parse_clausewitz(optional_section(raw,"rejected_actions"),preserve_anonymous=True):
            body = fields(wrapper) if isinstance(wrapper,list) else {}
            action = body if tag == origin["tag"] else fields(body.get(origin["tag"]))
            if (action.get("id") != str(target["pending_action_id"]) or action.get("type") != "decline"
                    or any(action.get(key) != origin.get(key) for key in ("actor","recipient"))):
                continue
            result.append({"kind":"response","response":"decline","own_vote":None,
                "message_type":None,"date":None,"retained_until":body.get("date"),
                "source":"country_rejected_actions","pending_action_id":int(action["id"]),
                "actor":action["actor"],"recipient":action["recipient"],"law":action.get("law")})
    return result
