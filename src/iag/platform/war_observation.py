"""Exact, read-only postconditions for the two diplomatic war actions.

The save layout is the native country modules/standard_diplomacy_module and
war map. Direct-child selection avoids treating a battle participant, nested
localisation key, or a defender's goal as the requested attacker/target pair.
"""

from __future__ import annotations

import re

CB = "cb_ogas_diplomatic_dispute"
WG = "wg_ogas_enforce_demands"
WAR_ACTIONS = frozenset({"grant_diplomatic_dispute_cb", "declare_war"})
TOKEN = re.compile(r'"(?:\\.|[^"\\])*"|#[^\n]*|[{}=]|[^\s{}=#]+')


def fields(text):
    """Yield only direct fields/anonymous blocks, retaining nested text verbatim."""
    tokens = [m for m in TOKEN.finditer(text) if not m.group().startswith("#")]
    i = 0
    while i < len(tokens):
        key = None
        if i + 1 < len(tokens) and tokens[i + 1].group() == "=":
            key = tokens[i].group().strip('"')
            i += 2
        if i >= len(tokens):
            raise ValueError("Missing save field value.")
        token = tokens[i]
        if token.group() == "{":
            start, depth = token.end(), 1
            i += 1
            while i < len(tokens) and depth:
                value = tokens[i].group()
                depth += (value == "{") - (value == "}")
                i += 1
            if depth:
                raise ValueError("Unclosed save field.")
            yield key, text[start:tokens[i - 1].start()], True
        else:
            yield key, token.group().strip('"'), False
            i += 1


def child(text, name, *, block=True):
    found = [v for k, v, b in fields(text) if k == name and b == block]
    return found[0] if len(found) == 1 else ""


def scalar(text, name):
    return child(text, name, block=False)


def primary(text, side):
    return [scalar(v, "country") for k, v, b in fields(child(text, side))
            if k is None and b and scalar(v, "call_type") == "primary"]


def war_state(snapshot, actor: int, target: int) -> dict:
    country = snapshot.index.numeric_map("country").get(actor)
    if not country:
        raise ValueError("The action country is absent from the observation.")
    modules = child(country, "modules")
    diplomacy = child(modules, "standard_diplomacy_module")
    cbs = []
    for key, value, block in fields(child(diplomacy, "casus_belli")):
        if key is not None or not block:
            continue
        if (scalar(value, "type") == CB and scalar(value, "owner") == str(actor)
                and scalar(value, "country") == str(target)):
            # Keep scalar expiration fields as serialized by the exact game build.
            cbs.append({k: v for k, v, b in fields(value) if k is not None and not b})
    wars = []
    for war_id, value in snapshot.index.optional_numeric_map("war").items():
        if not value:
            continue
        goal = child(value, "attacker_war_goal")
        if (primary(value, "attackers") == [str(actor)]
                and primary(value, "defenders") == [str(target)]
                and scalar(goal, "type") == WG
                and scalar(goal, "actor") == str(actor)
                and scalar(goal, "target") == str(target)
                and scalar(goal, "war") == str(war_id)):
            wars.append({"war_id": war_id, "actor": actor, "target": target,
                         "war_goal_id": WG, "start_date": scalar(value, "start_date")})
    return {"casus_belli": cbs, "wars": wars}


def changed_postcondition(before, after, action_type, *, elapsed_days=0):
    if not isinstance(before, dict):
        return None
    if action_type == "grant_diplomatic_dispute_cb":
        # The bridge refuses duplicate grants. A countdown on an already
        # existing CB is not evidence of another successful request.
        fresh = after["casus_belli"]
        if before.get("casus_belli") or len(fresh) != 1 or elapsed_days < 0:
            return None
        try:
            remaining = int(fresh[0]["days_left"])
        except (KeyError, TypeError, ValueError):
            return None
        # 4.5.2 serializes days_left, not an expiration date. Allow only the
        # countdown possible since the baseline, never an arbitrary duration.
        if not max(1, 360 - elapsed_days) <= remaining <= 360:
            return None
        return {"casus_belli": fresh}
    if action_type == "declare_war":
        old_ids = {item["war_id"] for item in before.get("wars", [])}
        fresh = [item for item in after["wars"] if item["war_id"] not in old_ids]
        return {"wars": fresh} if len(fresh) == 1 else None
    return None
