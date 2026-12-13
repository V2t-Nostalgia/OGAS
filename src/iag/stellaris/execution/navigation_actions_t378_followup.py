"""Exact selected-mission receipt projection; no engine calls or permissions."""
from __future__ import annotations


def mission_key(saved_value):
    """Read CFleet.mission.mission, as written by the current inline wrapper.

    The outer block also has optional progress. Progress is not part of the
    switch_mission declared effect. An absent key is unknown, not an empty key.
    No string, reference, or persistent-name alias is accepted in its place.
    """
    if not isinstance(saved_value, list):
        return None
    matches = [value for key, value in saved_value if key == "mission"]
    if len(matches) != 1 or not isinstance(matches[0], str):
        return None
    return matches[0]


def mission_declared_match(target, after):
    if after is None:
        return None
    key = mission_key(after.get("mission"))
    return True if key is not None and key == target["mission"] else None


def observed_mission_keys(fleets):
    """Inventory helper only; callers retain their existing visibility scope."""
    return [
        {"fleet_id": row["fleet_id"], "mission_key": mission_key(row.get("mission"))}
        for row in fleets
    ]
